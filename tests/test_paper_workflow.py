"""Cross-table paper workflow regressions using disposable SQLite contests.

These exercise physical identity, staff-session ownership and durable responses,
not human handwriting speed or a promise that physical slips can never be lost.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import uuid

from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from app.database import event as write_audit_event
from app.paper_codes import make_code
from conftest import import_workbook, login, state, submit


def headers(contest, who="grader", key=None):
    result = {**contest[who], "X-Contest-ID": state(contest)["contest_id"]}
    if key:
        result["Idempotency-Key"] = key
    return result


def queue(contest, who="admin"):
    response = contest["client"].get("/api/queue", headers=contest[who])
    assert response.status_code == 200, response.text
    return response.json()


def item(contest, paper_id, who="admin"):
    return next(row for row in queue(contest, who)["items"] if row["id"] == paper_id)


def post(contest, path, payload, who="grader", key=None):
    return contest["client"].post(path, headers={**headers(contest, who, key), "Content-Type": "application/json"}, content=json.dumps(payload))


def receive(contest, team=1, number=1, who="grader", key=None):
    response = post(contest, "/api/intake", {"team_id": team, "slip_number": number}, who, key)
    assert response.status_code in (200, 201), response.text
    return response.json()["item"]


def action(contest, paper, verb, who="grader", **extra):
    return post(contest, f"/api/queue/{paper['id']}/{verb}", {"version": paper["version"], **extra}, who)


def claimed(contest, team=1, number=1, who="grader"):
    paper = receive(contest, team, number, who)
    response = action(contest, paper, "claim", who)
    assert response.status_code == 200, response.text
    return response.json()["item"]


def grade(contest, paper, line="1 1 1 99 101", who="grader", key=None):
    return post(contest, "/api/slips", {"line": line, "queue_id": paper["id"], "queue_version": paper["version"]}, who, key)


def team(contest, team_id=1):
    return next(row for row in state(contest)["standings"] if row["team_id"] == team_id)


def feedback(contest, team_id=None):
    response = contest["client"].get("/api/team-results", params={"team_id": team_id} if team_id else {})
    assert response.status_code == 200, response.text
    return response.json()


def db_contents(contest):
    """Include audit, retry records and metadata, not just the visible score."""
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        return {name: connection.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
                for name in ("paper_queue", "slips", "events", "idempotency", "metadata")}


def test_receipt_is_durable_identity_not_a_graded_submission(contest):
    before = team(contest)
    first = receive(contest)
    duplicate = receive(contest, who="other")
    assert duplicate["id"] == first["id"]
    assert first["source"] == "intake" and first["received_at"]
    assert first["status"] == "waiting"
    assert team(contest) == before
    assert len(queue(contest)["items"]) == 1
    public = feedback(contest, 1)["teams"][0]
    assert public["slips_used"] == 0
    assert public["processing"] == dict(received_count=1, waiting_count=1, claimed_count=0, review_count=0, graded_count=0)
    assert public["slips"] == [{"slip_number": 1, "status": "waiting", "question": None}]


def test_manual_set_aside_is_one_durable_review_without_a_waiting_window(contest):
    body = {"team_id": 1, "slip_number": 1, "reason": "Question number is unreadable"}
    request_headers = headers(contest, key=uuid.uuid4().hex)
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: contest["client"].post("/api/intake", headers=request_headers, json=body), range(16)))
    assert all(response.status_code in (200, 201) for response in responses), [r.text for r in responses]
    assert all(response.json() == responses[0].json() for response in responses)
    paper = responses[0].json()["item"]
    assert paper["status"] == "review" and paper["reason"] == body["reason"]
    assert post(contest, "/api/queue/claim-next", {}).json()["item"] is None
    assert submit(contest, "1 1 1 99 101").status_code == 409
    assert receive(contest)["status"] == "review"
    assert len(queue(contest)["items"]) == 1 and team(contest)["slips_used"] == 0
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        assert client.post("/api/intake", headers=request_headers, json=body).json() == responses[0].json()
        assert client.get("/api/queue", headers=contest["grader"]).json()["items"][0]["reason"] == body["reason"]


def test_intake_retry_response_and_claim_persist_across_restart(contest):
    key = uuid.uuid4().hex
    request_headers = headers(contest, key=key)
    body = {"team_id": 1, "slip_number": 1}
    first = contest["client"].post("/api/intake", headers=request_headers, json=body)
    assert first.status_code in (200, 201)
    paper = action(contest, first.json()["item"], "claim").json()["item"]
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        retry = client.post("/api/intake", headers=request_headers, json=body)
        assert retry.status_code == first.status_code and retry.json() == first.json()
        current = client.get("/api/queue", headers=contest["grader"]).json()
        assert len(current["items"]) == 1
        assert current["own_claim"]["id"] == paper["id"]
        assert current["own_claim"]["version"] == paper["version"]
        again = client.post("/api/queue/claim-next", headers=contest["grader"], json={}).json()["item"]
        assert again["id"] == paper["id"]


def test_twenty_simultaneous_receipts_and_direct_grade_share_one_identity(contest):
    def operation(index):
        if index == 0:
            return submit(contest, "1 1 1 99 101")
        return post(contest, "/api/intake", {"team_id": 1, "slip_number": 1}, "other")
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(operation, range(20)))
    assert all(response.status_code in (200, 201) for response in responses), [r.text for r in responses]
    papers = queue(contest)["items"]
    assert len(papers) == len(state(contest)["slips"]) == 1
    assert papers[0]["status"] == "graded"
    assert papers[0]["graded_slip_id"] == state(contest)["slips"][0]["id"]
    assert team(contest)["slips_used"] == 1


def test_fifo_claims_are_exclusive_and_idempotent_per_exact_session(contest):
    papers = [receive(contest, number=n) for n in range(1, 5)]
    same_name = login(contest["client"], "Ada", contest["app"].state.grader_code)
    actors = [contest["grader"], contest["other"], same_name, contest["admin"]]
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda n: contest["client"].post("/api/queue/claim-next", headers=actors[n % 4], json={}), range(16)))
    assert all(r.status_code == 200 for r in responses)
    assigned = [r.json()["item"]["id"] for r in responses]
    assert set(assigned) == {p["id"] for p in papers}
    for actor in range(4):
        assert len({assigned[index] for index in range(actor, 16, 4)}) == 1
    assert len({assigned[index] for index in range(4)}) == 4
    # A fifth session cannot steal a claim, even when its display name matches.
    fifth = login(contest["client"], "Ada", contest["app"].state.grader_code)
    assert contest["client"].post("/api/queue/claim-next", headers=fifth, json={}).json()["item"] is None


def test_claim_next_uses_receipt_order_not_team_or_slip_number(contest):
    papers = [receive(contest, 2, 4), receive(contest, 1, 3), receive(contest, 2, 1)]
    for expected in papers:
        paper = post(contest, "/api/queue/claim-next", {}).json()["item"]
        assert paper["id"] == expected["id"]
        assert action(contest, paper, "review", reason="Unclear handwriting").status_code == 200


def test_takeover_invalidates_old_owner_and_old_version(contest):
    original = claimed(contest)
    assert grade(contest, original, who="other").status_code in (403, 409)
    assert action(contest, original, "takeover", "other", reason="Not an organizer").status_code == 403
    takeover = action(contest, original, "takeover", "admin", reason="Original laptop disconnected")
    assert takeover.status_code == 200, takeover.text
    replacement = takeover.json()["item"]
    assert replacement["version"] > original["version"]
    assert grade(contest, original).status_code == 409
    assert grade(contest, replacement).status_code in (403, 409)
    assert grade(contest, replacement, who="admin").status_code == 201
    assert team(contest)["slips_used"] == 1


@pytest.mark.parametrize("payload", [{"queue_id": 1}, {"queue_version": 1}])
def test_queue_reference_requires_both_parts(contest, payload):
    receive(contest)
    response = post(contest, "/api/slips", {"line": "1 1 1 99 101", **payload})
    assert response.status_code == 422
    assert state(contest)["slips"] == []


@pytest.mark.parametrize("line", ["2 1 1 99 101", "1 2 1 99 101"])
def test_claim_cannot_grade_different_physical_identity(contest, line):
    paper = claimed(contest)
    assert grade(contest, paper, line).status_code in (409, 422)
    assert item(contest, paper["id"])["status"] == "claimed"
    assert state(contest)["slips"] == []


@pytest.mark.parametrize("status", ["claimed", "review"])
def test_direct_entry_cannot_bypass_owned_or_held_paper(contest, status):
    paper = claimed(contest)
    if status == "review":
        assert action(contest, paper, "review", reason="Question unreadable").status_code == 200
    response = submit(contest, "1 1 1 99 101", who="admin")
    assert response.status_code == 409
    assert item(contest, paper["id"])["status"] == status
    assert state(contest)["slips"] == []


def test_clarification_resolution_preserves_identity_and_audited_notes(contest):
    paper = claimed(contest)
    held = action(contest, paper, "review", reason="LOWER BOUND ILLEGIBLE").json()["item"]
    assert held["status"] == "review" and not held["claimed_by"]
    assert action(contest, held, "resolve", reason="Guessing").status_code == 403
    resolved = action(contest, held, "resolve", "admin", reason="TEAM CONFIRMED 99").json()["item"]
    assert resolved["status"] == "waiting" and resolved["id"] == paper["id"]
    assert submit(contest, "1 1 1 99 101", who="other").status_code == 201
    done = item(contest, paper["id"])
    assert done["status"] == "graded" and done["source"] == "intake"
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        audit = repr(connection.execute("SELECT before_json,after_json FROM events").fetchall())
    assert "LOWER BOUND ILLEGIBLE" in audit and "TEAM CONFIRMED 99" in audit


def test_invalid_known_question_consumes_submission_and_supersedes_good(contest):
    assert submit(contest, "1 1 1 99 101").status_code == 201
    paper = receive(contest, number=4)
    response = action(contest, paper, "adjudicate", "admin", reason="Lower bound exceeds upper bound on the paper", question=1)
    assert response.status_code in (200, 201), response.text
    invalid = next(s for s in state(contest)["slips"] if s["slip_number"] == 4)
    assert invalid["invalid_reason"] and invalid["low"] in (None, "") and invalid["high"] in (None, "")
    assert invalid["counting"] and not invalid["good"]
    assert team(contest)["slips_used"] == 2 and team(contest)["good_count"] == 0
    assert int(team(contest)["score"]) == 80
    # A physically earlier paper entered later cannot displace serial 4.
    assert submit(contest, "1 2 1 98 102", who="other").status_code == 201
    assert team(contest)["good_count"] == 0
    correction = contest["client"].put(f"/api/slips/{invalid['id']}", headers=contest["admin"], json={
        "team_id": 1, "slip_number": 4, "question": 1, "low": "100", "high": "100", "version": invalid["version"]})
    assert correction.status_code == 200, correction.text
    assert not correction.json()["slip"]["invalid_reason"]
    assert team(contest)["good_count"] == 1 and team(contest)["slips_used"] == 3


@pytest.mark.parametrize("question", [None, 0, 4, True, "1"])
def test_adjudication_requires_known_integer_question(contest, question):
    paper = receive(contest)
    before = db_contents(contest)
    response = action(contest, paper, "adjudicate", "admin", reason="Cannot identify question", question=question)
    assert response.status_code == 422
    assert db_contents(contest) == before


@pytest.mark.parametrize("verb", ["review", "resolve", "takeover", "void", "adjudicate"])
@pytest.mark.parametrize("reason", ["", "   ", "\ud800", "bad\x00note"])
def test_queue_exceptions_require_usable_reason(contest, verb, reason):
    paper = claimed(contest)
    before = db_contents(contest)
    response = action(contest, paper, verb, "admin", reason=reason, **({"question": 1} if verb == "adjudicate" else {}))
    assert response.status_code == 422, response.text
    assert db_contents(contest) == before


def test_save_and_adjudication_race_commits_one_linked_grade(contest):
    paper = claimed(contest, who="admin")
    with ThreadPoolExecutor(max_workers=2) as pool:
        normal = pool.submit(grade, contest, paper, who="admin")
        invalid = pool.submit(action, contest, paper, "adjudicate", "admin", reason="Unreadable interval", question=1)
        responses = [normal.result(), invalid.result()]
    assert sorted(r.status_code for r in responses) in ([200, 409], [201, 409]), [r.text for r in responses]
    slips = state(contest)["slips"]
    assert len(slips) == 1 and item(contest, paper["id"])["graded_slip_id"] == slips[0]["id"]
    assert team(contest)["slips_used"] == 1


def test_void_and_save_race_cannot_leave_orphan_grade(contest):
    paper = claimed(contest, who="admin")
    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = pool.submit(grade, contest, paper, who="admin")
        voided = pool.submit(action, contest, paper, "void", "admin", reason="Duplicate physical photocopy")
        responses = [saved.result(), voided.result()]
    assert sorted(r.status_code for r in responses) in ([200, 409], [201, 409]), [r.text for r in responses]
    current = item(contest, paper["id"])
    assert len(state(contest)["slips"]) == (1 if current["status"] == "graded" else 0)


@pytest.mark.parametrize("operation", ["delete", "undo"])
@pytest.mark.parametrize("source", ["intake", "direct"])
def test_removing_grade_reconciles_real_paper_but_keeps_direct_retype(contest, operation, source):
    paper = receive(contest) if source == "intake" else None
    slip = submit(contest, "1 1 1 99 101").json()["slip"]
    paper = paper or queue(contest)["items"][0]
    if operation == "undo":
        response = post(contest, "/api/undo", {})
    else:
        response = contest["client"].delete(f"/api/slips/{slip['id']}?version={slip['version']}", headers=contest["grader"])
    assert response.status_code == 200, response.text
    current = item(contest, paper["id"])
    assert current["status"] == ("review" if source == "intake" else "void")
    assert team(contest)["slips_used"] == 0
    retry = submit(contest, "1 1 1 99 101")
    assert retry.status_code == (409 if source == "intake" else 201)


def test_correction_cannot_silently_move_received_identity(contest):
    paper = claimed(contest)
    slip = grade(contest, paper).json()["slip"]
    for team_id, number in [(2, 1), (1, 2)]:
        response = contest["client"].put(f"/api/slips/{slip['id']}", headers=contest["admin"], json={
            "team_id": team_id, "slip_number": number, "question": 1, "low": "99", "high": "101", "version": slip["version"]})
        assert response.status_code == 409
    assert item(contest, paper["id"])["team_id"] == 1


def test_void_frees_identity_but_preserves_history_and_blocks_replacement(contest):
    papers = [receive(contest, number=n) for n in range(1, 5)]
    assert team(contest)["slips_used"] == 0
    assert post(contest, "/api/intake", {"team_id": 1, "slip_number": 5}).status_code == 422
    assert action(contest, papers[0], "void", "admin", reason="Wrong team identified").status_code == 200
    replacement = receive(contest)
    assert replacement["id"] != papers[0]["id"]
    assert len(queue(contest)["items"]) == 5
    assert len([p for p in queue(contest)["items"] if p["status"] != "void"]) == 4
    assert import_workbook(contest["client"], contest["admin"]).status_code == 409
    assert contest["client"].put("/api/settings", headers=contest["admin"], json={"numbered_slips": False}).status_code in (409, 422)
    assert contest["client"].put("/api/settings", headers=contest["admin"], json={"slip_limit": 3}).status_code in (409, 422)


def test_receive_order_mode_preserves_direct_flow_and_disables_paper_features(contest):
    changed = contest["client"].put("/api/settings", headers=contest["admin"], json={"numbered_slips": False})
    assert changed.status_code == 200, changed.text
    for path, body in [("/api/intake", {"team_id": 1, "slip_number": 1}), ("/api/queue/claim-next", {})]:
        assert post(contest, path, body).status_code in (409, 422)
    assert contest["client"].get("/api/paper-codes?team_id=1", headers=contest["admin"]).status_code in (409, 422)
    assert submit(contest, "1 1 99 101").status_code == 201
    assert post(contest, "/api/undo", {}).status_code == 200
    assert submit(contest, "1 1 99 101").status_code == 201
    assert team(contest)["slips_used"] == 1


@pytest.mark.parametrize("operation", ["intake", "claim", "review", "resolve", "adjudicate", "save", "void", "void_graded", "delete", "undo"])
def test_disk_failure_rolls_back_paper_grade_audit_revision_and_retry_record(contest, monkeypatch, operation):
    paper = None
    if operation != "intake":
        paper = receive(contest, who="admin")
    if operation in ("review", "resolve", "save", "void_graded", "delete", "undo"):
        paper = action(contest, paper, "claim", "admin").json()["item"]
    if operation == "resolve":
        paper = action(contest, paper, "review", "admin", reason="Need clarification").json()["item"]
    if operation in ("void_graded", "delete", "undo"):
        slip = grade(contest, paper, who="admin").json()["slip"]
        paper = item(contest, paper["id"])
    path, method = "/api/intake", "post"
    body = {"team_id": 1, "slip_number": 1}
    if operation in ("claim", "review", "resolve", "adjudicate", "void", "void_graded"):
        verb = "void" if operation == "void_graded" else operation
        path = f"/api/queue/{paper['id']}/{verb}"
        body = {"version": paper["version"], **({"reason": "Fault injection exercise"} if operation != "claim" else {})}
        if operation == "adjudicate":
            body["question"] = 1
    elif operation == "save":
        path, body = "/api/slips", {"line": "1 1 1 99 101", "queue_id": paper["id"], "queue_version": paper["version"]}
    elif operation == "delete":
        path, method, body = f"/api/slips/{slip['id']}?version={slip['version']}", "delete", None
    elif operation == "undo":
        path, body = "/api/undo", {}
    request_headers = headers(contest, "admin", uuid.uuid4().hex)
    before = db_contents(contest)
    kwargs = {"headers": request_headers, **({"json": body} if body is not None else {})}
    def full_disk(*args, **kwargs):
        write_audit_event(*args, **kwargs)
        raise sqlite3.OperationalError("simulated full disk after paper audit and revision writes")
    with monkeypatch.context() as patch:
        patch.setattr("app.main.event", full_disk)
        patch.setattr("app.paper_workflow.event", full_disk)
        response = getattr(contest["client"], method)(path, **kwargs)
        assert response.status_code == 503, response.text
        assert db_contents(contest) == before
    successful = getattr(contest["client"], method)(path, **kwargs)
    assert successful.status_code in (200, 201), successful.text
    committed = db_contents(contest)
    replay = getattr(contest["client"], method)(path, **kwargs)
    assert replay.status_code == successful.status_code and replay.json() == successful.json()
    assert db_contents(contest) == committed


def test_frozen_feedback_hides_all_later_receipts_claims_notes_and_grades(contest):
    one = claimed(contest)
    two = receive(contest, number=2)
    assert action(contest, two, "adjudicate", "admin", reason="PRIVATE HANDWRITING NOTE", question=2).status_code in (200, 201)
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    frozen = feedback(contest)
    assert frozen["frozen"] is True
    assert grade(contest, one).status_code == 201
    receive(contest, team=2, number=4)
    three = claimed(contest, number=3, who="other")
    assert action(contest, three, "review", "other", reason="ANOTHER PRIVATE NOTE").status_code == 200
    assert feedback(contest) == frozen
    assert feedback(contest, 1)["teams"] == [t for t in frozen["teams"] if t["team_id"] == 1]
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        assert client.get("/api/team-results").json() == frozen
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": False}).status_code == 200
    live = feedback(contest)
    assert live != frozen
    assert next(t for t in live["teams"] if t["team_id"] == 1)["processing"] == dict(received_count=3,waiting_count=0,claimed_count=0,review_count=1,graded_count=2)


@pytest.mark.parametrize("keep_old_board", [True, False])
def test_old_frozen_database_never_substitutes_live_processing(contest, keep_old_board):
    assert submit(contest, "1 1 1 99 101").status_code == 201
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    historical = feedback(contest)
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        connection.execute("DELETE FROM metadata WHERE key='frozen_results'")
        if not keep_old_board:
            connection.execute("DELETE FROM metadata WHERE key='frozen_board'")
    receive(contest, number=2)
    assert submit(contest, "1 3 1 1 2", who="other").status_code == 201
    result = feedback(contest)
    if keep_old_board:
        for team_row in result["teams"]:
            old = next(t for t in historical["teams"] if t["team_id"] == team_row["team_id"])
            assert team_row["score"] == old["score"] and team_row["slips_used"] == old["slips_used"]
            assert team_row["question_results"] == old["question_results"]
            assert team_row["processing"] is None and team_row["slips"] is None
    else:
        assert result["teams"] == []
        assert contest["client"].get("/api/scoreboard").json()["standings"] == []


def test_public_feedback_has_an_exact_safe_allowlist(contest):
    paper = claimed(contest)
    assert action(contest, paper, "review", reason="PRIVATE-NOTE-DO-NOT-PUBLISH").status_code == 200
    assert submit(contest, "2 1 1 99 101", who="other").status_code == 201
    public = feedback(contest)
    assert set(public) == {"frozen", "updated_at", "settings", "teams"}
    assert set(public["settings"]) == {"contest_name", "question_count", "slip_limit"}
    for row in public["teams"]:
        assert set(row) == {"team_id", "team_name", "rank", "score", "good_count", "slips_used", "question_results", "processing", "slips"}
        assert set(row["processing"]) == {"received_count", "waiting_count", "claimed_count", "review_count", "graded_count"}
        for slip in row["slips"]:
            assert set(slip) == {"slip_number", "status", "question"}
    encoded = json.dumps(public)
    for private in ["PRIVATE-NOTE-DO-NOT-PUBLISH", "Ada", "Grace", contest["app"].state.admin_code, contest["app"].state.grader_code]:
        assert private not in encoded
    for row in queue(contest)["items"]:
        assert "claim_session" not in row and "session_token" not in row
    unknown = contest["client"].get("/api/team-results?team_id=999")
    assert unknown.status_code in (200, 404)
    if unknown.status_code == 200:
        assert unknown.json()["teams"] == []


def test_barcode_resolution_identifies_without_receiving_or_grading(contest):
    generation = state(contest)["contest_id"]
    code = make_code(generation, 1, 4)
    before = db_contents(contest)
    response = post(contest, "/api/barcode/resolve", {"code": code})
    assert response.status_code == 200, response.text
    assert response.json() == {"contest_id": generation, "team_id": 1, "team_name": "Pi-Rates", "slip_number": 4}
    assert db_contents(contest) == before
    scanned = post(contest, "/api/intake", {"code": code}).json()["item"]
    manual = receive(contest, number=4)
    assert scanned["id"] == manual["id"]
    assert team(contest)["slips_used"] == 0


@pytest.mark.parametrize("team_id,number,stale", [(999, 1, False), (1, 5, False), (1, 1, True)])
def test_barcode_rejects_wrong_event_unknown_team_and_over_limit(contest, team_id, number, stale):
    code = make_code(str(uuid.uuid4()) if stale else state(contest)["contest_id"], team_id, number)
    for path in ("/api/barcode/resolve", "/api/intake"):
        response = post(contest, path, {"code": code})
        assert response.status_code in (404, 409, 422), response.text
    assert queue(contest)["items"] == [] and state(contest)["slips"] == []


def test_reset_backup_restores_claims_adjudication_retry_and_frozen_feedback(contest, tmp_path):
    claim = claimed(contest)
    paper = receive(contest, number=2)
    key = uuid.uuid4().hex
    request_headers = headers(contest, "admin", key)
    body = {"version": paper["version"], "reason": "Known question invalid paper", "question": 2}
    path = f"/api/queue/{paper['id']}/adjudicate"
    adjudicated = contest["client"].post(path, headers=request_headers, json=body)
    assert adjudicated.status_code in (200, 201), adjudicated.text
    contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True})
    expected = feedback(contest)
    reset = post(contest, "/api/reset", {"confirm": "RESET CONTEST"}, "admin")
    assert reset.status_code == 200, reset.text
    assert queue(contest)["items"] == [] and state(contest)["teams"] == []
    restored = create_app(reset.json()["backup_file"])
    with TestClient(restored) as client:
        assert client.get("/api/team-results").json() == expected
        own = client.get("/api/queue", headers=contest["grader"]).json()["own_claim"]
        assert own["id"] == claim["id"] and own["version"] == claim["version"]
        replay = client.post(path, headers=request_headers, json=body)
        assert replay.json() == adjudicated.json()
        assert len(client.get("/api/state", headers=contest["admin"]).json()["slips"]) == 1


def test_old_numbered_database_backfills_legacy_without_invented_receipt(contest):
    assert submit(contest, "1 1 1 99 101").status_code == 201
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        connection.execute("DROP TABLE paper_queue")
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        paper = client.get("/api/queue", headers=contest["admin"]).json()["items"][0]
        assert paper["source"] == "legacy" and paper["status"] == "graded"
        assert paper["received_at"] is None and paper["received_by"] is None
        assert client.post("/api/undo", headers=contest["grader"], json={}).status_code == 200
        assert client.get("/api/queue", headers=contest["admin"]).json()["items"][0]["status"] == "void"


@pytest.mark.parametrize("path,body", [("/api/intake", {"team_id": 1, "slip_number": 1}), ("/api/queue/claim-next", {})])
def test_paper_mutations_reject_stale_contest_generation(contest, path, body):
    stale = headers(contest)
    assert post(contest, "/api/reset", {"confirm": "RESET CONTEST"}, "admin").status_code == 200
    assert import_workbook(contest["client"], contest["admin"]).status_code == 200
    response = contest["client"].post(path, headers=stale, json=body)
    assert response.status_code == 409
    assert queue(contest)["items"] == []


@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/queue", None), ("get", "/api/paper-codes?team_id=1", None),
    ("post", "/api/intake", {"team_id": 1, "slip_number": 1}),
    ("post", "/api/queue/claim-next", {}), ("post", "/api/barcode/resolve", {"code": "test"}),
])
def test_paper_private_routes_require_authentication(contest, method, path, body):
    response = getattr(contest["client"], method)(path, **({"json": body} if body is not None else {}))
    assert response.status_code == 401
