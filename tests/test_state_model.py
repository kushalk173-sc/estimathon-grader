"""Random operations checked against an independent in-memory contest model."""
from fractions import Fraction
import random

from conftest import import_workbook, state


def test_six_hundred_mixed_operations_match_reference_model(contest):
    client, auth = contest["client"], contest["admin"]
    assert import_workbook(client, auth, teams=[(i, f"Team {i}") for i in range(1, 13)],
                           answers=[(i, i * 100, "") for i in range(1, 14)],
                           settings={"question_count": 13, "slip_limit": 18}).status_code == 200
    rng = random.Random(739151)
    model = {}
    base, multiplier, rule = 10, 2, "floor"
    frozen = None
    accepted = 0
    for step in range(600):
        operation = rng.choices(["add", "edit", "delete", "invalid", "settings", "freeze"], [45, 23, 13, 10, 5, 4])[0]
        if operation == "add" or operation in ("edit", "delete") and not model:
            team = rng.randint(1, 12)
            available = sorted(set(range(1, 19)) - {row["slip_number"] for row in model.values() if row["team_id"] == team})
            if not available:
                continue
            number, question = rng.choice(available), rng.randint(1, 13)
            low = rng.randint(1, question * 100 + 30)
            high = low + rng.randint(0, question * 100 + 50)
            data = dict(team_id=team, slip_number=number, question=question, low=str(low), high=str(high), version=1)
            response = client.post("/api/slips", headers=auth,
                                   json={"line": f"{team} {number} {question} {low} {high}", "allow_duplicate": True})
            assert response.status_code == 201, response.text
            model[response.json()["slip"]["id"]] = data
            accepted += 1
        elif operation == "edit":
            slip_id = rng.choice(list(model))
            original = model[slip_id]
            updated = {**original, "question": rng.randint(1, 13), "low": str(rng.randint(1, 100))}
            updated["high"] = str(rng.randint(100, 1800))
            response = client.put(f"/api/slips/{slip_id}", headers=auth, json={**updated, "allow_duplicate": True})
            assert response.status_code == 200, response.text
            updated["version"] += 1
            model[slip_id] = updated
            accepted += 1
        elif operation == "delete":
            slip_id = rng.choice(list(model))
            response = client.delete(f"/api/slips/{slip_id}?version={model[slip_id]['version']}", headers=auth)
            assert response.status_code == 200, response.text
            del model[slip_id]
            accepted += 1
        elif operation == "invalid":
            before = state(contest)["revision"]
            line = rng.choice(["999 1 1 10 20", "1 1 99 10 20", "1 1 1 0 20", "1 1 1 20 10", "1 1 1 nan 100"])
            response = client.post("/api/slips", headers=auth, json={"line": line})
            assert 400 <= response.status_code < 500
            assert state(contest)["revision"] == before
        elif operation == "settings":
            base, multiplier = rng.randint(1, 100), rng.randint(1, 5)
            rule = rng.choice(["floor", "ceil_minus_one"])
            response = client.put("/api/settings", headers=auth, json={"base_score": base, "miss_multiplier": multiplier, "ratio_rule": rule})
            assert response.status_code == 200, response.text
        else:
            if frozen is None:
                frozen = client.get("/api/scoreboard").json()["standings"]
                assert client.post("/api/freeze", headers=auth, json={"frozen": True}).status_code == 200
            else:
                assert client.post("/api/freeze", headers=auth, json={"frozen": False}).status_code == 200
                frozen = None

        actual = state(contest)
        assert len(actual["slips"]) == len(model), step
        for slip in actual["slips"]:
            assert {key: slip[key] for key in model[slip["id"]]} == model[slip["id"]]
        expected = []
        for team in range(1, 13):
            slips = [row for row in model.values() if row["team_id"] == team]
            latest = {}
            for row in sorted(slips, key=lambda s: s["slip_number"]):
                latest[row["question"]] = row
            penalty, good = 0, 0
            for question, row in latest.items():
                low, high = Fraction(row["low"]), Fraction(row["high"])
                if low <= question * 100 <= high:
                    good += 1
                    ratio = high / low
                    penalty += ratio.numerator // ratio.denominator if rule == "floor" else (ratio.numerator - 1) // ratio.denominator
            expected.append(((base + penalty) * multiplier ** (13-good), team, good, len(slips)))
        expected.sort()
        assert [(int(row["score"]), row["team_id"], row["good_count"], row["slips_used"]) for row in actual["standings"]] == expected, step
        public = client.get("/api/scoreboard").json()
        assert public["standings"] == (frozen if frozen is not None else actual["standings"])
    assert accepted > 400, "Rehearsal must exercise hundreds of accepted writes"
