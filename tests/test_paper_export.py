"""Private exports retain paper exceptions without creating formulas or credentials."""

from io import BytesIO

from openpyxl import load_workbook

from app.workbooks import parse_workbook
from conftest import state, submit


def exported(contest):
    response = contest["client"].get("/api/export", headers=contest["admin"])
    assert response.status_code == 200, response.text
    return response.content, load_workbook(BytesIO(response.content), data_only=False)


def rows(sheet):
    values = list(sheet.values)
    return [dict(zip(values[0], row)) for row in values[1:]]


def test_export_retains_adjudication_and_receipt_without_fabricated_bounds(contest):
    client, admin = contest["client"], contest["admin"]
    response = client.post("/api/intake", headers=admin, json={
        "team_id": 1, "slip_number": 1, "reason": "=1+1 handwritten note",
    })
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    response = client.post(f"/api/queue/{item['id']}/adjudicate", headers=admin, json={
        "version": item["version"], "question": 1, "reason": "@invalid bounds on paper",
    })
    assert response.status_code == 200, response.text
    slip_id = response.json()["slip"]["id"]
    raw, book = exported(contest)
    slip = rows(book["Slips"])[0]
    paper = rows(book["Intake"])[0]
    assert slip["Minimum"] is None and slip["Maximum"] is None
    assert slip["Invalid interval reason"] == "'@invalid bounds on paper"
    assert paper["Graded Slip ID"] == slip_id
    assert paper["Source"] == "intake" and paper["Received UTC"]
    assert paper["Reason"] == "'@invalid bounds on paper"
    assert all(cell.data_type != "f" for sheet in book for row in sheet for cell in row)
    # Setup roundtrip does not try to replay paper history.
    settings, teams, questions = parse_workbook(raw)
    current = state(contest)
    assert teams == current["teams"] and questions == current["questions"]
    assert settings == current["settings"]


def test_intake_export_omits_claim_tokens_and_does_not_invent_receipt_time(contest):
    assert submit(contest, "1 1 1 100 100").status_code == 201
    client = contest["client"]
    response = client.post("/api/intake", headers=contest["grader"], json={"team_id": 2, "slip_number": 1})
    assert response.status_code == 200, response.text
    response = client.post("/api/queue/claim-next", headers=contest["grader"], json={})
    assert response.status_code == 200, response.text
    _, book = exported(contest)
    papers = {row["Team"]: row for row in rows(book["Intake"])}
    assert papers[1]["Source"] == "direct" and papers[1]["Received UTC"] is None
    assert papers[2]["Status"] == "claimed" and papers[2]["Claimed by"] == "Ada"
    assert papers[2]["Received UTC"] is not None
    values = str(list(book["Intake"].values))
    for role in ("admin", "grader", "other"):
        assert contest[role]["Authorization"].removeprefix("Bearer ") not in values
    assert "claim_session" not in values


def test_empty_intake_sheet_is_present_for_fresh_contest(contest):
    _, book = exported(contest)
    assert "Intake" in book.sheetnames and book["Intake"].max_row == 1
