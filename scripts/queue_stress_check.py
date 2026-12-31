"""Real-HTTP manual paper queue, crash recovery and privacy rehearsal.

Uses a newly created disposable database. No scanner or real contest is used.
Measurements describe software requests, not human paper handling throughput.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
import json
from pathlib import Path
import random
import sqlite3
import statistics
import sys
import threading
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from extreme_check import Server, login, workbook


def timing_summary(values):
    ordered = sorted(values)
    return {"requests": len(values), "median_ms": round(statistics.median(ordered) * 1000, 1),
            "p95_ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * .95))] * 1000, 1),
            "max_ms": round(ordered[-1] * 1000, 1)} if ordered else {"requests": 0}


def planned_grade(team, number):
    question = (number - 1) % 13 + 1
    answer = question * 100
    review = (team * 19 + number) % 41 == 0
    invalid = review and number % 2 == 0
    return {"question": question, "low": "" if invalid else str(answer - 25),
            "high": "" if invalid else str(answer - 1 if (team + number) % 7 == 0 else answer + number),
            "review": review, "invalid": invalid}


def independent_oracle(snapshot, expected):
    """Check submitted identities and scores against a separate Fraction model."""
    actual_slips = {(slip["team_id"], slip["slip_number"]): slip for slip in snapshot["slips"]}
    assert set(actual_slips) == set(expected)
    for identity, planned in expected.items():
        actual = actual_slips[identity]
        assert (actual["question"], actual["low"], actual["high"], bool(actual.get("invalid_reason"))) == (
            planned["question"], planned["low"], planned["high"], planned["invalid"])
    oracle = []
    for team in snapshot["teams"]:
        entries = [(number, value) for (team_id, number), value in expected.items() if team_id == team["id"]]
        latest = {}
        for number, value in sorted(entries):
            latest[value["question"]] = (number, value)
        good_count, total = 0, 10
        for question, (number, value) in latest.items():
            actual = actual_slips[(team["id"], number)]
            assert actual["counting"] is True
            if not value["invalid"]:
                low, high = Fraction(value["low"]), Fraction(value["high"])
                if low <= question * 100 <= high:
                    good_count += 1
                    total += high // low
        oracle.append((total * 2 ** (13 - good_count), team["id"], good_count, len(entries)))
    oracle.sort()
    previous, rank = None, 0
    for index, (expected_row, actual) in enumerate(zip(oracle, snapshot["standings"]), 1):
        score, team_id, good_count, used = expected_row
        if score != previous:
            rank = index
        assert (actual["score"], actual["team_id"], actual["good_count"], actual["slips_used"], actual["rank"]) == (
            str(score), team_id, good_count, used, rank)
        previous = score
    assert len(oracle) == len(snapshot["standings"])


def run(team_count=60, grader_count=4):
    directory = ROOT / "test-results" / ("queue-stress-" + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    server = Server(directory / "contest.db")
    report = {"passed": False, "scope": "Disposable software stress and crash test; no physical scanner, printer, or human throughput claim"}
    stop = threading.Event()
    guard = threading.Lock()
    errors, read_times, intake_times, claim_times, grade_times = [], [], [], [], []
    reviewed, receipt_ids = set(), set()
    counters = {"received": 0, "graded": 0, "reviewed": 0, "adjudicated": 0}
    readers = []
    try:
        server.start()
        print(f"Disposable queue server ready: {team_count} teams, {grader_count} grading desks.", flush=True)
        with httpx.Client(base_url=server.url, timeout=30) as organizer:
            admin = login(organizer, server.info["admin_code"], "Queue rehearsal organizer")
            imported = organizer.post("/api/import", headers=admin, files={"file": ("queue-stress.xlsx", workbook(team_count))})
            assert imported.status_code == 200, imported.text
            contest_id = organizer.get("/api/state", headers=admin).json()["contest_id"]
            admin = {**admin, "X-Contest-ID": contest_id}
            graders = [{**login(organizer, server.info["grader_code"], f"Queue grader {number + 1}"), "X-Contest-ID": contest_id} for number in range(grader_count)]

            def post(client, path, body, headers, key=None):
                response = client.post(path, headers={**headers, "Idempotency-Key": key or uuid.uuid4().hex}, json=body)
                assert response.status_code in (200, 201), f"{path}: {response.status_code} {response.text}"
                return response.json()

            def observer(index):
                paths = ("/api/queue", "/api/team-results", "/api/scoreboard", "/api/team-results?team_id=1")
                with httpx.Client(base_url=server.url, timeout=30) as client:
                    while not stop.is_set():
                        started = time.perf_counter()
                        try:
                            response = client.get(paths[index], headers=admin if index == 0 else {})
                            assert response.status_code == 200, response.text
                            payload = response.json()
                            if index == 0:
                                assert "claim_session" not in response.text and "session_token" not in response.text
                                assert len({item["id"] for item in payload["items"]}) == len(payload["items"])
                            else:
                                for secret in (server.info["admin_code"], server.info["grader_code"], "PRIVATE", "Queue grader", "claim_session", "invalid_reason"):
                                    assert secret not in response.text
                                collection = payload["standings"] if index == 2 else payload["teams"]
                                assert all(0 <= row["slips_used"] <= 18 for row in collection)
                            read_times.append(time.perf_counter() - started)
                        except Exception as exc:
                            errors.append(str(exc))
                        stop.wait(.3)

            readers = [threading.Thread(target=observer, args=(index,), daemon=True) for index in range(4)]
            for reader in readers:
                reader.start()

            def receiver(index):
                with httpx.Client(base_url=server.url, timeout=30) as client:
                    for team in range(index + 1, team_count + 1, grader_count):
                        serials = list(range(1, 19))
                        random.Random(team).shuffle(serials)
                        for serial in serials:
                            started = time.perf_counter()
                            result = post(client, "/api/intake", {"team_id": team, "slip_number": serial}, graders[index])
                            intake_times.append(time.perf_counter() - started)
                            assert result["item"]["status"] == "waiting"
                            with guard:
                                receipt_ids.add(result["item"]["id"])
                                counters["received"] += 1
                                if counters["received"] % 180 == 0:
                                    print(f"Manual receipts saved: {counters['received']}/{team_count * 18}", flush=True)

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=grader_count) as workers:
                list(workers.map(receiver, range(grader_count)))
            intake_seconds = time.perf_counter() - started
            assert len(receipt_ids) == team_count * 18
            assert organizer.get("/api/state", headers=admin).json()["slips"] == []
            print("All paper identities received. Starting concurrent claim-and-type grading.", flush=True)

            def grader(index):
                with httpx.Client(base_url=server.url, timeout=30) as client:
                    while True:
                        started = time.perf_counter()
                        item = post(client, "/api/queue/claim-next", {}, graders[index])["item"]
                        claim_times.append(time.perf_counter() - started)
                        if item is None:
                            return
                        plan = planned_grade(item["team_id"], item["slip_number"])
                        with guard:
                            send_to_review = plan["review"] and item["id"] not in reviewed
                            if send_to_review:
                                reviewed.add(item["id"])
                        if send_to_review:
                            item = post(client, f"/api/queue/{item['id']}/review", {"version": item["version"], "reason": "PRIVATE handwriting clarification"}, graders[index])["item"]
                            counters["reviewed"] += 1
                            if plan["invalid"]:
                                started = time.perf_counter()
                                result = post(client, f"/api/queue/{item['id']}/adjudicate", {"version": item["version"], "question": plan["question"], "reason": "PRIVATE organizer confirms invalid written interval"}, admin)
                                grade_times.append(time.perf_counter() - started)
                                assert result["slip"]["invalid_reason"]
                                counters["adjudicated"] += 1
                            else:
                                post(client, f"/api/queue/{item['id']}/resolve", {"version": item["version"], "reason": "PRIVATE interval confirmed with team"}, admin)
                                continue
                        else:
                            line = f"{item['team_id']} {item['slip_number']} {plan['question']} {plan['low']} {plan['high']}"
                            started = time.perf_counter()
                            result = post(client, "/api/slips", {"line": line, "queue_id": item["id"], "queue_version": item["version"], "allow_duplicate": True}, graders[index])
                            grade_times.append(time.perf_counter() - started)
                            assert result["slip"]["team_id"] == item["team_id"]
                        with guard:
                            counters["graded"] += 1
                            if counters["graded"] % 180 == 0:
                                print(f"Paper grades saved: {counters['graded']}/{team_count * 18}", flush=True)

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=grader_count) as workers:
                list(workers.map(grader, range(grader_count)))
            grading_seconds = time.perf_counter() - started
            stop.set()
            for reader in readers:
                reader.join(timeout=30)
            assert not errors, errors
            assert counters["graded"] == team_count * 18
            expected = {(team, serial): planned_grade(team, serial) for team in range(1, team_count + 1) for serial in range(1, 19)}
            snapshot = organizer.get("/api/state", headers=admin).json()
            independent_oracle(snapshot, expected)
            queue = organizer.get("/api/queue", headers=admin).json()
            assert len(queue["items"]) == team_count * 18 and queue["counts"]["graded"] == team_count * 18
            assert all(item["status"] == "graded" and item["source"] == "intake" and item["received_at"] is not None for item in queue["items"])
            assert {item["graded_slip_id"] for item in queue["items"]} == {slip["id"] for slip in snapshot["slips"]}
            report["event_volume"] = {"teams": team_count, "receipts": counters["received"], "grades": counters["graded"],
                                      "grader_sessions": grader_count, "concurrent_readers": 4,
                                      "reviewed": counters["reviewed"], "invalid_adjudications": counters["adjudicated"],
                                      "intake_seconds": round(intake_seconds, 2), "grading_seconds": round(grading_seconds, 2),
                                      "manual_receipt_requests": timing_summary(intake_times), "claim_requests": timing_summary(claim_times),
                                      "grade_requests": timing_summary(grade_times), "reader_requests": timing_summary(read_times),
                                      "independent_scores_latest_identity_and_all_queue_links": "passed"}
            print(json.dumps(report["event_volume"]), flush=True)

            post(organizer, "/api/freeze", {"frozen": True}, admin)
            frozen_results = organizer.get("/api/team-results").json()
            frozen_board = organizer.get("/api/scoreboard").json()
            extra_team = team_count + 1
            waiting = post(organizer, "/api/intake", {"team_id": extra_team, "slip_number": 1}, admin)["item"]
            review = post(organizer, "/api/intake", {"team_id": extra_team, "slip_number": 2, "reason": "PRIVATE unrecognized handwriting held across restart"}, admin)["item"]
            pending = post(organizer, "/api/intake", {"team_id": extra_team, "slip_number": 3}, admin)["item"]
            standby = {**login(organizer, server.info["grader_code"], "Restart claim owner"), "X-Contest-ID": contest_id}
            claim_key = uuid.uuid4().hex
            claim_body = {"version": pending["version"]}
            claim_path = f"/api/queue/{pending['id']}/claim"
            claim_response = post(organizer, claim_path, claim_body, standby, claim_key)
            saved = post(organizer, "/api/intake", {"team_id": extra_team, "slip_number": 4}, admin)["item"]
            saved = post(organizer, f"/api/queue/{saved['id']}/claim", {"version": saved["version"]}, graders[0])["item"]
            grade_key = uuid.uuid4().hex
            grade_body = {"line": f"{extra_team} 4 1 100 100", "queue_id": saved["id"], "queue_version": saved["version"]}
            grade_response = post(organizer, "/api/slips", grade_body, graders[0], grade_key)
            expected[(extra_team, 4)] = {"question": 1, "low": "100", "high": "100", "invalid": False}
            before_restart = organizer.get("/api/queue", headers=admin).json()
            assert organizer.get("/api/team-results").json() == frozen_results
            print("Forcing disposable server termination with waiting, claimed, review and graded paper records.", flush=True)
            server.kill()
            with closing(sqlite3.connect(server.db)) as connection:
                assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            server.start()
            with httpx.Client(base_url=server.url, timeout=30) as recovered:
                after_restart = recovered.get("/api/queue", headers=admin).json()
                assert after_restart == before_restart
                assert post(recovered, claim_path, claim_body, standby, claim_key) == claim_response
                assert post(recovered, "/api/slips", grade_body, graders[0], grade_key) == grade_response
                assert recovered.get("/api/queue", headers=admin).json() == after_restart
                assert recovered.get("/api/team-results").json() == frozen_results
                assert recovered.get("/api/scoreboard").json() == frozen_board
                independent_oracle(recovered.get("/api/state", headers=admin).json(), expected)
                own_claim = recovered.get("/api/queue", headers=standby).json()["own_claim"]
                assert own_claim["id"] == pending["id"] and own_claim["can_grade"] is True
                backup = recovered.get("/api/backup", headers=admin)
                assert backup.status_code == 200
                backup_path = directory / "downloaded-backup.db"
                backup_path.write_bytes(backup.content)
                with closing(sqlite3.connect(backup_path)) as connection:
                    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
                    assert connection.execute("SELECT COUNT(*) FROM slips WHERE deleted=0").fetchone()[0] == team_count * 18 + 1
                    counts = dict(connection.execute("SELECT status,COUNT(*) FROM paper_queue GROUP BY status"))
                    assert counts == {"waiting": 1, "claimed": 1, "review": 1, "graded": team_count * 18 + 1}
                    owner = connection.execute("SELECT claim_session FROM paper_queue WHERE id=?", (pending["id"],)).fetchone()[0]
                    assert owner == standby["Authorization"].removeprefix("Bearer ")
            report["abrupt_restart"] = {"waiting_receipt": waiting["id"], "review_receipt": review["id"],
                                         "claimed_receipt": pending["id"], "graded_count": team_count * 18 + 1,
                                         "queue_versions_claim_owner_and_full_history": "preserved",
                                         "claim_and_grade_lost_response_replays": "identical response, no additional writes",
                                         "entire_frozen_team_results_and_scoreboard": "preserved",
                                         "downloaded_backup_foreign_keys_claims_and_counts": "verified"}
            report["passed"] = True
            print(json.dumps(report["abrupt_restart"]), flush=True)
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        stop.set()
        for reader in readers:
            reader.join(timeout=5)
        server.kill()
        destination = directory / "results.json"
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Queue stress report: {destination}", flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--teams", type=int, default=60)
    parser.add_argument("--graders", type=int, default=4)
    arguments = parser.parse_args()
    if not 1 <= arguments.teams <= 500 or not 1 <= arguments.graders <= 16:
        parser.error("Use 1–500 teams and 1–16 graders.")
    run(arguments.teams, arguments.graders)
