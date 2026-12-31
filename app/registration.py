"""Public team signup, scoped to the current contest and safe to retry."""

from collections import deque
import hashlib
import json
import threading
import time
import unicodedata

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .database import event, get_meta, now, read, set_meta, transaction


CAPACITY = 56
PUBLIC_NAMESPACE = "public:team-registration"


class RegistrationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open: StrictBool
    version: StrictInt = Field(ge=0, le=9223372036854775807)


def registration_error(status, code, message):
    raise HTTPException(status, message, headers={"X-Registration-Error": code})


def current_registration(conn):
    contest_id = get_meta(conn, "contest_id")
    saved = get_meta(conn, "registration")
    if isinstance(saved, dict) and saved.get("contest_id") == contest_id:
        return dict(saved)
    # Read-only fallback also closes registration after reset or workbook import.
    return {"contest_id": contest_id, "open": False, "version": 0}


def registration_status(conn):
    saved = current_registration(conn)
    count = conn.execute("SELECT COUNT(*) FROM teams").fetchone()[0]
    return {"contest_id": saved["contest_id"],
            "contest_name": get_meta(conn, "settings")["contest_name"],
            "open": saved["open"], "version": saved["version"],
            "team_count": count, "capacity": CAPACITY, "remaining": max(0, CAPACITY - count)}


def normalized_name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class RegistrationThrottle:
    """Bound fresh valid signup attempts without penalizing a shared venue IP."""
    def __init__(self, limit=300):
        self.limit = limit
        self.attempts = deque()
        self.lock = threading.Lock()

    def check(self):
        stamp = time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0] <= stamp - 60:
                self.attempts.popleft()
            if len(self.attempts) >= self.limit:
                raise HTTPException(429, "Registration is busy. Keep this page and retry in a minute.",
                                    headers={"Retry-After": "60", "X-Registration-Error": "busy"})
            self.attempts.append(stamp)


def install_registration_routes(app, db_path, admin, mutation_headers, prepare_mutation,
                                finish_mutation, team_model, public_origin=None):
    throttle = RegistrationThrottle()
    app.state.registration_throttle = throttle

    def require_headers(context):
        if context["contest_id"] is None or context["key"] is None:
            registration_error(422, "headers", "Registration needs the current contest and a request key. Refresh and try again.")

    def same_origin(request):
        supplied = request.headers.get("origin")
        expected = public_origin or str(request.base_url).rstrip("/")
        if supplied is not None and supplied != expected:
            registration_error(403, "origin", "Open the registration page directly before submitting your team.")

    @app.get("/api/registration")
    def status():
        with read(db_path) as conn:
            return registration_status(conn)

    @app.post("/api/registration/settings")
    def configure(body: RegistrationSettings, session=Depends(admin), context=Depends(mutation_headers)):
        require_headers(context)
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/registration/settings", body.model_dump())
            if replay is not None:
                return replay
            previous = current_registration(conn)
            if body.version != previous["version"]:
                registration_error(409, "version", "Registration was changed at another desk. Refresh and try again.")
            updated = {**previous, "open": body.open, "version": previous["version"] + 1}
            set_meta(conn, "registration", updated)
            event(conn, "registration_opened" if body.open else "registration_closed", session["name"], previous, updated)
            return finish_mutation(conn, session, context, fingerprint, registration_status(conn))

    @app.post("/api/registration", status_code=201)
    def register(body: team_model, request: Request, context=Depends(mutation_headers)):
        require_headers(context)
        same_origin(request)
        with transaction(db_path) as conn:
            contest_id = get_meta(conn, "contest_id")
            if context["contest_id"] != contest_id:
                registration_error(409, "stale", "This contest was reset or replaced. Refresh and review the current contest before registering.")
            fingerprint = hashlib.sha256(json.dumps(
                {"action": "POST /api/registration", "payload": body.model_dump(), "contest_id": contest_id},
                sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
            saved = conn.execute("SELECT * FROM idempotency WHERE session_token=? AND request_key=?",
                                 (PUBLIC_NAMESPACE, context["key"])).fetchone()
            if saved:
                if saved["contest_id"] != contest_id:
                    registration_error(409, "stale", "This registration belongs to a previous contest. Review the new contest before registering.")
                if saved["payload_hash"] != fingerprint:
                    registration_error(409, "key_conflict", "This request key was already used for a different team. Recover the original registration before starting another.")
                return json.loads(saved["response_json"])
            if not current_registration(conn)["open"]:
                registration_error(403, "closed", "Team registration is closed. Please see an organizer.")
            teams = conn.execute("SELECT id,name FROM teams").fetchall()
            if len(teams) >= CAPACITY:
                registration_error(409, "full", "All 56 team places are taken. Please see an organizer.")
            name_key = normalized_name(body.name)
            if any(normalized_name(team["name"]) == name_key for team in teams):
                registration_error(409, "duplicate", "That team name is already registered. Check with your teammates or the organizer before trying a different name.")
            # Only new, otherwise valid registrations count. Cached replies and
            # user-correctable errors never consume this small fixed-size queue.
            throttle.check()
            used = {team["id"] for team in teams}
            team = {"id": next(number for number in range(1, CAPACITY + 1) if number not in used), "name": body.name}
            conn.execute("INSERT INTO teams(id,name) VALUES (?,?)", (team["id"], team["name"]))
            event(conn, "team_self_registered", "Team registration", after=team)
            result = {"team": team, "contest_id": contest_id}
            conn.execute("INSERT INTO idempotency VALUES (?,?,?,?,?,?)",
                         (PUBLIC_NAMESPACE, context["key"], fingerprint, contest_id, json.dumps(result), now()))
            return result
