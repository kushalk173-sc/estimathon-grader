from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import create_app
from conftest import import_workbook, state, submit


def test_authentication_and_role_boundaries(contest):
    client = contest["client"]
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/scoreboard").status_code == 200
    for path in ("/api/state", "/api/audit", "/api/export", "/api/connection"):
        assert client.get(path).status_code in (401, 403)
    assert client.post("/api/login", json={"name": "Unknown", "code": "incorrect"}).status_code in (401, 403)
    assert client.post("/api/freeze", headers=contest["grader"], json={"frozen": True}).status_code == 403
    assert client.get("/api/export", headers=contest["grader"]).status_code == 403
    assert client.put("/api/settings", headers=contest["grader"], json={"base_score": 99}).status_code == 403
    assert import_workbook(client, contest["grader"]).status_code == 403


def test_grader_cannot_edit_or_delete_someone_elses_slip(contest):
    slip = submit(contest, "1 1 1 100 100").json()["slip"]
    data = {key: slip[key] for key in ("team_id", "slip_number", "question", "low", "high", "version")}
    data["high"] = "150"
    path = f"/api/slips/{slip['id']}"
    assert contest["client"].put(path, headers=contest["other"], json=data).status_code == 403
    assert contest["client"].delete(f"{path}?version={slip['version']}", headers=contest["other"]).status_code == 403
    assert contest["client"].put(path, headers=contest["admin"], json=data).status_code == 200


def test_undo_targets_only_own_latest_entry(contest):
    own = submit(contest, "1 1 1 100 100").json()["slip"]
    others = submit(contest, "2 1 1 100 100", who="other").json()["slip"]
    response = contest["client"].post("/api/undo", headers=contest["grader"], json={})
    assert response.status_code == 200, response.text
    ids = [row["id"] for row in state(contest)["slips"]]
    assert own["id"] not in ids
    assert others["id"] in ids


def test_undo_refuses_an_entry_changed_by_another_grader(contest):
    slip = submit(contest, "1 1 1 100 100").json()["slip"]
    data = {key: slip[key] for key in ("team_id", "slip_number", "question", "low", "high", "version")}
    data["high"] = "200"
    response = contest["client"].put(f"/api/slips/{slip['id']}", headers=contest["admin"], json=data)
    assert response.status_code == 200, response.text
    assert contest["client"].post("/api/undo", headers=contest["grader"], json={}).status_code == 409
    assert len(state(contest)["slips"]) == 1


def test_freeze_retains_public_snapshot_while_private_grading_continues(contest):
    client = contest["client"]
    before = client.get("/api/scoreboard").json()
    assert client.post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    assert submit(contest, "1 1 1 100 100").status_code == 201
    frozen = client.get("/api/scoreboard").json()
    assert frozen["frozen"] is True
    assert frozen["standings"] == before["standings"]
    assert state(contest)["standings"] != frozen["standings"]
    assert "questions" not in frozen and "slips" not in frozen and "answers" not in frozen
    assert client.post("/api/freeze", headers=contest["admin"], json={"frozen": False}).status_code == 200
    live = client.get("/api/scoreboard").json()
    assert live["frozen"] is False
    assert live["standings"] == state(contest)["standings"]
    team = next(row for row in live["standings"] if row["team_id"] == 1)
    assert team["question_results"][0] == {"question": 1, "status": "good", "ratio": "1"}
    assert team["question_results"][1] == {"question": 2, "status": "blank", "ratio": None}
    for row in live["standings"]:
        for result in row["question_results"]:
            assert set(result) == {"question", "status", "ratio"}


def test_persistence_survives_reopening_database(contest):
    assert submit(contest, "1 1 1 100 100").status_code == 201
    expected = state(contest)
    app = create_app(contest["app"].state.db_path)
    assert app.state.admin_code == contest["app"].state.admin_code
    with TestClient(app) as client:
        response = client.get("/api/state", headers=contest["admin"])
        assert response.status_code == 200, response.text
        actual = response.json()
    assert actual["slips"] == expected["slips"]
    assert actual["standings"] == expected["standings"]


def test_invalid_import_is_atomic(contest):
    before = state(contest)
    duplicate = import_workbook(contest["client"], contest["admin"], teams=[(1, "New"), (1, "Duplicate")])
    assert 400 <= duplicate.status_code < 500
    after = state(contest)
    for key in ("teams", "questions", "settings", "standings"):
        assert after[key] == before[key]


def test_formula_without_cached_answer_is_rejected(contest):
    response = import_workbook(contest["client"], contest["admin"], answers=[(1, "=50+50", ""), (2, 200, ""), (3, 300, "")])
    assert 400 <= response.status_code < 500, response.text
    assert state(contest)["questions"][0]["answer"] == "100"


def test_import_cannot_replace_in_progress_contest(contest):
    assert submit(contest, "1 1 1 100 100").status_code == 201
    response = import_workbook(contest["client"], contest["admin"])
    assert response.status_code == 409, response.text
    assert len(state(contest)["slips"]) == 1


def test_settings_reject_reduction_below_existing_slips(contest):
    assert submit(contest, "1 4 3 300 300").status_code == 201
    client = contest["client"]
    assert 400 <= client.put("/api/settings", headers=contest["admin"], json={"slip_limit": 3}).status_code < 500
    assert 400 <= client.put("/api/settings", headers=contest["admin"], json={"question_count": 2}).status_code < 500
    assert state(contest)["settings"]["slip_limit"] == 4
    assert state(contest)["settings"]["question_count"] == 3


def test_workbook_export_and_audit(contest):
    slip = submit(contest, "1 1 1 100 200").json()["slip"]
    response = contest["client"].get("/api/export", headers=contest["admin"])
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content), data_only=True)
    assert {"Standings", "Slips", "Audit", "Answers", "Settings"}.issubset(workbook.sheetnames)
    assert workbook["Slips"].max_row >= 2
    assert workbook["Standings"].max_row == 3
    assert any("Pi-Rates" in row for row in workbook["Standings"].iter_rows(values_only=True))
    audit = contest["client"].get("/api/audit", headers=contest["admin"])
    assert audit.status_code == 200
    team = next(row for row in audit.json()["teams"] if row["id"] == 1)
    cell = next(row for row in team["cells"] if row["question"] == 1)
    assert cell["slip_id"] == slip["id"]
    assert cell["good"] is True


def test_export_does_not_create_spreadsheet_formulas_from_names(contest):
    response = import_workbook(contest["client"], contest["admin"], teams=[(1, "+SUM(1,1)"), (2, "@SUM(1,1)")])
    assert response.status_code == 200, response.text
    exported = contest["client"].get("/api/export", headers=contest["admin"])
    workbook = load_workbook(BytesIO(exported.content), data_only=False)
    assert all(cell.data_type != "f" for sheet in workbook for row in sheet for cell in row)
    assert workbook["Standings"]["C2"].value.startswith("'")
    assert workbook["Standings"]["C3"].value.startswith("'")


def test_template_is_a_valid_workbook(contest):
    response = contest["client"].get("/api/template")
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content))
    assert {"Teams", "Answers", "Settings"}.issubset(workbook.sheetnames)


def test_demo_is_explicit_and_does_not_overwrite_existing_contest(contest):
    client = contest["client"]
    response = client.post("/api/demo", headers=contest["admin"], json={"confirm": "LOAD DEMO"})
    assert response.status_code == 409
    assert len(state(contest)["teams"]) == 2
    assert client.post("/api/reset", headers=contest["admin"], json={"confirm": "wrong"}).status_code >= 400
    assert len(state(contest)["teams"]) == 2
    response = client.post("/api/reset", headers=contest["admin"], json={"confirm": "RESET CONTEST"})
    assert response.status_code == 200, response.text
    assert client.post("/api/demo", headers=contest["admin"], json={"confirm": "LOAD DEMO"}).status_code == 200
    current = state(contest)
    assert len(current["teams"]) == 60
    assert len(current["questions"]) == 13
    assert len(current["slips"]) > 0


def test_offline_qr_code_endpoint(contest):
    response = contest["client"].get("/api/qr", params={"url": "http://192.168.1.10:8000"})
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    response = contest["client"].get("/api/qr", params={"url": "javascript:alert(1)"})
    assert response.status_code >= 400
