"""Organizer-only, transactional roster maintenance on disposable contests."""
from pathlib import Path
from uuid import uuid4

import pytest

from app import roster
from app.database import get_meta, read, set_meta, transaction
from app.main import build_board, build_team_results
from conftest import import_workbook, state


URL = "/api/roster/trim-to-56"
BODY = {"confirm": "REMOVE TEAMS 57-60"}


@pytest.fixture
def full_roster(contest):
    response = import_workbook(contest["client"], contest["admin"],
                               teams=[(team, f"Team {team}") for team in range(1, 61)])
    assert response.status_code == 200
    return contest


def headers(contest, who="admin"):
    return {**contest[who], "X-Contest-ID": state(contest)["contest_id"]}


def snapshot(path):
    with read(path) as conn:
        return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
                for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}


@pytest.mark.parametrize("who,expected", [(None, 401), ("grader", 403)])
def test_requires_organizer(full_roster, who, expected):
    contest = full_roster
    path = contest["app"].state.db_path
    before = snapshot(path)
    request_headers = headers(contest, who) if who else {}
    response = contest["client"].post(URL, headers=request_headers, json=BODY)
    assert response.status_code == expected
    assert snapshot(path) == before


@pytest.mark.parametrize("body", [{}, {"confirm": "REMOVE TEAMS 57–60"}, {"confirm": "wrong"},
                                  {"confirm": None}, {**BODY, "team_count": 55}, {"confirm": 56}])
def test_confirmation_is_exact_and_extra_fields_rejected(full_roster, body):
    contest = full_roster
    path = contest["app"].state.db_path
    before = snapshot(path)
    assert contest["client"].post(URL, headers=headers(contest), json=body).status_code == 422
    assert snapshot(path) == before


@pytest.mark.parametrize("header,expected", [(None, 422), ("", 422), ("invalid", 422),
                                           (str(uuid4()), 409)])
def test_requires_current_canonical_contest_header(full_roster, header, expected):
    contest = full_roster
    path = contest["app"].state.db_path
    before = snapshot(path)
    request_headers = dict(contest["admin"])
    if header is not None:
        request_headers["X-Contest-ID"] = header
    assert contest["client"].post(URL, headers=request_headers, json=BODY).status_code == expected
    assert snapshot(path) == before


@pytest.mark.parametrize("change,expected", [("revoke", 401), ("demote", 403), ("replace_contest", 409)])
def test_rechecks_authorization_and_contest_under_write_lock(full_roster, monkeypatch, change, expected):
    contest = full_roster
    path = contest["app"].state.db_path
    request_headers = headers(contest)
    token = contest["admin"]["Authorization"].removeprefix("Bearer ")
    original = roster.trim_roster
    after_race = []

    def race(*args, **kwargs):
        with transaction(path) as conn:
            if change == "revoke":
                conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            elif change == "demote":
                conn.execute("UPDATE sessions SET role='grader' WHERE token=?", (token,))
            else:
                set_meta(conn, "contest_id", str(uuid4()))
        after_race.append(snapshot(path))
        return original(*args, **kwargs)

    monkeypatch.setattr(roster, "trim_roster", race)
    assert contest["client"].post(URL, headers=request_headers, json=BODY).status_code == expected
    assert snapshot(path) == after_race[0]


def test_preserves_history_surviving_rows_and_replays(full_roster):
    contest = full_roster
    path = contest["app"].state.db_path
    request_headers = headers(contest)
    requests = {}
    for team in (1, 56, 57, 58, 60):
        request = {"line": f"{team} 1 1 50 150"}
        keyed_headers = {**request_headers, "Idempotency-Key": f"roster-grade-{team}"}
        response = contest["client"].post("/api/slips", headers=keyed_headers, json=request)
        assert response.status_code == 201
        requests[team] = (keyed_headers, request, response.json())
    intake_headers = {**request_headers, "Idempotency-Key": "roster-intake-59"}
    assert contest["client"].post("/api/intake", headers=intake_headers,
                                  json={"team_id": 59, "slip_number": 1}).status_code == 200
    with transaction(path) as conn:
        conn.execute("UPDATE slips SET deleted=1 WHERE team_id=58")
    before = snapshot(path)
    response = contest["client"].post(URL, headers=request_headers, json=BODY)
    assert response.status_code == 200
    result = response.json()
    assert result["changed"] and result["team_count"] == 56
    assert result["removed_slips"] == 3 and result["removed_active_slips"] == 2
    assert result["removed_queue_items"] == 4 and result["removed_cached_responses"] == 4
    assert Path(result["backup_file"]).name == result["backup_file"]
    assert snapshot(path.parent / "backups" / result["backup_file"]) == before
    after = snapshot(path)
    for table in ("teams", "slips", "paper_queue"):
        team_column = 0 if table == "teams" else 1
        assert after[table] == [row for row in before[table] if row[team_column] <= 56]
    for table in ("sessions", "questions"):
        assert after[table] == before[table]
    assert after["events"][:-1] == before["events"]
    assert after["events"][-1][1] == "trim_roster_to_56"
    assert after["events"][-1][3] == "Organizer"
    with read(path) as conn:
        assert get_meta(conn, "contest_id") == request_headers["X-Contest-ID"]
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    for team in (1, 56, 57, 58, 60):
        keyed_headers, request, previous = requests[team]
        replay = contest["client"].post("/api/slips", headers=keyed_headers, json=request)
        assert replay.status_code == (201 if team <= 56 else 422)
        if team <= 56:
            assert replay.json() == previous
    assert contest["client"].post("/api/intake", headers=intake_headers,
                                  json={"team_id": 59, "slip_number": 1}).status_code == 422
    assert snapshot(path) == after
    second = contest["client"].post(URL, headers=request_headers, json=BODY)
    assert second.status_code == 200 and second.json()["changed"] is False
    assert snapshot(path) == after


def test_preserves_frozen_values_and_ties(full_roster):
    contest = full_roster
    path = contest["app"].state.db_path
    with transaction(path) as conn:
        board, results = build_board(conn), build_team_results(conn)
        order = [57, 1, 58, 2, 3, 59, 60] + list(range(4, 57))
        by_team = {row["team_id"]: row for row in board["standings"]}
        frozen = [{**by_team[team], "rank": 1 if index == 0 else 2 if index < 4 else index + 1,
                   "score": "11" if index == 0 else "22" if index < 4 else str(100 + index)}
                  for index, team in enumerate(order)]
        board["standings"] = frozen
        result_by_team = {row["team_id"]: row for row in results["teams"]}
        results["teams"] = [{**result_by_team[row["team_id"]], **row} for row in frozen]
        set_meta(conn, "frozen_board", board)
        set_meta(conn, "frozen_results", results)
        settings = get_meta(conn, "settings")
        settings["frozen"] = True
        set_meta(conn, "settings", settings)
    assert contest["client"].post(URL, headers=headers(contest), json=BODY).status_code == 200
    with read(path) as conn:
        assert get_meta(conn, "settings") == settings
        for key, old, collection in (("frozen_board", board, "standings"), ("frozen_results", results, "teams")):
            new = get_meta(conn, key)
            assert [row["rank"] for row in new[collection]][:3] == [1, 1, 3]
            expected = [row for row in old[collection] if row["team_id"] <= 56]
            for previous, current in zip(expected, new[collection], strict=True):
                assert {k: v for k, v in previous.items() if k != "rank"} == {k: v for k, v in current.items() if k != "rank"}
            assert {k: v for k, v in old.items() if k != collection} == {k: v for k, v in new.items() if k != collection}


def test_rejects_other_rosters_without_backups_or_changes(contest):
    path = contest["app"].state.db_path
    before = snapshot(path)
    backups = list((path.parent / "backups").glob("*trim*"))
    assert contest["client"].post(URL, headers=headers(contest), json=BODY).status_code == 409
    assert snapshot(path) == before
    assert list((path.parent / "backups").glob("*trim*")) == backups


@pytest.mark.parametrize("failure", ["backup", "delete"])
def test_failure_rolls_back_every_roster_change(full_roster, monkeypatch, failure):
    contest = full_roster
    path = contest["app"].state.db_path
    if failure == "backup":
        def fail(*args):
            raise OSError("fixture backup failure")
        monkeypatch.setattr(roster, "snapshot_before_change", fail)
    else:
        with transaction(path) as conn:
            conn.execute("CREATE TRIGGER fail_trim BEFORE DELETE ON teams BEGIN SELECT RAISE(ABORT, 'fixture delete failure'); END")
    before = snapshot(path)
    assert contest["client"].post(URL, headers=headers(contest), json=BODY).status_code == 503
    assert snapshot(path) == before


def test_does_not_add_global_limit_to_future_imports(full_roster):
    contest = full_roster
    assert contest["client"].post(URL, headers=headers(contest), json=BODY).status_code == 200
    response = import_workbook(contest["client"], contest["admin"],
                               teams=[(team, f"Next event {team}") for team in range(1, 61)])
    assert response.status_code == 200
    assert len(state(contest)["teams"]) == 60
