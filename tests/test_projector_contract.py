"""Public projector data must be exact, complete, private and freeze consistently."""

import json

from fastapi.testclient import TestClient

from app.main import create_app
from conftest import import_workbook, state, submit


TOP_KEYS = {"frozen", "updated_at", "settings", "standings"}
SETTINGS_KEYS = {"contest_name", "question_count", "slip_limit"}
TEAM_KEYS = {"rank", "team_id", "team_name", "good_count", "slips_used", "score", "question_results"}
CELL_KEYS = {"question", "status", "ratio"}
PRIVATE_KEYS = {"answer", "answers", "questions", "low", "high", "minimum", "maximum", "bounds", "interval",
                "grader", "admin_code", "grader_code", "token", "session_token", "sessions", "authorization",
                "slips", "events", "created_at", "updated_by", "can_edit", "is_own"}


def public_board(contest):
    response = contest["client"].get("/api/scoreboard")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def assert_contract(board):
    assert set(board) == TOP_KEYS
    assert set(board["settings"]) == SETTINGS_KEYS
    assert isinstance(board["frozen"], bool)
    assert isinstance(board["updated_at"], str)
    question_count = board["settings"]["question_count"]
    identifiers = []
    for team in board["standings"]:
        assert set(team) == TEAM_KEYS
        assert isinstance(team["team_id"], int) and not isinstance(team["team_id"], bool)
        assert isinstance(team["team_name"], str)
        assert isinstance(team["score"], str) and team["score"].isdigit()
        assert isinstance(team["rank"], int) and team["rank"] >= 1
        identifiers.append(team["team_id"])
        assert [cell["question"] for cell in team["question_results"]] == list(range(1, question_count + 1))
        for cell in team["question_results"]:
            assert set(cell) == CELL_KEYS
            assert cell["status"] in {"good", "miss", "blank"}
            if cell["status"] == "good":
                assert isinstance(cell["ratio"], str) and cell["ratio"].isdigit()
            else:
                assert cell["ratio"] is None
        assert team["good_count"] == sum(cell["status"] == "good" for cell in team["question_results"])
    assert len(identifiers) == len(set(identifiers))

    def inspect(value):
        if isinstance(value, dict):
            assert not PRIVATE_KEYS.intersection(value)
            for child in value.values():
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)

    inspect(board)


def test_public_projection_recursively_contains_only_public_fields(contest):
    # Populate mixed states so private bounds, names, answer text and tokens exist
    # in the source database and cannot disappear merely because it is empty.
    assert submit(contest, "1 1 1 97 103").status_code == 201
    assert submit(contest, "1 2 2 1 2", who="other").status_code == 201
    assert submit(contest, "2 1 3 297 303", who="admin").status_code == 201
    live = public_board(contest)
    assert_contract(live)
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    frozen = public_board(contest)
    assert_contract(frozen)
    for board in (live, frozen):
        payload = json.dumps(board)
        for private in (contest["app"].state.admin_code, contest["app"].state.grader_code,
                        "Practice one", "Practice two", "Practice three", "Organizer", "Ada", "Grace"):
            assert private not in payload
        for who in ("admin", "grader", "other"):
            assert contest[who]["Authorization"].removeprefix("Bearer ") not in payload


def test_freeze_preserves_every_public_field_across_edits_settings_and_restart(contest):
    slip = submit(contest, "1 1 1 99 101").json()["slip"]
    before = public_board(contest)
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    expected = {**before, "frozen": True}
    assert public_board(contest) == expected
    assert submit(contest, "2 1 2 199 201").status_code == 201
    edited = {key: slip[key] for key in ("team_id", "slip_number", "question", "low", "high", "version")}
    edited.update(low="1", high="2")
    assert contest["client"].put(f"/api/slips/{slip['id']}", headers=contest["admin"], json=edited).status_code == 200
    settings = {"contest_name": "After freeze", "base_score": 17, "miss_multiplier": 3, "ratio_rule": "ceil_minus_one", "slip_limit": 5}
    assert contest["client"].put("/api/settings", headers=contest["admin"], json=settings).status_code == 200
    assert public_board(contest) == expected
    # Repeating freeze must not replace the original snapshot with current data.
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    assert public_board(contest) == expected
    reopened = create_app(contest["app"].state.db_path)
    with TestClient(reopened) as client:
        assert client.get("/api/scoreboard").json() == expected
    assert state(contest)["standings"] != expected["standings"]
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": False}).status_code == 200
    resumed = public_board(contest)
    assert_contract(resumed)
    assert resumed["frozen"] is False
    assert resumed["settings"]["contest_name"] == "After freeze"
    assert resumed["settings"]["slip_limit"] == 5
    assert resumed["standings"] == state(contest)["standings"]
    assert resumed["updated_at"] != before["updated_at"]


def test_projector_serializes_huge_scores_and_ratios_without_float_rounding(contest):
    assert submit(contest, "1 1 1 1e-100 1e100").status_code == 201
    board = public_board(contest)
    assert_contract(board)
    row = next(team for team in board["standings"] if team["team_id"] == 1)
    assert row["score"] == str((10 + 10 ** 200) * 4)
    assert row["question_results"][0] == {"question": 1, "status": "good", "ratio": str(10 ** 200)}
    assert row["rank"] == 2  # Exact large integers are ranked server-side.
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    assert public_board(contest) == {**board, "frozen": True}


def test_projector_legacy_zero_ratio_is_a_good_result_not_a_blank(contest):
    response = contest["client"].put("/api/settings", headers=contest["admin"], json={"ratio_rule": "ceil_minus_one"})
    assert response.status_code == 200
    assert submit(contest, "1 1 1 100 100").status_code == 201
    board = public_board(contest)
    assert_contract(board)
    row = next(team for team in board["standings"] if team["team_id"] == 1)
    assert row["good_count"] == 1 and row["score"] == "40"
    assert row["question_results"][0] == {"question": 1, "status": "good", "ratio": "0"}
    assert row["question_results"][1] == {"question": 2, "status": "blank", "ratio": None}


def test_latest_wrong_result_is_distinct_from_blank_and_replaces_earlier_good(contest):
    assert submit(contest, "1 3 1 1 2").status_code == 201
    # Earlier-numbered correct slip arrives later; the board must stay wrong.
    assert submit(contest, "1 1 1 99 101").status_code == 201
    assert submit(contest, "1 2 2 199 201").status_code == 201
    board = public_board(contest)
    assert_contract(board)
    row = next(team for team in board["standings"] if team["team_id"] == 1)
    assert row["question_results"] == [
        {"question": 1, "status": "miss", "ratio": None},
        {"question": 2, "status": "good", "ratio": "1"},
        {"question": 3, "status": "blank", "ratio": None},
    ]
    assert row["good_count"] == 1 and row["slips_used"] == 3 and row["score"] == "44"


def test_team_numbers_remain_roster_identifiers_when_ranks_change(contest):
    assert import_workbook(contest["client"], contest["admin"], teams=[(42, "Forty Two"), (7, "Seven")]).status_code == 200
    initial = public_board(contest)
    assert [(row["team_id"], row["rank"]) for row in initial["standings"]] == [(7, 1), (42, 1)]
    assert submit(contest, "42 1 1 100 100").status_code == 201
    changed = public_board(contest)
    assert_contract(changed)
    assert [(row["team_id"], row["rank"]) for row in changed["standings"]] == [(42, 1), (7, 2)]
    assert {row["team_id"]: row["team_name"] for row in changed["standings"]} == {42: "Forty Two", 7: "Seven"}
