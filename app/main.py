"""FastAPI server for a single durable, shared local contest."""

import io
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from urllib.parse import urlparse

import qrcode
from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from .database import DEFAULT_SETTINGS, backfill_papers, backup_database, changed, connect, event, get_meta, initialize, now, read, records, set_meta, snapshot_before_change, transaction
from .scoring import interval, numeric_text, standings
from .paper_workflow import audit_item, check_grade_identity, complete_grade, install_routes, queue_row, reconcile_removed_grade, team_processing
from .presentation import install_presentation_routes
from .paper_pdf import install_paper_pdf_routes
from .roster import install_roster_routes
from .registration import install_registration_routes
from .answer_key import install_answer_key_routes
from .pages import information_page, install_reference_pages
from .workbooks import export_workbook, integer, parse_workbook, template, validate_settings

ROOT = Path(__file__).resolve().parent.parent
EXCEL_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def configured_public_origin():
    value = os.environ.get("ESTIMATHON_PUBLIC_ORIGIN")
    if value is None:
        return None
    try:
        parsed = urlparse(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or any(char.isspace() or ord(char) < 32 for char in value)
                or "\\" in value or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
            raise ValueError()
        return value.rstrip("/")
    except ValueError:
        raise ValueError("ESTIMATHON_PUBLIC_ORIGIN must be an HTTPS origin without a path, query, or credentials.") from None


class RequestBodyLimit:
    """Bound bytes before JSON/multipart parsers allocate or spool input."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = 6 * 1024 * 1024 if scope["path"] == "/api/import" else 64 * 1024
        lengths = [value for key, value in scope.get("headers", []) if key.lower() == b"content-length"]
        if any(not re.fullmatch(rb"[0-9]{1,20}", value) for value in lengths):
            return await JSONResponse({"detail": "Invalid request size."}, status_code=400)(scope, receive, send)
        if any(int(value) > limit for value in lengths):
            return await JSONResponse({"detail": "This request is too large."}, status_code=413)(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > limit:
                return await JSONResponse({"detail": "This request is too large."}, status_code=413)(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        return await self.app(scope, bounded_receive, send)


class LoginThrottle:
    def __init__(self):
        self.attempts = {}
        self.lock = threading.Lock()

    def check(self, address, valid):
        stamp = time.monotonic()
        with self.lock:
            for key, queue in list(self.attempts.items()):
                while queue and queue[0] <= stamp - 60:
                    queue.popleft()
                if not queue:
                    del self.attempts[key]
            queue = self.attempts.get(address)
            if (queue is not None and len(queue) >= 20) or (queue is None and len(self.attempts) >= 1024):
                raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.", headers={"Retry-After": "60"})
            if not valid:
                self.attempts.setdefault(address, deque()).append(stamp)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Login(Input):
    name: str = Field(min_length=1, max_length=60)
    code: str = Field(min_length=1, max_length=100)

    @field_validator("name", "code")
    @classmethod
    def valid_text(cls, value):
        if any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF) for char in value):
            raise ValueError("Use ordinary text without control or invalid Unicode characters.")
        return value


class Entry(Input):
    line: str = Field(min_length=1, max_length=500)
    allow_duplicate: StrictBool = False
    queue_id: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)
    queue_version: StrictInt | None = Field(default=None, ge=1, le=9223372036854775807)

    @model_validator(mode="after")
    def complete_queue_reference(self):
        if (self.queue_id is None) != (self.queue_version is None):
            raise ValueError("Provide both the queue identity and version when grading a claimed paper.")
        return self


class TeamRegistration(Input):
    name: str = Field(strict=True, min_length=1, max_length=100)

    @field_validator("name", mode="before")
    @classmethod
    def valid_name(cls, value):
        if not isinstance(value, str):
            return value
        if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F or 0xD800 <= ord(char) <= 0xDFFF
               or ord(char) in (0xFFFE, 0xFFFF) for char in value):
            raise ValueError("Use a team name without control or invalid Unicode characters.")
        return value.strip()


class Edit(Input):
    team_id: StrictInt = Field(ge=1, le=1000000)
    slip_number: StrictInt = Field(ge=1, le=1000000)
    question: StrictInt = Field(ge=1, le=100)
    low: str | StrictInt | StrictFloat
    high: str | StrictInt | StrictFloat
    version: StrictInt = Field(ge=1, le=9223372036854775807)
    allow_duplicate: StrictBool = False


class Freeze(Input):
    frozen: StrictBool


class Confirmation(Input):
    confirm: str


def local_urls(port=8000):
    addresses = {"127.0.0.1"}
    try:
        for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = entry[4][0]
            if ipaddress.ip_address(address).is_private:
                addresses.add(address)
    except OSError:
        pass
    return [f"http://{address}:{port}" for address in sorted(addresses, key=lambda value: (value == "127.0.0.1", value))]


def build_state(conn):
    settings = get_meta(conn, "settings")
    teams, questions, raw_slips = records(conn, "teams"), records(conn, "questions"), records(conn, "slips")
    board, latest = standings(teams, questions, raw_slips, settings)
    names = {t["id"]: t["name"] for t in teams}
    answers = {q["number"]: q["answer"] for q in questions}
    slips = []
    for raw in reversed(raw_slips):
        slip = {key: value for key, value in raw.items() if key not in ("session_token", "deleted")}
        good, ratio = (False, 0) if slip.get("invalid_reason") else interval(slip["low"], slip["high"], answers[slip["question"]], settings.get("ratio_rule", "floor"))
        slip.update(team_name=names[slip["team_id"]], good=good, ratio=str(ratio),
                    counting=latest[(slip["team_id"], slip["question"])]["id"] == slip["id"])
        slips.append(slip)
    return {"settings": settings, "teams": teams, "questions": questions, "standings": board, "slips": slips,
            "revision": get_meta(conn, "revision", 0), "contest_id": get_meta(conn, "contest_id")}


def build_board(conn):
    settings = get_meta(conn, "settings")
    if settings["frozen"]:
        snapshot = get_meta(conn, "frozen_board")
        if snapshot:
            return {**snapshot, "frozen": True}
        # A missing/corrupt legacy snapshot must never reveal current standings.
        return {"frozen": True, "updated_at": get_meta(conn, "updated_at", now()),
                "settings": {k: settings[k] for k in ("contest_name", "question_count", "slip_limit")}, "standings": []}
    teams, questions, slips = records(conn, "teams"), records(conn, "questions"), records(conn, "slips")
    board, _ = standings(teams, questions, slips, settings)
    return {"frozen": settings["frozen"], "updated_at": get_meta(conn, "updated_at", now()),
            "settings": {k: settings[k] for k in ("contest_name", "question_count", "slip_limit")}, "standings": board}


def build_team_results(conn):
    if get_meta(conn, "settings")["frozen"]:
        snapshot = get_meta(conn, "frozen_results")
        if snapshot:
            return {**snapshot, "frozen": True}
        # Older snapshots can supply their historical public standings, but
        # present-day paper status would reveal activity after the freeze.
        board = build_board(conn)
        return {"frozen": True, "updated_at": board["updated_at"], "settings": board["settings"],
                "teams": [{**row, "processing": None, "slips": None} for row in board["standings"]]}
    return team_processing(conn, build_board(conn))


def build_audit(state):
    latest = {(s["team_id"], s["question"]): s for s in state["slips"] if s["counting"]}
    teams = []
    for team in state["teams"]:
        cells = []
        for question in range(1, state["settings"]["question_count"] + 1):
            slip = latest.get((team["id"], question))
            cells.append({"question": question, "slip_id": slip["id"] if slip else None,
                          **{key: slip[key] if slip else None for key in ("slip_number", "low", "high", "good", "ratio", "invalid_reason")}})
        teams.append({**team, "cells": cells})
    return {"teams": teams, "questions": list(range(1, state["settings"]["question_count"] + 1))}


def ensure_current_contest(conn, expected_contest=None, session_token=None):
    if session_token is not None and not conn.execute("SELECT 1 FROM sessions WHERE token=?", (session_token,)).fetchone():
        raise HTTPException(401, "Your session ended. Sign in again before making changes.")
    if expected_contest is not None and expected_contest != get_meta(conn, "contest_id"):
        raise HTTPException(409, "This contest was reset or replaced. Refresh and review the new contest before entering more slips.")


def seed_demo(db_path, expected_contest=None, session_token=None):
    with transaction(db_path) as conn:
        ensure_current_contest(conn, expected_contest, session_token)
        if conn.execute("SELECT 1 FROM teams UNION ALL SELECT 1 FROM questions UNION ALL SELECT 1 FROM slips LIMIT 1").fetchone():
            raise ValueError("Practice data can only be loaded into an empty contest. Export and reset first.")
        settings = dict(DEFAULT_SETTINGS, contest_name="Apex Estimathon · Practice")
        set_meta(conn, "settings", settings)
        names = ["Pi-Rates", "Order of Magnitude", "The Estimators", "Rounding Errors", "Fermi Friends", "Prime Time",
                 "Power of Ten", "Approximately Right", "The Upper Bounds", "Significant Figures", "Cosmic Guesses", "Interval Scouts"]
        for i in range(1, 61):
            name = names[(i - 1) % len(names)] + (f" {1 + (i - 1) // len(names)}" if i > len(names) else "")
            conn.execute("INSERT INTO teams VALUES (?,?)", (i, name))
        answers = [100, 5000, 250000, 3000000000, 42, 1800, 12000, 750000, 360, 1000000, 88, 150000000, 2400]
        for number, answer in enumerate(answers, 1):
            conn.execute("INSERT INTO questions VALUES (?,?,?)", (number, str(answer), f"Practice question {number}: estimate a value near {answer:,}."))
        for team in range(1, 25):
            for question in range(1, 1 + (team % 7 + 2)):
                answer = answers[question - 1]
                low = max(1, answer // (2 + team % 3))
                high = answer * (2 + question % 2) if (team + question) % 5 else max(low, answer - 1)
                stamp = now()
                conn.execute("INSERT INTO slips(team_id,slip_number,question,low,high,grader,session_token,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                             (team, question, question, str(low), str(high), "Practice data", "demo", stamp, stamp))
        event(conn, "load_demo", "System")
        backfill_papers(conn)


def create_app(db_path=None):
    public_origin = configured_public_origin()
    db_path = Path(db_path or os.environ.get("ESTIMATHON_DB", ROOT / "data" / "contest.db"))
    initialize(db_path)
    @asynccontextmanager
    async def lifespan(application):
        # Keep WAL alive between requests. Without a connection, SQLite checkpoints
        # and removes its WAL on every last close, adding disk latency per slip.
        keeper = sqlite3.connect(str(db_path), check_same_thread=False)
        keeper.execute("SELECT value FROM metadata WHERE key='revision'").fetchone()
        try:
            yield
        finally:
            keeper.close()

    app = FastAPI(title="Estimathon Grader", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    install_reference_pages(app)
    app.add_middleware(RequestBodyLimit)
    app.state.db_path = db_path
    app.state.port = int(os.environ.get("PORT", "8000"))
    # Only the LAN launcher knows when uvicorn is listening beyond loopback.
    app.state.bind_host = None
    app.state.seed_demo = lambda: seed_demo(db_path)
    with read(db_path) as conn:
        app.state.admin_code = get_meta(conn, "admin_code")
        app.state.grader_code = get_meta(conn, "grader_code")
    throttle = LoginThrottle()

    @app.exception_handler(StarletteHTTPException)
    async def request_error(request, exc):
        if (exc.status_code == 404 and request.method == "GET"
                and not request.url.path.startswith(("/api/", "/static/"))
                and request.url.path != "/api"):
            return information_page("missing", status=404)
        # Validation messages can include an unknown workbook/JSON field name.
        # Escaped JSON remains encodable even when that supplied name is invalid.
        return Response(json.dumps({"detail": exc.detail}, ensure_ascii=True), status_code=exc.status_code,
                        media_type="application/json", headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Do not echo raw inputs: an invalid JSON string may contain unpaired
        # surrogates, which cannot themselves be encoded into a UTF-8 response.
        messages = [".".join(str(item) for item in error["loc"]) + ": " + error["msg"] for error in exc.errors()]
        detail = "; ".join(messages).encode("utf-8", errors="replace").decode("utf-8")
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(sqlite3.OperationalError)
    async def database_unavailable(request, exc):
        return JSONResponse(status_code=503, content={"detail": "The contest database is temporarily unavailable. Keep this entry and retry with the same request key. Check disk space and the host laptop."},
                            headers={"Retry-After": "1"})

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def user(authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Sign in to continue.")
        token = authorization[7:]
        with read(db_path) as conn:
            session = conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
        if not session:
            raise HTTPException(401, "Your session is not valid. Sign in again.")
        return dict(session)

    def admin(session=Depends(user)):
        if session["role"] != "admin":
            raise HTTPException(403, "Only an organizer can do this.")
        return session

    def mutation_headers(idempotency_key: str | None = Header(default=None), x_contest_id: str | None = Header(default=None)):
        if idempotency_key is not None and not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", idempotency_key):
            raise HTTPException(422, "The request key must contain 8 to 128 letters, numbers, hyphens or underscores.")
        if x_contest_id is not None:
            try:
                if str(uuid.UUID(x_contest_id)) != x_contest_id:
                    raise ValueError()
            except (ValueError, AttributeError):
                raise HTTPException(422, "The contest identifier is not valid. Refresh the page.") from None
        return {"key": idempotency_key, "contest_id": x_contest_id}

    def prepare_mutation(conn, session, context, action, payload):
        # Validation and replay happen while holding the same write transaction
        # as the mutation, so concurrent retries can never create two effects.
        ensure_current_contest(conn, context["contest_id"], session["token"])
        fingerprint = hashlib.sha256(json.dumps({"action": action, "payload": payload, "contest_id": context["contest_id"]},
                                                sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        if context["key"]:
            saved = conn.execute("SELECT * FROM idempotency WHERE session_token=? AND request_key=?", (session["token"], context["key"])).fetchone()
            if saved:
                if saved["contest_id"] != get_meta(conn, "contest_id"):
                    raise HTTPException(409, "This request belongs to a previous contest. Refresh and review the current contest.")
                if saved["payload_hash"] != fingerprint:
                    raise HTTPException(409, "This request key was already used for different data. Start a new request for the changed entry.")
                return fingerprint, json.loads(saved["response_json"])
        return fingerprint, None

    def finish_mutation(conn, session, context, fingerprint, result):
        if context["key"]:
            conn.execute("INSERT INTO idempotency VALUES (?,?,?,?,?,?)", (session["token"], context["key"], fingerprint,
                         get_meta(conn, "contest_id"), json.dumps(result), now()))
        return result

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": "1.0.0"}

    @app.post("/api/login")
    def login(body: Login, request: Request):
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Enter your name.")
        address = request.client.host if request.client else "local"
        code = body.code.strip().encode("utf-8")
        role = "admin" if secrets.compare_digest(code, app.state.admin_code.encode("utf-8")) else "grader" if secrets.compare_digest(code, app.state.grader_code.encode("utf-8")) else None
        throttle.check(address, role is not None)
        if role is None:
            raise HTTPException(401, "That access code is not correct.")
        token = secrets.token_urlsafe(32)
        with transaction(db_path) as conn:
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (token, name, role, now()))
        return {"token": token, "role": role, "name": name}

    @app.post("/api/logout")
    def logout(session=Depends(user)):
        with transaction(db_path) as conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (session["token"],))
        return {"ok": True}

    @app.get("/api/state")
    def state(revision: int | None = Query(default=None, ge=0), contest_id: str | None = Query(default=None, max_length=36), session=Depends(user)):
        with read(db_path) as conn:
            actual_revision, actual_contest = get_meta(conn, "revision", 0), get_meta(conn, "contest_id")
            if revision == actual_revision and contest_id == actual_contest:
                return {"unchanged": True, "revision": actual_revision, "contest_id": actual_contest}
            result = build_state(conn)
            ownership = {row["id"]: row["session_token"] for row in conn.execute("SELECT id,session_token FROM slips WHERE deleted=0")}
            for slip in result["slips"]:
                slip["can_edit"] = session["role"] == "admin" or ownership[slip["id"]] == session["token"]
                slip["is_own"] = ownership[slip["id"]] == session["token"]
            return result

    @app.get("/api/scoreboard")
    def scoreboard():
        with read(db_path) as conn:
            return build_board(conn)

    @app.post("/api/teams", status_code=201)
    def add_team(body: TeamRegistration, session=Depends(admin), context=Depends(mutation_headers)):
        if context["contest_id"] is None or context["key"] is None:
            raise HTTPException(422, "Team registration needs the current contest and a request key. Refresh and try again.")
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/teams", body.model_dump())
            if replay is not None:
                return replay
            used = {row[0] for row in conn.execute("SELECT id FROM teams")}
            if len(used) >= 56:
                raise HTTPException(409, "This contest has reached the 56-team limit.")
            # Allocate inside the write transaction, matching the printed 1–56
            # slips without renumbering teams imported from a workbook.
            team = {"id": next(number for number in range(1, 57) if number not in used), "name": body.name}
            conn.execute("INSERT INTO teams(id,name) VALUES (?,?)", (team["id"], team["name"]))
            event(conn, "team_added", session["name"], after=team)
            return finish_mutation(conn, session, context, fingerprint, {"team": team})

    @app.get("/api/team-results")
    def team_results(team_id: int | None = Query(default=None, ge=1, le=1000000)):
        with read(db_path) as conn:
            result = build_team_results(conn)
            if team_id is not None:
                result["teams"] = [team for team in result["teams"] if team["team_id"] == team_id]
            return result

    @app.get("/api/audit")
    def audit(session=Depends(user)):
        with read(db_path) as conn:
            return build_audit(build_state(conn))

    def validate_slip(conn, team_id, slip_number, question, low, high, allow_duplicate, exclude_id=None):
        settings = get_meta(conn, "settings")
        try:
            team_id = integer(team_id, "Team number")
            question = integer(question, "Question", maximum=settings["question_count"])
            slip_number = integer(slip_number, "Slip number", maximum=settings["slip_limit"] if settings["numbered_slips"] else 1000000)
            low, high = numeric_text(low), numeric_text(high)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not conn.execute("SELECT 1 FROM teams WHERE id=?", (team_id,)).fetchone():
            raise HTTPException(422, f"Unknown team {team_id}. Check the roster.")
        answer = conn.execute("SELECT answer FROM questions WHERE number=?", (question,)).fetchone()
        if answer is None:
            raise HTTPException(422, f"Question {question} has no answer key. Import a complete workbook first.")
        try:
            interval(low, high, answer["answer"], settings.get("ratio_rule", "floor"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        others = conn.execute("SELECT * FROM slips WHERE team_id=? AND deleted=0 AND id != ?", (team_id, exclude_id or -1)).fetchall()
        if len(others) >= settings["slip_limit"]:
            raise HTTPException(409, f"Team {team_id} has used all {settings['slip_limit']} slips.")
        for other in others:
            if other["slip_number"] == slip_number:
                raise HTTPException(409, f"Team {team_id}, slip {slip_number} is already entered. Edit the existing entry if it needs a correction.")
            if not allow_duplicate and other["question"] == question and other["low"] == low and other["high"] == high:
                raise HTTPException(409, "Possible duplicate: this team already submitted that interval for this question. Confirm it is a separate paper slip to save anyway.")
        return team_id, slip_number, question, low, high

    def result_for(conn, slip_id):
        settings = get_meta(conn, "settings")
        raw = dict(conn.execute("SELECT * FROM slips WHERE id=?", (slip_id,)).fetchone())
        teams = [dict(conn.execute("SELECT * FROM teams WHERE id=?", (raw["team_id"],)).fetchone())]
        questions = records(conn, "questions")
        raw_slips = [dict(row) for row in conn.execute("SELECT * FROM slips WHERE team_id=? AND deleted=0", (raw["team_id"],))]
        board, latest = standings(teams, questions, raw_slips, settings)
        slip = {key: value for key, value in raw.items() if key not in ("session_token", "deleted")}
        answer = next(question["answer"] for question in questions if question["number"] == slip["question"])
        good, ratio = (False, 0) if slip.get("invalid_reason") else interval(slip["low"], slip["high"], answer, settings.get("ratio_rule", "floor"))
        slip.update(team_name=next(team["name"] for team in teams if team["id"] == slip["team_id"]),
                    good=good, ratio=str(ratio), counting=latest[(slip["team_id"], slip["question"])]["id"] == slip_id)
        standing = board[0]
        # Global ranks belong to the live board; avoid ranking every team while
        # another grader waits for this write transaction to finish.
        standing.pop("rank", None)
        return {"slip": slip, "standing": standing}

    @app.post("/api/slips", status_code=201)
    def add_slip(body: Entry, session=Depends(user), context=Depends(mutation_headers)):
        parts = body.line.split()
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/slips", body.model_dump(exclude_none=True))
            if replay is not None:
                return replay
            settings = get_meta(conn, "settings")
            if len(parts) == 4 and not settings["numbered_slips"]:
                team_id, question, low, high = parts
                try:
                    number = integer(team_id, "Team number")
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                slip_number = conn.execute("SELECT COALESCE(MAX(slip_number),0)+1 FROM slips WHERE team_id=? AND deleted=0", (number,)).fetchone()[0]
            elif len(parts) == 5:
                team_id, slip_number, question, low, high = parts
            else:
                hint = "team slip question minimum maximum" if settings["numbered_slips"] else "team question minimum maximum (or include slip number after team)"
                raise HTTPException(422, f"Enter {hint}, separated by spaces.")
            values = validate_slip(conn, team_id, slip_number, question, low, high, body.allow_duplicate)
            paper = check_grade_identity(conn, values[0], values[1], session, body.queue_id, body.queue_version)
            stamp = now()
            cursor = conn.execute("INSERT INTO slips(team_id,slip_number,question,low,high,grader,session_token,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                                  (*values, session["name"], session["token"], stamp, stamp))
            slip_id = cursor.lastrowid
            event(conn, "create", session["name"], after={"team_id": values[0], "slip_number": values[1], "question": values[2], "low": values[3], "high": values[4]}, slip_id=slip_id)
            complete_grade(conn, session, slip_id, values[0], values[1], paper)
            return finish_mutation(conn, session, context, fingerprint, result_for(conn, slip_id))

    def editable(conn, slip_id, session, version):
        if not 1 <= slip_id <= 9223372036854775807:
            raise HTTPException(422, "That slip identifier is outside the supported range.")
        row = conn.execute("SELECT * FROM slips WHERE id=? AND deleted=0", (slip_id,)).fetchone()
        if not row:
            raise HTTPException(404, "That slip was removed or does not exist.")
        if session["role"] != "admin" and row["session_token"] != session["token"]:
            raise HTTPException(403, "You can only change slips entered in your current session. Ask an organizer to correct another grader's entry.")
        if row["version"] != version:
            raise HTTPException(409, "This slip changed since you opened it. Refresh the log before trying again.")
        return dict(row)

    @app.put("/api/slips/{slip_id}")
    def edit_slip(slip_id: int, body: Edit, session=Depends(user), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, f"PUT /api/slips/{slip_id}", body.model_dump())
            if replay is not None:
                return replay
            before = editable(conn, slip_id, session, body.version)
            paper = conn.execute("SELECT * FROM paper_queue WHERE graded_slip_id=? AND status!='void'", (slip_id,)).fetchone()
            if paper and (body.team_id, body.slip_number) != (before["team_id"], before["slip_number"]):
                raise HTTPException(409, "A linked paper's team and slip identity cannot change. Void a mistaken receipt and receive the correct identity instead.")
            values = validate_slip(conn, body.team_id, body.slip_number, body.question, body.low, body.high, body.allow_duplicate, slip_id)
            conn.execute("UPDATE slips SET team_id=?,slip_number=?,question=?,low=?,high=?,updated_at=?,invalid_reason=NULL,version=version+1 WHERE id=?", (*values, now(), slip_id))
            after = dict(conn.execute("SELECT * FROM slips WHERE id=?", (slip_id,)).fetchone())
            event(conn, "edit", session["name"], {k: v for k, v in before.items() if k != "session_token"}, {k: v for k, v in after.items() if k != "session_token"}, slip_id)
            if paper:
                conn.execute("UPDATE paper_queue SET version=version+1,updated_at=? WHERE id=?", (now(), paper["id"]))
                event(conn, "paper_grade_corrected", session["name"], audit_item(dict(paper)), audit_item(queue_row(conn, paper["id"])), slip_id)
            return finish_mutation(conn, session, context, fingerprint, result_for(conn, slip_id))

    @app.delete("/api/slips/{slip_id}")
    def delete_slip(slip_id: int, version: str = Query(..., pattern=r"^[1-9][0-9]*$", max_length=16), session=Depends(user), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, f"DELETE /api/slips/{slip_id}", {"version": int(version)})
            if replay is not None:
                return replay
            before = editable(conn, slip_id, session, int(version))
            conn.execute("UPDATE slips SET deleted=1,version=version+1,updated_at=? WHERE id=?", (now(), slip_id))
            event(conn, "delete", session["name"], before={k: v for k, v in before.items() if k != "session_token"}, slip_id=slip_id)
            reconcile_removed_grade(conn, session, slip_id, "deleted")
            return finish_mutation(conn, session, context, fingerprint, {"ok": True})

    @app.post("/api/undo")
    def undo(session=Depends(user), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/undo", {})
            if replay is not None:
                return replay
            row = conn.execute("SELECT * FROM slips WHERE session_token=? AND deleted=0 ORDER BY id DESC LIMIT 1", (session["token"],)).fetchone()
            if row is None:
                raise HTTPException(409, "There is no entry to undo in your current session.")
            if row["version"] != 1:
                raise HTTPException(409, "Your last entry was edited. Use the log to review and delete it.")
            conn.execute("UPDATE slips SET deleted=1,version=version+1,updated_at=? WHERE id=?", (now(), row["id"]))
            event(conn, "undo", session["name"], before={k: v for k, v in dict(row).items() if k != "session_token"}, slip_id=row["id"])
            reconcile_removed_grade(conn, session, row["id"], "undone")
            return finish_mutation(conn, session, context, fingerprint, {"ok": True})

    @app.put("/api/settings")
    def update_settings(body: dict, session=Depends(admin), context=Depends(mutation_headers)):
        if "frozen" in body:
            raise HTTPException(422, "Use the scoreboard freeze switch to change visibility.")
        with transaction(db_path) as conn:
            ensure_current_contest(conn, context["contest_id"], session["token"])
            old = get_meta(conn, "settings")
            try:
                settings = validate_settings(body, old)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if settings["numbered_slips"] != old["numbered_slips"] and conn.execute("SELECT 1 FROM paper_queue LIMIT 1").fetchone():
                raise HTTPException(409, "Numbering mode cannot change after paper history exists. Export and reset to begin a different contest.")
            if conn.execute("SELECT 1 FROM paper_queue WHERE status!='void' AND slip_number>? LIMIT 1", (settings["slip_limit"],)).fetchone():
                raise HTTPException(409, "A received paper exceeds the proposed slip limit. Resolve its receipt before reducing the limit.")
            max_question = conn.execute("SELECT COALESCE(MAX(number),0) FROM questions").fetchone()[0]
            if max_question and settings["question_count"] != max_question:
                raise HTTPException(409, "Question count must match the answer key. Import a new workbook to change the number of questions; export and reset first if slips have been entered.")
            if settings["numbered_slips"] and conn.execute("SELECT 1 FROM slips WHERE deleted=0 AND slip_number>? LIMIT 1", (settings["slip_limit"],)).fetchone():
                raise HTTPException(409, "An existing slip exceeds the new slip limit.")
            if conn.execute("SELECT 1 FROM slips WHERE deleted=0 GROUP BY team_id HAVING COUNT(*)>? LIMIT 1", (settings["slip_limit"],)).fetchone():
                raise HTTPException(409, "A team has already used more slips than the new limit.")
            set_meta(conn, "settings", settings)
            if settings["numbered_slips"] and not old["numbered_slips"]:
                backfill_papers(conn)
            event(conn, "settings", session["name"], old, settings)
        return settings

    @app.post("/api/freeze")
    def freeze(body: Freeze, session=Depends(admin), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            ensure_current_contest(conn, context["contest_id"], session["token"])
            settings = get_meta(conn, "settings")
            if body.frozen and not settings["frozen"]:
                set_meta(conn, "frozen_board", build_board(conn))
                set_meta(conn, "frozen_results", build_team_results(conn))
            settings["frozen"] = body.frozen
            set_meta(conn, "settings", settings)
            event(conn, "freeze" if body.frozen else "unfreeze", session["name"])
        return {"frozen": body.frozen}

    @app.post("/api/demo")
    def demo(body: Confirmation, session=Depends(admin), context=Depends(mutation_headers)):
        if body.confirm != "LOAD DEMO":
            raise HTTPException(422, "Type LOAD DEMO to load practice data.")
        try:
            seed_demo(db_path, context["contest_id"], session["token"])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/reset")
    def reset(body: Confirmation, session=Depends(admin), context=Depends(mutation_headers)):
        if body.confirm != "RESET CONTEST":
            raise HTTPException(422, "Type RESET CONTEST to clear this contest.")
        with transaction(db_path) as conn:
            ensure_current_contest(conn, context["contest_id"], session["token"])
            try:
                backup_file = snapshot_before_change(db_path, conn, "reset")
            except (OSError, sqlite3.Error) as exc:
                raise HTTPException(503, "The safety backup could not be saved. No contest data was cleared. Check free disk space and folder permissions.") from exc
            conn.execute("DELETE FROM paper_queue")
            conn.execute("DELETE FROM slips")
            conn.execute("DELETE FROM questions")
            conn.execute("DELETE FROM teams")
            conn.execute("DELETE FROM events")
            set_meta(conn, "settings", DEFAULT_SETTINGS)
            set_meta(conn, "frozen_board", None)
            set_meta(conn, "frozen_results", None)
            contest_id = str(uuid.uuid4())
            set_meta(conn, "contest_id", contest_id)
            event(conn, "reset", session["name"], after={"backup_file": backup_file})
        return {"ok": True, "backup_file": backup_file, "contest_id": contest_id}

    @app.get("/api/template")
    def download_template():
        return Response(template(), media_type=EXCEL_TYPE, headers={"Content-Disposition": 'attachment; filename="estimathon-template.xlsx"'})

    @app.post("/api/import")
    def import_setup(file: UploadFile = File(...), session=Depends(admin), context=Depends(mutation_headers)):
        # A synchronous route runs parsing and backup work in FastAPI's worker
        # pool, keeping the event loop responsive for graders and the projector.
        data = file.file.read(5 * 1024 * 1024 + 1)
        file.file.close()
        try:
            settings, teams, questions = parse_workbook(data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with transaction(db_path) as conn:
            ensure_current_contest(conn, context["contest_id"], session["token"])
            if conn.execute("SELECT 1 FROM slips UNION ALL SELECT 1 FROM paper_queue LIMIT 1").fetchone():
                raise HTTPException(409, "This contest has submission or paper history. Export and reset before replacing its setup.")
            try:
                backup_file = snapshot_before_change(db_path, conn, "import")
            except (OSError, sqlite3.Error) as exc:
                raise HTTPException(503, "The safety backup could not be saved. The old setup was kept. Check free disk space and folder permissions.") from exc
            conn.execute("DELETE FROM teams")
            conn.execute("DELETE FROM questions")
            conn.executemany("INSERT INTO teams VALUES (?,?)", [(t["id"], t["name"]) for t in teams])
            conn.executemany("INSERT INTO questions VALUES (?,?,?)", [(q["number"], q["answer"], q["text"]) for q in questions])
            set_meta(conn, "settings", settings)
            set_meta(conn, "frozen_board", None)
            set_meta(conn, "frozen_results", None)
            contest_id = str(uuid.uuid4())
            set_meta(conn, "contest_id", contest_id)
            event(conn, "import", session["name"], after={"teams": len(teams), "questions": len(questions), "backup_file": backup_file})
        return {"ok": True, "teams": len(teams), "questions": len(questions), "backup_file": backup_file, "contest_id": contest_id}

    @app.get("/api/backup")
    def download_backup(session=Depends(admin)):
        data = backup_database(db_path)
        return Response(data, media_type="application/vnd.sqlite3", headers={"Content-Disposition": 'attachment; filename="estimathon-private-backup.db"'})

    @app.get("/api/export")
    def export(session=Depends(admin)):
        with read(db_path) as conn:
            state = build_state(conn)
            events = [dict(row) for row in conn.execute("SELECT * FROM events ORDER BY id")]
            all_slips = [{k: v for k, v in dict(row).items() if k != "session_token"} for row in conn.execute("SELECT * FROM slips ORDER BY id")]
            intake = [audit_item(dict(row)) for row in conn.execute("SELECT * FROM paper_queue ORDER BY id")]
            data = export_workbook(state, build_audit(state), events, all_slips, intake)
        return Response(data, media_type=EXCEL_TYPE, headers={"Content-Disposition": 'attachment; filename="estimathon-results.xlsx"'})

    @app.get("/api/connection")
    def connection(session=Depends(admin)):
        return {"urls": [public_origin] if public_origin else local_urls(app.state.port),
                "grader_code": app.state.grader_code, "hosted": public_origin is not None}

    @app.get("/api/qr")
    def qr(url: str = Query(..., max_length=300)):
        try:
            parsed = urlparse(url)
            hostname = parsed.hostname
            port = parsed.port
            allowed = hostname == "localhost"
            try:
                address = ipaddress.ip_address(hostname or "")
                allowed = allowed or (address.is_private and not address.is_unspecified and not address.is_multicast)
            except ValueError:
                pass
            configured = public_origin is not None and url in (
                public_origin, public_origin + "/", public_origin + "/register", public_origin + "/register/")
            if (not configured and (public_origin is not None or parsed.scheme != "http" or not allowed)) or parsed.username or parsed.password or (port is not None and port < 1) or any(ord(char) < 32 for char in url):
                raise ValueError()
        except ValueError:
            raise HTTPException(422, "Use the configured grading address for the join code." if public_origin else "Use a valid local HTTP address for the join code.") from None
        image = qrcode.make(url)
        target = io.BytesIO()
        image.save(target, format="PNG")
        return Response(target.getvalue(), media_type="image/png")

    install_routes(app, db_path, user, admin, mutation_headers, prepare_mutation, finish_mutation, result_for)
    install_presentation_routes(app, db_path, admin, mutation_headers, prepare_mutation, finish_mutation, build_board)
    install_paper_pdf_routes(app, db_path, admin, ensure_current_contest)
    install_roster_routes(app, db_path, admin, ensure_current_contest)
    install_registration_routes(app, db_path, admin, mutation_headers, prepare_mutation, finish_mutation, TeamRegistration, public_origin)
    install_answer_key_routes(app, db_path, admin, mutation_headers, prepare_mutation, finish_mutation)

    static = ROOT / "app" / "static"
    static.mkdir(exist_ok=True)
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    @app.get("/scoreboard")
    @app.get("/team-results")
    def index(request: Request):
        metadata = {
            "/scoreboard": ("Scoreboard", "Follow the contest clock, question results and team rankings."),
            "/team-results": ("Team results", "Look up your team number to check scores and paper slip progress."),
        }
        html = (static / "index.html").read_text(encoding="utf-8")
        if request.url.path in metadata:
            title, description = metadata[request.url.path]
            html = html.replace("Staff sign-in ·", f"{title} ·")
            html = re.sub(r'(<meta name="description" content=")[^"]*', rf'\g<1>{description}', html)

        origin = public_origin
        loopback = ("127.0.0.1", "::1", "localhost")
        if (not origin and request.client and request.client.host in loopback
                and request.url.hostname in loopback and app.state.bind_host == "0.0.0.0"):
            origin = next((url for url in local_urls(app.state.port)
                           if not ipaddress.ip_address(urlparse(url).hostname).is_loopback), None)
        if origin:
            html = html.replace("</head>", f'  <meta name="registration-origin" content="{escape(origin)}">\n</head>')
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @app.get("/privacy", include_in_schema=False)
    def privacy():
        return information_page("privacy")

    @app.get("/terms", include_in_schema=False)
    def terms():
        return information_page("terms")

    @app.get("/favicon.ico", include_in_schema=False)
    def icon():
        return FileResponse(static / "favicon.svg", media_type="image/svg+xml")

    @app.get("/register")
    def registration_page():
        return FileResponse(static / "register.html")

    return app


def __getattr__(name):
    # Keep `uvicorn app.main:app` compatibility without touching the real contest
    # database when tests or tools merely import create_app or numeric helpers.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
