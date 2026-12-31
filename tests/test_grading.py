from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import import_workbook, state, submit


def test_scoring_inclusive_bounds_and_narrow_interval(contest):
    first = submit(contest, "1 1 1 100 100")
    assert first.status_code in (200, 201), first.text
    result = first.json()
    assert result["slip"]["good"] is True
    assert int(result["slip"]["ratio"]) == 1
    assert int(result["standing"]["score"]) == 44
    second = submit(contest, "1 2 2 100 200")
    assert second.status_code in (200, 201)
    assert int(second.json()["standing"]["score"]) == 26
    third = submit(contest, "1 3 3 300 600")
    assert third.status_code in (200, 201)
    assert int(third.json()["standing"]["score"]) == 15
    assert third.json()["standing"]["good_count"] == 3


def test_highest_slip_number_wins_even_when_entered_first(contest):
    latest = submit(contest, "1 4 1 100 100")
    assert latest.status_code in (200, 201)
    earlier = submit(contest, "1 1 1 1 10")
    assert earlier.status_code in (200, 201)
    assert earlier.json()["slip"]["counting"] is False
    assert int(earlier.json()["standing"]["score"]) == 44
    assert earlier.json()["standing"]["slips_used"] == 2
    slips = state(contest)["slips"]
    assert [s["slip_number"] for s in slips if s["counting"]] == [4]


def test_latest_incorrect_slip_replaces_earlier_good_answer(contest):
    assert submit(contest, "1 1 1 100 100").status_code in (200, 201)
    latest = submit(contest, "1 2 1 1 10")
    assert latest.status_code in (200, 201)
    assert latest.json()["standing"]["good_count"] == 0
    assert int(latest.json()["standing"]["score"]) == 80
    assert latest.json()["standing"]["slips_used"] == 2


def test_ratio_floor_uses_exact_decimal_values(contest):
    response = import_workbook(contest["client"], contest["admin"], answers=[(1, "0.2", "Exact decimal"), (2, 200, ""), (3, 300, "")])
    assert response.status_code in (200, 201), response.text
    response = submit(contest, "1 1 1 0.1 0.29999999999999999999999999999999999999999")
    assert response.status_code in (200, 201), response.text
    assert int(response.json()["slip"]["ratio"]) == 2
    assert int(response.json()["standing"]["score"]) == 48


@pytest.mark.parametrize("number", ["1e-100", "1e100"])
def test_numeric_extremes_roundtrip_without_precision_loss(contest, number):
    response = import_workbook(contest["client"], contest["admin"], answers=[(1, number, "Extreme number"), (2, 200, ""), (3, 300, "")])
    assert response.status_code == 200, response.text
    response = submit(contest, f"1 1 1 {number} {number}")
    assert response.status_code == 201, response.text
    assert response.json()["slip"]["good"] is True
    assert int(response.json()["slip"]["ratio"]) == 1
    assert int(state(contest)["standings"][0]["score"]) == 44


def test_equivalent_scientific_notation_triggers_duplicate_warning(contest):
    response = import_workbook(contest["client"], contest["admin"], answers=[(1, "1e-100", "Extreme number"), (2, 200, ""), (3, 300, "")])
    assert response.status_code == 200
    assert submit(contest, "1 1 1 1e-100 1e100").status_code == 201
    duplicate = submit(contest, "1 2 1 10e-101 10e99")
    assert duplicate.status_code == 409, duplicate.text
    assert len(state(contest)["slips"]) == 1


@pytest.mark.parametrize("low,high", [("1e2", "1K"), ("100", "1,000"), ("100", "2m"), ("100", "3B")])
def test_number_shorthand(contest, low, high):
    response = submit(contest, f"1 1 1 {low} {high}")
    assert response.status_code in (200, 201), response.text
    assert response.json()["slip"]["good"] is True


@pytest.mark.parametrize("line", [
    "999 1 1 1 100", "1 1 0 1 100", "1 1 4 1 100", "1 0 1 1 100", "1 5 1 1 100",
    "1 1 1 200 100", "1 1 1 0 100", "1 1 1 -1 100", "1 1 1 NaN 100", "1 1 1 1 Infinity",
    "1 1 1 1 1e101", "1 1 1 1e-101 100", "1 1 1 banana 100", "1 1 1 1", "1 1 1 1 100 extra",
])
def test_bad_input_has_no_side_effects(contest, line):
    before = state(contest)
    response = submit(contest, line)
    assert 400 <= response.status_code < 500, response.text
    after = state(contest)
    assert after["slips"] == before["slips"]
    assert after["standings"] == before["standings"]


def test_duplicate_warning_requires_explicit_override(contest):
    assert submit(contest, "1 1 1 100 1k").status_code in (200, 201)
    duplicate = submit(contest, "1 2 1 1e2 1000")
    assert duplicate.status_code == 409
    assert len(state(contest)["slips"]) == 1
    assert submit(contest, "1 2 1 100 1000", allow_duplicate=True).status_code in (200, 201)
    assert len(state(contest)["slips"]) == 2
    assert submit(contest, "1 2 2 100 1000", allow_duplicate=True).status_code == 409


def test_receive_order_mode_assigns_numbers_and_enforces_total_limit(contest):
    response = contest["client"].put("/api/settings", headers=contest["admin"], json={"numbered_slips": False})
    assert response.status_code in (200, 201), response.text
    for n in range(1, 5):
        response = submit(contest, f"1 1 100 {100 + n}")
        assert response.status_code in (200, 201), response.text
        assert response.json()["slip"]["slip_number"] == n
    response = submit(contest, "1 2 100 200")
    assert response.status_code == 409, response.text
    assert len(state(contest)["slips"]) == 4


def test_concurrent_graders_cannot_overrun_slip_limit(contest):
    response = contest["client"].put("/api/settings", headers=contest["admin"], json={"numbered_slips": False})
    assert response.status_code in (200, 201)
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda n: submit(contest, f"1 1 100 {110+n}"), range(6)))
    assert sum(r.status_code in (200, 201) for r in responses) == 4, [r.text for r in responses]
    assert all(r.status_code in (201, 409) for r in responses)
    slips = state(contest)["slips"]
    assert len(slips) == 4
    assert sorted(s["slip_number"] for s in slips) == [1, 2, 3, 4]


def test_concurrent_duplicate_slip_number_only_commits_once(contest):
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda n: submit(contest, f"1 1 1 100 {110+n}"), range(2)))
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert len(state(contest)["slips"]) == 1


def test_receive_order_correction_releases_capacity_without_reusing_sequence(contest):
    client = contest["client"]
    assert client.put("/api/settings", headers=contest["admin"], json={"numbered_slips": False}).status_code == 200
    slips = [submit(contest, f"1 1 100 {101 + n}").json()["slip"] for n in range(4)]
    first = slips[0]
    assert client.delete(f"/api/slips/{first['id']}?version={first['version']}", headers=contest["grader"]).status_code == 200
    response = submit(contest, "1 2 100 200")
    assert response.status_code == 201, response.text
    assert response.json()["slip"]["slip_number"] == 5
    assert response.json()["standing"]["slips_used"] == 4
    assert client.put("/api/settings", headers=contest["admin"], json={"numbered_slips": True}).status_code >= 400


def test_edit_checks_version_and_recalculates(contest):
    original = submit(contest, "1 1 1 100 100").json()["slip"]
    data = {key: original[key] for key in ("team_id", "slip_number", "question", "low", "high", "version")}
    data.update(low="1", high="10")
    response = contest["client"].put(f"/api/slips/{original['id']}", headers=contest["grader"], json=data)
    assert response.status_code in (200, 201), response.text
    assert int(response.json()["standing"]["score"]) == 80
    assert response.json()["slip"]["version"] > original["version"]
    conflict = contest["client"].put(f"/api/slips/{original['id']}", headers=contest["grader"], json=data)
    assert conflict.status_code == 409


def test_delete_reinstates_previous_answer_and_releases_slot(contest):
    assert submit(contest, "1 1 1 100 100").status_code in (200, 201)
    latest = submit(contest, "1 2 1 1 10").json()["slip"]
    response = contest["client"].delete(f"/api/slips/{latest['id']}?version={latest['version']}", headers=contest["grader"])
    assert response.status_code in (200, 201), response.text
    standings = state(contest)["standings"]
    team = next(row for row in standings if row["team_id"] == 1)
    assert int(team["score"]) == 44
    assert team["slips_used"] == 1
    assert submit(contest, "1 2 2 100 200").status_code in (200, 201)


def test_ties_share_rank(contest):
    rows = state(contest)["standings"]
    assert rows[0]["score"] == rows[1]["score"]
    assert rows[0]["rank"] == rows[1]["rank"]
