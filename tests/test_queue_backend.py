"""Small integration checks around queue migration and identifier boundaries."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from conftest import login, state, submit


def test_switching_receive_order_setup_backfills_grades_immediately(contest):
    client = contest["client"]
    assert client.put("/api/settings", headers=contest["admin"], json={"numbered_slips": False}).status_code == 200
    assert submit(contest, "1 1 99 101").status_code == 201
    assert client.get("/api/queue", headers=contest["admin"]).status_code == 409
    assert client.put("/api/settings", headers=contest["admin"], json={"numbered_slips": True}).status_code == 200
    queue = client.get("/api/queue", headers=contest["admin"]).json()
    assert len(queue["items"]) == 1
    paper = queue["items"][0]
    assert paper["status"] == "graded" and paper["source"] == "legacy"
    assert paper["received_at"] is None and paper["received_by"] is None
    repeated = client.post("/api/intake", headers=contest["admin"], json={"team_id": 1, "slip_number": 1})
    assert repeated.status_code == 200 and repeated.json()["item"]["id"] == paper["id"]


def test_seed_demo_backfills_without_restart_or_invented_receipts(tmp_path):
    application = create_app(tmp_path / "demo.db")
    application.state.seed_demo()
    with TestClient(application) as client:
        headers = login(client, "Organizer", application.state.admin_code)
        snapshot = client.get("/api/state", headers=headers).json()
        queue = client.get("/api/queue", headers=headers).json()
        assert len(queue["items"]) == len(snapshot["slips"]) > 0
        assert all(item["source"] == "legacy" and item["received_at"] is None and item["status"] == "graded" for item in queue["items"])
        assert sum(team["processing"]["received_count"] for team in client.get("/api/team-results").json()["teams"]) == 0


@pytest.mark.parametrize("field", ["queue_id", "queue_version"])
def test_queue_integer_overflow_returns_validation_error(contest, field):
    body = {"line": "1 1 1 99 101", "queue_id": 1, "queue_version": 1}
    body[field] = 10 ** 100
    assert contest["client"].post("/api/slips", headers=contest["grader"], json=body).status_code == 422
    assert state(contest)["slips"] == []


def test_paper_path_and_version_overflow_never_reach_sqlite_binding(contest):
    client = contest["client"]
    paper = client.post("/api/intake", headers=contest["grader"], json={"team_id": 1, "slip_number": 1}).json()["item"]
    assert client.post(f"/api/queue/{10 ** 100}/claim", headers=contest["grader"], json={"version": 1}).status_code == 422
    assert client.post(f"/api/queue/{paper['id']}/claim", headers=contest["grader"], json={"version": 10 ** 100}).status_code == 422
    assert client.get("/api/queue", headers=contest["grader"]).json()["items"][0]["status"] == "waiting"


def test_own_entry_flag_uses_exact_session_even_for_same_name_organizers(contest):
    client = contest["client"]
    first = login(client, "Same Name", contest["app"].state.admin_code)
    second = login(client, "Same Name", contest["app"].state.admin_code)
    assert client.post("/api/slips", headers=first, json={"line": "1 1 1 99 101"}).status_code == 201
    own = client.get("/api/state", headers=first).json()["slips"][0]
    other = client.get("/api/state", headers=second).json()["slips"][0]
    assert own["is_own"] is True and own["can_edit"] is True
    assert other["is_own"] is False and other["can_edit"] is True


def test_adjudication_preserves_complete_grade_before_and_after_in_audit(contest):
    client = contest["client"]
    original = submit(contest, "1 1 1 99 101").json()["slip"]
    paper = client.get("/api/queue", headers=contest["admin"]).json()["items"][0]
    response = client.post(f"/api/queue/{paper['id']}/adjudicate", headers=contest["admin"],
                           json={"version": paper["version"], "question": 2, "reason": "The paper is invalid for its actual question."})
    assert response.status_code == 200
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        row = connection.execute("SELECT before_json,after_json FROM events WHERE action='adjudicate' AND slip_id=?", (original["id"],)).fetchone()
    before, after = map(json.loads, row)
    assert (before["question"], before["low"], before["high"]) == (1, "99", "101")
    assert (after["question"], after["low"], after["high"]) == (2, "", "")
    assert after["invalid_reason"] == "The paper is invalid for its actual question."
    assert before["version"] == 1 and after["version"] == 2
    assert "session_token" not in before and "session_token" not in after


def test_voiding_a_graded_receipt_preserves_grade_deletion_evidence(contest):
    client = contest["client"]
    original = submit(contest, "1 1 1 99 101").json()["slip"]
    paper = client.get("/api/queue", headers=contest["admin"]).json()["items"][0]
    response = client.post(f"/api/queue/{paper['id']}/void", headers=contest["admin"],
                           json={"version": paper["version"], "reason": "Wrong physical receipt recorded."})
    assert response.status_code == 200
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        row = connection.execute("SELECT before_json,after_json FROM events WHERE action='void_grade' AND slip_id=?", (original["id"],)).fetchone()
    before, after = map(json.loads, row)
    assert before["deleted"] == 0 and after["deleted"] == 1
    assert (before["question"], before["low"], before["high"]) == (1, "99", "101")
    assert after["version"] == before["version"] + 1
    assert "session_token" not in before and "session_token" not in after
