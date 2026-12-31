from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import create_app


def workbook_bytes(*, teams=None, answers=None, settings=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Teams"
    sheet.append(["Team Number", "Team Name"])
    for row in teams or [(1, "Pi-Rates"), (2, "Order of Magnitude")]:
        sheet.append(row)
    sheet = workbook.create_sheet("Answers")
    sheet.append(["Question", "Answer", "Text"])
    for row in answers or [(1, 100, "Practice one"), (2, 200, "Practice two"), (3, 300, "Practice three")]:
        sheet.append(row)
    sheet = workbook.create_sheet("Settings")
    sheet.append(["Key", "Value"])
    values = {
        "contest_name": "Test Estimathon",
        "question_count": 3,
        "slip_limit": 4,
        "base_score": 10,
        "miss_multiplier": 2,
        "numbered_slips": True,
    }
    values.update(settings or {})
    for row in values.items():
        sheet.append(row)
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def login(client, name, code):
    response = client.post("/api/login", json={"name": name, "code": code})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def import_workbook(client, headers, **kwargs):
    return client.post(
        "/api/import", headers=headers,
        files={"file": ("contest.xlsx", workbook_bytes(**kwargs), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )


@pytest.fixture
def contest(tmp_path):
    app = create_app(tmp_path / "contest.db")
    with TestClient(app) as client:
        admin = login(client, "Organizer", app.state.admin_code)
        grader = login(client, "Ada", app.state.grader_code)
        other = login(client, "Grace", app.state.grader_code)
        response = import_workbook(client, admin)
        assert response.status_code == 200, response.text
        yield {"app": app, "client": client, "admin": admin, "grader": grader, "other": other}


def submit(contest, line, *, who="grader", allow_duplicate=False):
    return contest["client"].post(
        "/api/slips", headers=contest[who],
        json={"line": line, "allow_duplicate": allow_duplicate},
    )


def state(contest):
    response = contest["client"].get("/api/state", headers=contest["admin"])
    assert response.status_code == 200, response.text
    return response.json()
