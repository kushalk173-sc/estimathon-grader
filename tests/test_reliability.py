"""Regression tests for response loss, stale tabs and recoverable contest changes."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from conftest import import_workbook, state, submit, workbook_bytes


def request_headers(contest, key=None, who="grader", generation=None):
    result = {**contest[who], "X-Contest-ID": generation or state(contest)["contest_id"]}
    if key is not None:
        result["Idempotency-Key"] = key
    return result


def test_four_simultaneous_retries_create_exactly_one_slip(contest):
    headers = request_headers(contest, uuid.uuid4().hex)
    body = {"line": "1 1 1 99 101"}
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda _: contest["client"].post("/api/slips", headers=headers, json=body), range(4)))
    assert all(response.status_code == 201 for response in responses)
    assert all(response.json() == responses[0].json() for response in responses)
    assert len(state(contest)["slips"]) == 1
    with sqlite3.connect(contest["app"].state.db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM events WHERE action='create'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 1


def test_response_replay_survives_new_application_instance(contest):
    headers = request_headers(contest, uuid.uuid4().hex)
    body = {"line": "1 1 1 99 101"}
    first = contest["client"].post("/api/slips", headers=headers, json=body)
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        replay = client.post("/api/slips", headers=headers, json=body)
        assert replay.status_code == first.status_code == 201
        assert replay.json() == first.json()
    assert len(state(contest)["slips"]) == 1


def test_reused_key_with_different_payload_or_operation_is_conflict(contest):
    headers = request_headers(contest, uuid.uuid4().hex)
    assert contest["client"].post("/api/slips", headers=headers, json={"line": "1 1 1 99 101"}).status_code == 201
    assert contest["client"].post("/api/slips", headers=headers, json={"line": "1 2 1 99 102"}).status_code == 409
    assert contest["client"].post("/api/undo", headers=headers, json={}).status_code == 409
    assert len(state(contest)["slips"]) == 1


def test_keys_are_scoped_to_grader_session(contest):
    key = uuid.uuid4().hex
    for team, who in [(1, "grader"), (2, "other")]:
        response = contest["client"].post("/api/slips", headers=request_headers(contest, key, who), json={"line": f"{team} 1 1 99 101"})
        assert response.status_code == 201
    assert len(state(contest)["slips"]) == 2


def test_failed_transaction_does_not_remember_or_partially_save_request(contest, monkeypatch):
    headers = request_headers(contest, uuid.uuid4().hex)
    body = {"line": "1 1 1 99 101"}

    def disk_error(*args, **kwargs):
        raise sqlite3.OperationalError("simulated full disk after insert")

    with monkeypatch.context() as patch:
        patch.setattr("app.main.event", disk_error)
        response = contest["client"].post("/api/slips", headers=headers, json=body)
        assert response.status_code == 503
        assert state(contest)["slips"] == []
        with sqlite3.connect(contest["app"].state.db_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 0
    assert contest["client"].post("/api/slips", headers=headers, json=body).status_code == 201
    assert len(state(contest)["slips"]) == 1


def test_retrying_undo_does_not_remove_another_entry(contest):
    assert submit(contest, "1 1 1 99 101").status_code == 201
    second = submit(contest, "1 2 2 199 201").json()["slip"]
    headers = request_headers(contest, uuid.uuid4().hex)
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda _: contest["client"].post("/api/undo", headers=headers, json={}), range(4)))
    assert all(response.status_code == 200 for response in responses)
    remaining = state(contest)["slips"]
    assert len(remaining) == 1 and remaining[0]["id"] != second["id"]


def test_edit_and_delete_replay_precedes_version_and_existence_checks(contest):
    slip = submit(contest, "1 1 1 99 101").json()["slip"]
    headers = request_headers(contest, uuid.uuid4().hex)
    body = {"team_id": 1, "slip_number": 1, "question": 1, "low": "100", "high": "100", "version": 1}
    first = contest["client"].put(f"/api/slips/{slip['id']}", headers=headers, json=body)
    second = contest["client"].put(f"/api/slips/{slip['id']}", headers=headers, json=body)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert first.json()["slip"]["version"] == 2
    headers = request_headers(contest, uuid.uuid4().hex)
    first = contest["client"].delete(f"/api/slips/{slip['id']}?version=2", headers=headers)
    second = contest["client"].delete(f"/api/slips/{slip['id']}?version=2", headers=headers)
    assert first.status_code == second.status_code == 200
    assert state(contest)["slips"] == []


def test_replay_cannot_reintroduce_a_slip_after_reset(contest):
    headers = request_headers(contest, uuid.uuid4().hex)
    body = {"line": "1 1 1 99 101"}
    assert contest["client"].post("/api/slips", headers=headers, json=body).status_code == 201
    reset = contest["client"].post("/api/reset", headers=contest["admin"], json={"confirm": "RESET CONTEST"})
    assert reset.status_code == 200
    replay = contest["client"].post("/api/slips", headers=headers, json=body)
    assert replay.status_code == 409
    # Even legacy callers without the generation header cannot replay old keys.
    legacy = {k: v for k, v in headers.items() if k != "X-Contest-ID"}
    assert contest["client"].post("/api/slips", headers=legacy, json=body).status_code == 409
    assert state(contest)["slips"] == []


@pytest.mark.parametrize("method,path,body", [
    ("post", "/api/slips", {"line": "1 1 1 99 101"}),
    ("put", "/api/slips/1", {"team_id": 1, "slip_number": 1, "question": 1, "low": "99", "high": "101", "version": 1}),
    ("delete", "/api/slips/1?version=1", None),
    ("post", "/api/undo", {}),
    ("put", "/api/settings", {"contest_name": "Stale title"}),
    ("post", "/api/freeze", {"frozen": True}),
    ("post", "/api/demo", {"confirm": "LOAD DEMO"}),
    ("post", "/api/reset", {"confirm": "RESET CONTEST"}),
])
def test_stale_generation_blocks_every_contest_mutation(contest, method, path, body):
    stale = request_headers(contest, who="admin")
    assert contest["client"].post("/api/reset", headers=stale, json={"confirm": "RESET CONTEST"}).status_code == 200
    before = state(contest)
    kwargs = {"headers": stale}
    if body is not None:
        kwargs["json"] = body
    result = getattr(contest["client"], method)(path, **kwargs)
    assert result.status_code == 409, result.text
    assert state(contest) == before


def test_import_changes_generation_and_stale_import_cannot_replace_it(contest):
    stale = request_headers(contest, who="admin")
    result = import_workbook(contest["client"], stale, teams=[(3, "New Team")])
    assert result.status_code == 200
    assert result.json()["contest_id"] != stale["X-Contest-ID"]
    backup = Path(result.json()["backup_file"])
    assert backup.is_file()
    with sqlite3.connect(backup) as connection:
        assert connection.execute("SELECT name FROM teams WHERE id=1").fetchone()[0] == "Pi-Rates"
    before = state(contest)
    assert import_workbook(contest["client"], stale).status_code == 409
    assert state(contest) == before


def test_conditional_poll_requires_both_revision_and_generation(contest):
    current = state(contest)
    response = contest["client"].get("/api/state", headers=contest["grader"], params={"revision": current["revision"], "contest_id": current["contest_id"]})
    assert response.json() == {"unchanged": True, "revision": current["revision"], "contest_id": current["contest_id"]}
    for query in [{"revision": current["revision"]}, {"revision": current["revision"], "contest_id": str(uuid.uuid4())}]:
        assert "slips" in contest["client"].get("/api/state", headers=contest["grader"], params=query).json()
    assert submit(contest, "1 1 1 99 101").status_code == 201
    response = contest["client"].get("/api/state", headers=contest["grader"], params={"revision": current["revision"], "contest_id": current["contest_id"]})
    assert len(response.json()["slips"]) == 1


def test_live_backup_is_private_consistent_and_independent(contest, tmp_path):
    assert submit(contest, "1 1 1 99 101").status_code == 201
    assert contest["client"].get("/api/backup").status_code == 401
    assert contest["client"].get("/api/backup", headers=contest["grader"]).status_code == 403
    response = contest["client"].get("/api/backup", headers=contest["admin"])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    downloaded = tmp_path / "downloaded.db"
    downloaded.write_bytes(response.content)
    assert submit(contest, "1 2 2 199 201").status_code == 201
    with sqlite3.connect(downloaded) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM slips").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 3


def test_backups_remain_transactionally_consistent_during_writes(contest, tmp_path):
    def write(number):
        response = submit(contest, f"1 {number} 1 99 {100 + number}")
        assert response.status_code == 201

    with ThreadPoolExecutor(max_workers=4) as workers:
        futures = [workers.submit(write, number) for number in range(1, 5)]
        for number in range(4):
            response = contest["client"].get("/api/backup", headers=contest["admin"])
            assert response.status_code == 200
            destination = tmp_path / f"concurrent-backup-{number}.db"
            destination.write_bytes(response.content)
            with sqlite3.connect(destination) as connection:
                assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                saved = connection.execute("SELECT COUNT(*) FROM slips").fetchone()[0]
                logged = connection.execute("SELECT COUNT(*) FROM events WHERE action='create'").fetchone()[0]
                assert saved == logged
        for future in futures:
            future.result()
    assert len(state(contest)["slips"]) == 4


def test_reset_saves_exact_recoverable_snapshot(contest):
    headers = request_headers(contest, uuid.uuid4().hex)
    assert contest["client"].post("/api/slips", headers=headers, json={"line": "1 1 1 99 101"}).status_code == 201
    before = state(contest)
    result = contest["client"].post("/api/reset", headers=contest["admin"], json={"confirm": "RESET CONTEST"})
    assert result.status_code == 200
    backup = Path(result.json()["backup_file"])
    assert backup.parent == contest["app"].state.db_path.parent / "backups"
    with sqlite3.connect(backup) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM slips").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM idempotency").fetchone()[0] == 1
        assert json.loads(connection.execute("SELECT value FROM metadata WHERE key='contest_id'").fetchone()[0]) == before["contest_id"]
    restored = create_app(backup)
    with TestClient(restored) as client:
        recovered = client.get("/api/state", headers=contest["admin"])
        assert recovered.status_code == 200
        assert recovered.json() == before


def test_failed_backup_prevents_reset_or_import(contest, monkeypatch):
    def fail(*_):
        raise OSError("simulated full disk")
    monkeypatch.setattr("app.main.snapshot_before_change", fail)
    before = state(contest)
    reset = contest["client"].post("/api/reset", headers=contest["admin"], json={"confirm": "RESET CONTEST"})
    assert reset.status_code == 503
    assert import_workbook(contest["client"], contest["admin"]).status_code == 503
    assert state(contest) == before


@pytest.mark.parametrize("key", ["", "short", "a" * 129, "invalid key", "../../request"])
def test_invalid_request_keys_are_rejected_without_writes(contest, key):
    response = contest["client"].post("/api/slips", headers=request_headers(contest, key), json={"line": "1 1 1 99 101"})
    assert response.status_code == 422
    assert state(contest)["slips"] == []


@pytest.mark.parametrize("field,value", [("team_id", True), ("team_id", 1.5), ("question", 1.0), ("slip_number", False), ("version", 1.0), ("low", True), ("allow_duplicate", "false")])
def test_edit_rejects_coercible_but_invalid_json_types(contest, field, value):
    slip = submit(contest, "1 1 1 99 101").json()["slip"]
    body = {"team_id": 1, "slip_number": 1, "question": 1, "low": "99", "high": "101", "version": 1}
    body[field] = value
    response = contest["client"].put(f"/api/slips/{slip['id']}", headers=contest["grader"], json=body)
    assert response.status_code == 422
    assert state(contest)["slips"][0]["version"] == 1


@pytest.mark.parametrize("url", ["http://[::1", "http://[bad]/", "http://127.0.0.1:banana", "http://127.0.0.1:65536", "http://127.0.0.1:0", "http://0.0.0.0", "http://127.0.0.1\n.evil.test"])
def test_malformed_qr_urls_return_validation_error(contest, url):
    assert contest["client"].get("/api/qr", params={"url": url}).status_code == 422


def test_importing_factory_does_not_initialize_default_database(tmp_path):
    target = tmp_path / "should-not-exist.db"
    script = "import os; os.environ['ESTIMATHON_DB'] = " + repr(str(target)) + "; from app.main import create_app"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert not target.exists()


@pytest.mark.parametrize("field,value", [("name", "bad\ud800name"), ("code", "bad\udfffcode"), ("name", "bad\x00name"),
                                         ("name", "bad\uffffname"), ("code", "bad\ncode"), ("name", "\ud800" * 61)])
def test_login_rejects_invalid_unicode_without_server_error(contest, field, value):
    body = {"name": "Valid Grader", "code": contest["app"].state.grader_code}
    body[field] = value
    response = contest["client"].post("/api/login", content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


def test_login_preserves_legitimate_unicode_names(contest):
    response = contest["client"].post("/api/login", json={"name": "Zoë 陈 🚀", "code": contest["app"].state.grader_code})
    assert response.status_code == 200
    assert response.json()["name"] == "Zoë 陈 🚀"


def test_validation_error_does_not_echo_invalid_unicode_extra_field(contest):
    body = {"line": "1 1 1 99 101", "\ud800": "invalid extra field"}
    response = contest["client"].post("/api/slips", headers={**contest["grader"], "Content-Type": "application/json"}, content=json.dumps(body))
    assert response.status_code == 422


def test_invalid_unicode_in_unknown_setting_still_returns_validation_error(contest):
    response = contest["client"].put("/api/settings", headers={**contest["admin"], "Content-Type": "application/json"},
                                     content=json.dumps({"bad\ud800setting": 1}))
    assert response.status_code == 422
