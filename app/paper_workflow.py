"""Paper receipt, explicit claims and grading reconciliation for numbered slips."""

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from .database import event, get_meta, now, read, transaction


class PaperInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntakeInput(PaperInput):
    code: str | None = Field(default=None, min_length=1, max_length=250)
    team_id: StrictInt | None = Field(default=None, ge=1, le=1000000)
    slip_number: StrictInt | None = Field(default=None, ge=1, le=1000000)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def readable_reason(cls, value):
        if value is None:
            return value
        if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF or ord(c) in (0xFFFE, 0xFFFF) for c in value):
            raise ValueError("Use a reason without control or invalid Unicode characters.")
        value = value.strip()
        if not value:
            raise ValueError("Enter a reason or omit the reason field for ordinary intake.")
        return value

    @model_validator(mode="after")
    def one_identity(self):
        if self.code is not None:
            if self.team_id is not None or self.slip_number is not None:
                raise ValueError("Scan a code or enter team and slip numbers, not both.")
        elif self.team_id is None or self.slip_number is None:
            raise ValueError("Enter both the team and slip number.")
        return self


class BarcodeInput(PaperInput):
    code: str = Field(min_length=1, max_length=250)


class QueueAction(PaperInput):
    version: StrictInt = Field(ge=1, le=9223372036854775807)
    reason: str | None = Field(default=None, max_length=500)
    question: StrictInt | None = Field(default=None, ge=1, le=100)

    @field_validator("reason")
    @classmethod
    def readable_reason(cls, value):
        if value is None:
            return value
        if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF or ord(c) in (0xFFFE, 0xFFFF) for c in value):
            raise ValueError("Use a reason without control or invalid Unicode characters.")
        return value.strip()


def require_numbered(conn):
    settings = get_meta(conn, "settings")
    if not settings["numbered_slips"]:
        raise HTTPException(409, "Paper intake and barcodes require numbered-slip mode.")
    return settings


def validate_identity(conn, team_id, slip_number):
    settings = require_numbered(conn)
    team = conn.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone()
    if team is None:
        raise HTTPException(422, "That team is not on the current roster.")
    if not 1 <= slip_number <= settings["slip_limit"]:
        raise HTTPException(422, f"Slip number must be between 1 and {settings['slip_limit']}.")
    return dict(team)


def decode_identity(conn, code):
    from .paper_codes import parse_code
    try:
        identity = parse_code(code)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if identity["contest_id"] != get_meta(conn, "contest_id"):
        raise HTTPException(409, "This paper code belongs to a different contest. Use the current contest's slips.")
    team = validate_identity(conn, identity["team_id"], identity["slip_number"])
    return {**identity, "team_name": team["name"]}


def queue_row(conn, item_id):
    if not 1 <= item_id <= 9223372036854775807:
        raise HTTPException(422, "That paper identifier is outside the supported range.")
    row = conn.execute("SELECT * FROM paper_queue WHERE id=?", (item_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "That paper record no longer exists.")
    return dict(row)


def public_item(conn, row, session):
    team = conn.execute("SELECT name FROM teams WHERE id=?", (row["team_id"],)).fetchone()
    own = row["status"] == "claimed" and row["claim_session"] == session["token"]
    return {key: row[key] for key in ("id", "team_id", "slip_number", "status", "source", "received_at", "received_by", "claimed_by", "version", "reason", "graded_slip_id")} | {
        "team_name": team["name"], "can_grade": own,
        "can_release": row["status"] == "claimed" and (own or session["role"] == "admin")}


def audit_item(row):
    return {key: value for key, value in row.items() if key not in ("claim_session", "session_token")}


def check_grade_identity(conn, team_id, slip_number, session, queue_id=None, queue_version=None):
    """Validate queue ownership before inserting a numbered scored slip."""
    if not get_meta(conn, "settings")["numbered_slips"]:
        if queue_id is not None:
            raise HTTPException(409, "Queue grading requires numbered-slip mode.")
        return None
    row = conn.execute("SELECT * FROM paper_queue WHERE team_id=? AND slip_number=? AND status!='void'", (team_id, slip_number)).fetchone()
    if queue_id is not None:
        claimed = queue_row(conn, queue_id)
        if (claimed["team_id"], claimed["slip_number"]) != (team_id, slip_number):
            raise HTTPException(409, "The typed team and slip number do not match your claimed paper.")
        if claimed["version"] != queue_version:
            raise HTTPException(409, "This paper record changed. Refresh the queue before grading it.")
        if claimed["status"] != "claimed" or claimed["claim_session"] != session["token"]:
            raise HTTPException(409, "You no longer hold this paper's claim. Refresh the queue.")
        return claimed
    if row:
        if row["status"] in ("claimed", "review"):
            raise HTTPException(409, "This paper is claimed or awaiting clarification. Complete it through the queue.")
        if row["status"] == "graded":
            raise HTTPException(409, "That paper has already been graded. Correct its existing entry in the log.")
        return dict(row)
    return None


def complete_grade(conn, session, slip_id, team_id, slip_number, item):
    if not get_meta(conn, "settings")["numbered_slips"]:
        return
    stamp = now()
    if item:
        conn.execute("UPDATE paper_queue SET status='graded',graded_slip_id=?,claim_session=NULL,claimed_by=NULL,version=version+1,updated_at=? WHERE id=?", (slip_id, stamp, item["id"]))
        after = queue_row(conn, item["id"])
        event(conn, "paper_graded", session["name"], audit_item(item), audit_item(after), slip_id)
    else:
        cursor = conn.execute("INSERT INTO paper_queue(team_id,slip_number,status,source,graded_slip_id,created_at,updated_at) VALUES (?,?,'graded','direct',?,?,?)", (team_id, slip_number, slip_id, stamp, stamp))
        event(conn, "paper_direct", session["name"], after=audit_item(queue_row(conn, cursor.lastrowid)), slip_id=slip_id)


def reconcile_removed_grade(conn, session, slip_id, action):
    row = conn.execute("SELECT * FROM paper_queue WHERE graded_slip_id=? AND status!='void'", (slip_id,)).fetchone()
    if row is None:
        return
    row = dict(row)
    status = "review" if row["source"] == "intake" else "void"
    reason = f"The grade was {action}; review the received paper before grading again." if status == "review" else f"Direct grade {action} as a clerical correction."
    conn.execute("UPDATE paper_queue SET status=?,graded_slip_id=NULL,claim_session=NULL,claimed_by=NULL,reason=?,version=version+1,updated_at=? WHERE id=?", (status, reason, now(), row["id"]))
    event(conn, "paper_grade_removed", session["name"], audit_item(row), audit_item(queue_row(conn, row["id"])), slip_id)


def team_processing(conn, board):
    """Augment an unfrozen public scoreboard using a strict public allowlist."""
    papers = [dict(row) for row in conn.execute("SELECT p.*,s.question,s.deleted FROM paper_queue p LEFT JOIN slips s ON s.id=p.graded_slip_id WHERE p.status!='void' ORDER BY p.slip_number,p.id")]
    if not get_meta(conn, "settings")["numbered_slips"]:
        papers = [dict(row) | {"status": "graded", "received_at": None} for row in conn.execute("SELECT team_id,slip_number,question,deleted FROM slips WHERE deleted=0 ORDER BY slip_number")]
    by_team = {}
    for paper in papers:
        by_team.setdefault(paper["team_id"], []).append(paper)
    teams = []
    for standing in board["standings"]:
        rows = by_team.get(standing["team_id"], [])
        processing = {"received_count": sum(row["received_at"] is not None for row in rows),
                      **{f"{status}_count": sum(row["status"] == status for row in rows) for status in ("waiting", "claimed", "review", "graded")}}
        slips = [{"slip_number": row["slip_number"], "status": row["status"],
                  "question": row.get("question") if row["status"] == "graded" and not row.get("deleted") else None} for row in rows]
        teams.append({**standing, "processing": processing, "slips": slips})
    return {"frozen": board["frozen"], "updated_at": board["updated_at"], "settings": board["settings"], "teams": teams}


def install_routes(app, db_path, user, admin, mutation_headers, prepare_mutation, finish_mutation, result_for):
    @app.get("/api/queue")
    def queue(session=Depends(user)):
        with read(db_path) as conn:
            require_numbered(conn)
            rows = [dict(row) for row in conn.execute("SELECT * FROM paper_queue ORDER BY CASE WHEN received_at IS NULL THEN 1 ELSE 0 END,received_at,id")]
            items = [public_item(conn, row, session) for row in rows]
            own = next((item for item, raw in zip(items, rows) if raw["status"] == "claimed" and raw["claim_session"] == session["token"]), None)
            return {"items": items, "counts": {status: sum(row["status"] == status for row in rows) for status in ("waiting", "claimed", "review", "graded", "void")},
                    "own_claim": own, "contest_id": get_meta(conn, "contest_id"), "revision": get_meta(conn, "revision")}

    @app.post("/api/intake")
    def intake(body: IntakeInput, session=Depends(user), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/intake", body.model_dump())
            if replay is not None:
                return replay
            if body.code is not None:
                identity = decode_identity(conn, body.code)
                team_id, slip_number = identity["team_id"], identity["slip_number"]
            else:
                team_id, slip_number = body.team_id, body.slip_number
                validate_identity(conn, team_id, slip_number)
            existing = conn.execute("SELECT * FROM paper_queue WHERE team_id=? AND slip_number=? AND status!='void'", (team_id, slip_number)).fetchone()
            if existing:
                if body.reason is not None and (existing["status"] != "review" or existing["reason"] != body.reason):
                    raise HTTPException(409, "This paper is already recorded. Use its explicit clarification action to change its status or reason.")
                result = {"item": public_item(conn, dict(existing), session)}
            else:
                stamp = now()
                cursor = conn.execute("INSERT INTO paper_queue(team_id,slip_number,status,source,received_at,received_by,created_at,updated_at,reason) VALUES (?,?,?,'intake',?,?,?,?,?)", (team_id, slip_number, "review" if body.reason else "waiting", stamp, session["name"], stamp, stamp, body.reason or ""))
                item = queue_row(conn, cursor.lastrowid)
                event(conn, "paper_received", session["name"], after=audit_item(item))
                result = {"item": public_item(conn, item, session)}
            return finish_mutation(conn, session, context, fingerprint, result)

    @app.post("/api/queue/claim-next")
    def claim_next(body: PaperInput = PaperInput(), session=Depends(user), context=Depends(mutation_headers)):
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "POST /api/queue/claim-next", body.model_dump())
            if replay is not None:
                return replay
            require_numbered(conn)
            existing = conn.execute("SELECT * FROM paper_queue WHERE status='claimed' AND claim_session=?", (session["token"],)).fetchone()
            if existing:
                result = {"item": public_item(conn, dict(existing), session)}
            else:
                row = conn.execute("SELECT * FROM paper_queue WHERE status='waiting' ORDER BY received_at,id LIMIT 1").fetchone()
                if row is None:
                    result = {"item": None}
                else:
                    row = dict(row)
                    conn.execute("UPDATE paper_queue SET status='claimed',claim_session=?,claimed_by=?,version=version+1,updated_at=? WHERE id=?", (session["token"], session["name"], now(), row["id"]))
                    after = queue_row(conn, row["id"])
                    event(conn, "paper_claimed", session["name"], audit_item(row), audit_item(after))
                    result = {"item": public_item(conn, after, session)}
            return finish_mutation(conn, session, context, fingerprint, result)

    @app.post("/api/queue/{item_id}/{action}")
    def act(item_id: int, action: str, body: QueueAction, session=Depends(user), context=Depends(mutation_headers)):
        if action not in {"claim", "release", "review", "resolve", "takeover", "void", "adjudicate"}:
            raise HTTPException(404, "Unknown paper action.")
        if action in {"resolve", "takeover", "void", "adjudicate"} and session["role"] != "admin":
            raise HTTPException(403, "Only an organizer can do this.")
        if action in {"review", "resolve", "takeover", "void", "adjudicate"} and not body.reason:
            raise HTTPException(422, "Record a reason for this paper action.")
        if action == "adjudicate" and body.question is None:
            raise HTTPException(422, "Choose the known question before counting an invalid paper.")
        if action != "adjudicate" and body.question is not None:
            raise HTTPException(422, "A question is only accepted for adjudication.")
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, f"POST /api/queue/{item_id}/{action}", body.model_dump())
            if replay is not None:
                return replay
            require_numbered(conn)
            before = queue_row(conn, item_id)
            if before["version"] != body.version:
                raise HTTPException(409, "This paper changed. Refresh the queue before trying again.")
            own = before["status"] == "claimed" and before["claim_session"] == session["token"]
            is_admin = session["role"] == "admin"
            if before["status"] == "void":
                raise HTTPException(409, "This receipt was voided. Receive the paper again if the cancellation was mistaken.")
            new_status = before["status"]
            claimed_by, claim_session = before["claimed_by"], before["claim_session"]
            graded_id = before["graded_slip_id"]
            reason = body.reason if body.reason is not None else before["reason"]
            if action in ("claim", "takeover"):
                expected = "waiting" if action == "claim" else "claimed"
                if before["status"] != expected:
                    raise HTTPException(409, f"Only a {expected} paper can be {'claimed' if action == 'claim' else 'taken over'}.")
                other = conn.execute("SELECT id FROM paper_queue WHERE status='claimed' AND claim_session=? AND id!=?", (session["token"], item_id)).fetchone()
                if other:
                    raise HTTPException(409, "Finish or release your current paper before claiming another.")
                new_status, claimed_by, claim_session = "claimed", session["name"], session["token"]
            elif action == "release":
                if before["status"] != "claimed" or not (own or is_admin):
                    raise HTTPException(409, "Only the current owner or an organizer can release a claimed paper.")
                new_status, claimed_by, claim_session = "waiting", None, None
            elif action == "review":
                if before["status"] not in ("waiting", "claimed") or not (own or is_admin):
                    raise HTTPException(409, "Claim this paper before sending it for clarification.")
                new_status, claimed_by, claim_session = "review", None, None
            elif action == "resolve":
                if before["status"] != "review":
                    raise HTTPException(409, "Only a paper awaiting clarification can be resolved.")
                new_status, claimed_by, claim_session = "waiting", None, None
            elif action == "void":
                if graded_id is not None:
                    previous_grade = conn.execute("SELECT * FROM slips WHERE id=? AND deleted=0", (graded_id,)).fetchone()
                    conn.execute("UPDATE slips SET deleted=1,version=version+1,updated_at=? WHERE id=? AND deleted=0", (now(), graded_id))
                    if previous_grade:
                        removed_grade = conn.execute("SELECT * FROM slips WHERE id=?", (graded_id,)).fetchone()
                        event(conn, "void_grade", session["name"], audit_item(dict(previous_grade)), audit_item(dict(removed_grade)), graded_id)
                new_status, claimed_by, claim_session = "void", None, None
            elif action == "adjudicate":
                if before["status"] == "claimed" and not own:
                    raise HTTPException(409, "Take over this paper's claim before adjudicating it.")
                if not conn.execute("SELECT 1 FROM questions WHERE number=?", (body.question,)).fetchone():
                    raise HTTPException(422, "Choose a question from the current answer key; leave unknown-question papers in review.")
                stamp = now()
                existing = conn.execute("SELECT * FROM slips WHERE team_id=? AND slip_number=? AND deleted=0", (before["team_id"], before["slip_number"])).fetchone()
                if existing:
                    graded_id = existing["id"]
                    conn.execute("UPDATE slips SET question=?,low='',high='',invalid_reason=?,version=version+1,updated_at=? WHERE id=?", (body.question, reason, stamp, graded_id))
                else:
                    cursor = conn.execute("INSERT INTO slips(team_id,slip_number,question,low,high,grader,session_token,created_at,updated_at,invalid_reason) VALUES (?,?,?,'','',?,?,?,?,?)", (before["team_id"], before["slip_number"], body.question, session["name"], session["token"], stamp, stamp, reason))
                    graded_id = cursor.lastrowid
                adjudicated_grade = conn.execute("SELECT * FROM slips WHERE id=?", (graded_id,)).fetchone()
                event(conn, "adjudicate", session["name"], audit_item(dict(existing)) if existing else None,
                      audit_item(dict(adjudicated_grade)), graded_id)
                new_status, claimed_by, claim_session = "graded", None, None
            conn.execute("UPDATE paper_queue SET status=?,claimed_by=?,claim_session=?,graded_slip_id=?,reason=?,version=version+1,updated_at=? WHERE id=?", (new_status, claimed_by, claim_session, graded_id, reason, now(), item_id))
            after = queue_row(conn, item_id)
            event(conn, f"paper_{action}", session["name"], audit_item(before), audit_item(after), graded_id)
            result = {"item": public_item(conn, after, session)}
            if action == "adjudicate":
                result.update(result_for(conn, graded_id))
            return finish_mutation(conn, session, context, fingerprint, result)

    @app.post("/api/barcode/resolve")
    def barcode(body: BarcodeInput, session=Depends(user)):
        with read(db_path) as conn:
            return decode_identity(conn, body.code)

    @app.get("/api/paper-codes")
    def paper_codes(team_id: int = Query(..., ge=1, le=1000000), session=Depends(user)):
        from .paper_codes import make_code, qr_data_uri
        with read(db_path) as conn:
            team = validate_identity(conn, team_id, 1)
            settings, contest_id = get_meta(conn, "settings"), get_meta(conn, "contest_id")
        slips = []
        for number in range(1, settings["slip_limit"] + 1):
            code = make_code(contest_id, team_id, number)
            slips.append({"team_id": team_id, "team_name": team["name"], "slip_number": number, "code": code, "image": qr_data_uri(code)})
        return {"contest_id": contest_id, "contest_name": settings["contest_name"], "slips": slips}
