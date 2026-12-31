"""Public projector and shared clock use only disposable contests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import pytest
from fastapi.testclient import TestClient

from app.database import get_meta, read
from app.main import create_app
from app import presentation
from conftest import import_workbook, state, submit


@pytest.fixture
def clock(monkeypatch):
    instant = [datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)]
    monkeypatch.setattr(presentation, "utc_now", lambda: instant[0])
    return instant


def frame(contest):
    response = contest["client"].get("/api/projector")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def headers(contest, who="admin", key=None, contest_id=None):
    result = {**contest[who], "X-Contest-ID": contest_id or state(contest)["contest_id"]}
    if key:
        result["Idempotency-Key"] = key
    return result


def action(contest, name, *, version=None, who="admin", key=None, **extra):
    version = frame(contest)["display"]["version"] if version is None else version
    return contest["client"].post("/api/presentation", headers=headers(contest, who, key),
                                  json={"action": name, "version": version, **extra})


def test_default_public_contract_is_safe_and_gets_do_not_write(contest, clock):
    assert submit(contest, "1 1 1 97 103").status_code == 201
    before = state(contest)
    result = frame(contest)
    assert set(result) == {"board", "display", "pending"}
    assert result["board"] == contest["client"].get("/api/scoreboard").json()
    assert result["pending"] == []
    assert result["display"] == {
        "mode": "round", "phase": "ready", "duration_seconds": 1800, "remaining_seconds": 1800,
        "server_now": clock[0].isoformat(), "ends_at": None, "version": 0,
    }
    for _ in range(3):
        frame(contest)
    assert state(contest) == before
    with read(contest["app"].state.db_path) as conn:
        assert get_meta(conn, "presentation") is None
    payload = json.dumps(result)
    for secret in (contest["app"].state.admin_code, contest["app"].state.grader_code,
                   "Practice one", "Organizer", "Ada", "session_token", '"low"', '"high"', '"answer"'):
        assert secret not in payload


def test_clock_start_pause_resume_uses_shared_time_and_survives_restart(contest, clock):
    assert action(contest, "set_duration", duration_seconds=120).status_code == 200
    started = action(contest, "start").json()["display"]
    assert started["ends_at"] == (clock[0] + timedelta(seconds=120)).isoformat()
    assert started["phase"] == "running"
    clock[0] += timedelta(seconds=21.25)
    paused = action(contest, "pause").json()["display"]
    assert paused["remaining_seconds"] == 99
    assert paused["ends_at"] is None and paused["phase"] == "paused"
    clock[0] += timedelta(hours=2)
    assert frame(contest)["display"]["remaining_seconds"] == 99
    resumed = action(contest, "resume").json()["display"]
    assert resumed["ends_at"] == (clock[0] + timedelta(seconds=98.75)).isoformat()
    reopened = create_app(contest["app"].state.db_path)
    clock[0] += timedelta(seconds=8.5)
    with TestClient(reopened) as client:
        restored = client.get("/api/projector").json()
    assert restored == frame(contest)
    assert restored["display"]["remaining_seconds"] == 91
    assert restored["display"]["phase"] == "running"


def test_expiry_is_derived_without_writes_or_automatic_final_reveal(contest, clock):
    assert action(contest, "set_duration", duration_seconds=60).status_code == 200
    started = action(contest, "start").json()["display"]
    before = state(contest)
    clock[0] += timedelta(seconds=60)
    expired = frame(contest)["display"]
    assert expired["phase"] == "finalising" and expired["mode"] == "round"
    assert expired["remaining_seconds"] == 0 and expired["ends_at"] is None
    assert expired["version"] == started["version"]
    clock[0] += timedelta(days=1)
    assert frame(contest)["display"]["remaining_seconds"] == 0
    assert state(contest) == before
    assert action(contest, "pause").status_code == 409
    # The submission deadline never prevents staff grading papers already held.
    assert submit(contest, "1 1 1 99 101").status_code == 201
    assert action(contest, "reveal").json()["display"]["phase"] == "final"


def test_duration_change_is_explicit_reset_and_round_mode_preserves_running_clock(contest, clock):
    action(contest, "start")
    initial = frame(contest)["display"]
    clock[0] += timedelta(seconds=12)
    switched = action(contest, "round").json()["display"]
    assert switched["phase"] == "running" and switched["ends_at"] == initial["ends_at"]
    assert action(contest, "set_duration", duration_seconds=120).status_code == 409
    assert action(contest, "end").json()["display"]["phase"] == "finalising"
    assert action(contest, "reveal").json()["display"]["mode"] == "final"
    returned = action(contest, "round").json()["display"]
    assert returned["mode"] == "round" and returned["phase"] == "finalising"
    reset = action(contest, "set_duration", duration_seconds=300).json()["display"]
    assert (reset["mode"], reset["phase"], reset["remaining_seconds"]) == ("round", "ready", 300)


@pytest.mark.parametrize("name", ["start", "pause", "resume", "end", "reveal", "round"])
def test_only_organizer_may_control_projector(contest, name):
    assert action(contest, name, who="grader").status_code == 403
    assert contest["client"].post("/api/presentation", json={"action": name, "version": 0}).status_code == 401


@pytest.mark.parametrize("payload", [
    {"action": "start"}, {"action": "start", "version": True}, {"action": "start", "version": -1},
    {"action": "start", "version": "0"}, {"action": "set_duration", "version": 0},
    {"action": "set_duration", "version": 0, "duration_seconds": 59},
    {"action": "set_duration", "version": 0, "duration_seconds": 14401},
    {"action": "set_duration", "version": 0, "duration_seconds": True},
    {"action": "start", "version": 0, "duration_seconds": 60},
    {"action": "start", "version": 0, "extra": "ignored?"},
    {"action": "unknown", "version": 0},
])
def test_invalid_control_requests_never_change_clock(contest, payload):
    before = state(contest)
    response = contest["client"].post("/api/presentation", headers=headers(contest), json=payload)
    assert response.status_code == 422
    assert state(contest) == before


def test_contest_guard_required_and_old_tabs_cannot_start_new_contest(contest, clock):
    missing = contest["client"].post("/api/presentation", headers=contest["admin"], json={"action": "start", "version": 0})
    assert missing.status_code == 422
    old_headers = headers(contest)
    assert action(contest, "start").status_code == 200
    reset = contest["client"].post("/api/reset", headers=old_headers, json={"confirm": "RESET CONTEST"})
    assert reset.status_code == 200
    fresh = frame(contest)["display"]
    assert (fresh["version"], fresh["phase"], fresh["remaining_seconds"]) == (0, "ready", 1800)
    stale = contest["client"].post("/api/presentation", headers=old_headers, json={"action": "start", "version": 0})
    assert stale.status_code == 409
    assert frame(contest)["display"] == fresh


def test_import_creates_fresh_presentation_without_changing_original_schema(contest, clock):
    assert action(contest, "set_duration", duration_seconds=90).status_code == 200
    assert action(contest, "reveal").status_code == 200
    assert import_workbook(contest["client"], contest["admin"]).status_code == 200
    assert frame(contest)["display"]["phase"] == "ready"
    assert frame(contest)["display"]["remaining_seconds"] == 1800


def test_concurrent_start_has_single_winner_and_retry_does_not_restart_clock(contest, clock):
    request_headers = headers(contest)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: contest["client"].post("/api/presentation", headers=request_headers,
                           json={"action": "start", "version": 0}), range(2)))
    assert sorted(response.status_code for response in results) == [200, 409]
    assert frame(contest)["display"]["version"] == 1
    assert action(contest, "set_duration", duration_seconds=120, version=0).status_code == 409


def test_idempotency_replays_after_restart_and_rejects_changed_request(contest, clock):
    body = {"action": "start", "version": 0}
    request_headers = headers(contest, key="clock-start-request")
    first = contest["client"].post("/api/presentation", headers=request_headers, json=body)
    assert first.status_code == 200
    clock[0] += timedelta(seconds=25)
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        replay = client.post("/api/presentation", headers=request_headers, json=body)
        assert replay.status_code == 200 and replay.json() == first.json()
        assert client.get("/api/projector").json()["display"]["remaining_seconds"] == 1775
        assert client.post("/api/presentation", headers=request_headers,
                           json={"action": "end", "version": 1}).status_code == 409


def test_simultaneous_identical_start_retries_record_one_change(contest, clock):
    request_headers = headers(contest, key="simultaneous-clock-start")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: contest["client"].post("/api/presentation", headers=request_headers,
                           json={"action": "start", "version": 0}), range(2)))
    assert [response.status_code for response in results] == [200, 200]
    assert results[0].json() == results[1].json()
    assert frame(contest)["display"]["version"] == 1
    with read(contest["app"].state.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM events WHERE action='presentation_start'").fetchone()[0] == 1


def test_pending_is_recorded_queue_only_and_freeze_hides_changes(contest, clock):
    client = contest["client"]
    assert submit(contest, "1 1 1 97 103").status_code == 201
    result = client.post("/api/intake", headers=contest["grader"], json={"team_id": 1, "slip_number": 2})
    assert result.status_code == 200, result.text
    review = client.post("/api/intake", headers=contest["grader"],
                         json={"team_id": 2, "slip_number": 1, "reason": "Private handwriting note"})
    assert review.status_code == 200, review.text
    assert frame(contest)["pending"] == [{"team_id": 1, "count": 1}, {"team_id": 2, "count": 1}]
    claimed = client.post("/api/queue/claim-next", headers=contest["grader"], json={})
    assert claimed.status_code == 200 and claimed.json()["item"]["status"] == "claimed"
    assert frame(contest)["pending"] == [{"team_id": 1, "count": 1}, {"team_id": 2, "count": 1}]
    # Voided or already-graded records do not inflate the pending count.
    item = review.json()["item"]
    cancelled = client.post(f"/api/queue/{item['id']}/void", headers=contest["admin"],
                            json={"version": item["version"], "reason": "Private duplicate receipt"})
    assert cancelled.status_code == 200
    assert frame(contest)["pending"] == [{"team_id": 1, "count": 1}]
    assert "Private handwriting note" not in json.dumps(frame(contest))
    client.post("/api/freeze", headers=contest["admin"], json={"frozen": True})
    frozen = frame(contest)
    assert frozen["pending"] is None
    assert submit(contest, "2 2 2 199 201").status_code == 201
    assert frame(contest)["board"] == frozen["board"]
    assert frame(contest)["pending"] is None


def test_final_reveal_unfreezes_latest_results_and_records_audit(contest, clock):
    client = contest["client"]
    assert submit(contest, "1 1 1 99 101").status_code == 201
    client.post("/api/freeze", headers=contest["admin"], json={"frozen": True})
    frozen = frame(contest)["board"]
    frozen_results = client.get("/api/team-results").json()
    assert submit(contest, "2 1 2 199 201").status_code == 201
    assert client.post("/api/intake", headers=contest["grader"],
                       json={"team_id": 2, "slip_number": 2}).status_code == 200
    reveal = action(contest, "reveal")
    assert reveal.status_code == 200
    result = reveal.json()
    assert result["display"]["mode"] == "final" and result["display"]["phase"] == "final"
    assert result["board"]["frozen"] is False and result["board"] != frozen
    assert result["board"]["standings"] == state(contest)["standings"]
    assert result["pending"] == [{"team_id": 2, "count": 1}]
    assert client.get("/api/team-results").json() != frozen_results
    with read(contest["app"].state.db_path) as conn:
        assert get_meta(conn, "frozen_board") is None and get_meta(conn, "frozen_results") is None
        audit = conn.execute("SELECT before_json,after_json FROM events WHERE action='presentation_reveal'").fetchone()
    assert json.loads(audit["before_json"])["scores_frozen"] is True
    assert json.loads(audit["after_json"])["scores_frozen"] is False
