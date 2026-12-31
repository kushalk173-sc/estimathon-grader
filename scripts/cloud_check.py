"""Real HTTPS rehearsal against an explicitly selected, fresh practice contest.

Run before, restart the Railway service separately, then run after. Private
restart proof and backups remain under ignored test-results; no secrets print.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
import json
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

import httpx


ROOT = Path(__file__).resolve().parents[1]
ANSWERS = (100, 5000, 250000, 3000000000, 42, 1800, 12000, 750000, 360, 1000000, 88, 150000000, 2400)
PRIVATE_KEYS = {"answer", "answers", "questions", "low", "high", "minimum", "maximum", "bounds",
                "interval", "grader", "admin_code", "grader_code", "token", "session_token", "sessions",
                "authorization", "events", "created_at", "updated_by", "can_edit", "is_own",
                "claim_session", "invalid_reason", "notes"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def response_json(response, status, label):
    require(response.status_code == status, f"{label}: expected HTTP {status}, received {response.status_code}.")
    return response.json()


def private_json(path, payload):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(payload, output, indent=2, ensure_ascii=True)


def timings(values):
    ordered = sorted(values)
    return {"requests": len(ordered), "median_ms": round(statistics.median(ordered) * 1000, 1),
            "p95_ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * .95))] * 1000, 1),
            "max_ms": round(ordered[-1] * 1000, 1)} if ordered else {"requests": 0}


def login(client, code, name):
    result = response_json(client.post("/api/login", json={"name": name, "code": code}), 200, "Staff login")
    return {"Authorization": "Bearer " + result["token"]}


def assert_practice(state):
    settings = state["settings"]
    require(settings["contest_name"] == "Apex Estimathon · Practice", "Refusing to write: this is not the practice contest.")
    require({team["id"] for team in state["teams"]} == set(range(1, 61)), "Practice roster must contain teams 1–60.")
    require(len(state["teams"]) == 60 and len(state["questions"]) == 13, "Unexpected practice setup size.")
    require({row["number"]: Fraction(row["answer"]) for row in state["questions"]}
            == {number: Fraction(answer) for number, answer in enumerate(ANSWERS, 1)}, "Unexpected practice answer key.")
    require(all(settings[key] == value for key, value in {
        "question_count": 13, "slip_limit": 18, "base_score": 10, "miss_multiplier": 2,
        "numbered_slips": True, "ratio_rule": "floor", "frozen": False,
    }.items()), "Unexpected practice scoring or display settings.")


def planned(team, number):
    question = (number - 1) % 13 + 1
    answer = ANSWERS[question - 1]
    low = max(1, answer // 2)
    high = answer - 1 if (team + number) % 7 == 0 else answer * 2 + number
    return {"team_id": team, "slip_number": number, "question": question, "low": str(low), "high": str(high)}


def slip_body(entry):
    return {"line": " ".join(str(entry[key]) for key in ("team_id", "slip_number", "question", "low", "high")),
            "allow_duplicate": True}


def assert_oracle(state, expected):
    """Fraction scoring and rank model independent of application imports."""
    actual = {(row["team_id"], row["slip_number"]): row for row in state["slips"]}
    require(len(actual) == len(state["slips"]) and set(actual) == set(expected), "Saved slip identities differ from the submitted plan.")
    for identity, wanted in expected.items():
        require(all(actual[identity][key] == wanted[key] for key in ("question", "low", "high")), "A saved interval differs from its submitted values.")
    answers = {row["number"]: Fraction(row["answer"]) for row in state["questions"]}
    modeled = []
    for team in state["teams"]:
        entries = [row for row in expected.values() if row["team_id"] == team["id"]]
        latest = {}
        for row in sorted(entries, key=lambda value: value["slip_number"]):
            latest[row["question"]] = row
        total, good = 10, 0
        cells = []
        for question in range(1, 14):
            row = latest.get(question)
            status, ratio = "blank", None
            if row:
                require(actual[(team["id"], row["slip_number"])]["counting"] is True, "The wrong slip counts for a question.")
                status = "miss"
                if not row.get("invalid_reason"):
                    low, high = Fraction(row["low"]), Fraction(row["high"])
                    if low <= answers[question] <= high:
                        status, ratio = "good", str(high // low)
                        good += 1
                        total += high // low
            cells.append({"question": question, "status": status, "ratio": ratio})
        modeled.append({"team_id": team["id"], "team_name": team["name"], "good_count": good,
                        "slips_used": len(entries), "score": str(total * 2 ** (13 - good)), "question_results": cells})
    modeled.sort(key=lambda row: (int(row["score"]), row["team_id"]))
    prior, rank = None, 0
    for position, row in enumerate(modeled, 1):
        if row["score"] != prior:
            rank = position
        row["rank"] = rank
        prior = row["score"]
    require(state["standings"] == modeled, "Live standings differ from the independent Fraction model.")


def assert_public(payload, secrets, question_texts, *, board=False):
    if board:
        require(set(payload) == {"frozen", "updated_at", "settings", "standings"}, "Unexpected public scoreboard fields.")
        require(set(payload["settings"]) == {"contest_name", "question_count", "slip_limit"}, "Private settings reached the public board.")
        for row in payload["standings"]:
            require(set(row) == {"rank", "team_id", "team_name", "good_count", "slips_used", "score", "question_results"},
                    "Unexpected public team fields.")
            require(all(set(cell) == {"question", "status", "ratio"} for cell in row["question_results"]), "Unexpected public question fields.")

    def inspect(value):
        if isinstance(value, dict):
            require(not (PRIVATE_KEYS & set(value)), "Private field reached a public response.")
            for child in value.values():
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)

    inspect(payload)
    serialized = json.dumps(payload, ensure_ascii=False)
    require(all(value not in serialized for value in [*secrets, *question_texts] if value), "Private value reached a public response.")


def verify_access(client, admin, grader, url):
    for path in ("/api/state", "/api/audit", "/api/backup", "/api/export", "/api/connection"):
        require(client.get(path).status_code == 401, "Anonymous access was not refused for " + path)
    for path in ("/api/backup", "/api/export", "/api/connection"):
        require(client.get(path, headers=grader).status_code == 403, "Grader access was not refused for " + path)
    for method, path, body in (("PUT", "/api/settings", {}), ("POST", "/api/freeze", {"frozen": False}),
                               ("POST", "/api/reset", {"confirm": "DO NOT RESET"})):
        require(client.request(method, path, headers=grader, json=body).status_code == 403, "Grader mutation was not refused for " + path)
    connection = response_json(client.get("/api/connection", headers=admin), 200, "Hosted connection")
    require(connection["urls"] == [url] and connection["hosted"] is True, "Invitation address is not the configured HTTPS origin.")
    qr = client.get("/api/qr", params={"url": url})
    require(qr.status_code == 200 and qr.headers.get("content-type", "").startswith("image/png")
            and qr.content.startswith(b"\x89PNG\r\n\x1a\n"), "HTTPS join code did not render as PNG.")
    require(client.get("/api/qr", params={"url": "https://example.com"}).status_code == 422, "Unconfigured join origin was not refused.")


def verify_backup(client, admin, directory, phase, expected_count):
    response = client.get("/api/backup", headers=admin)
    require(response.status_code == 200, "Private backup download failed.")
    path = directory / f"private-{phase}-backup.db"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(response.content)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        require(connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Downloaded backup failed integrity check.")
        require(not connection.execute("PRAGMA foreign_key_check").fetchall(), "Downloaded backup has invalid references.")
        require(connection.execute("SELECT COUNT(*) FROM slips WHERE deleted=0").fetchone()[0] == expected_count,
                "Downloaded backup did not retain every saved slip.")


def before(url, directory, codes):
    checkpoint = directory / "private-restart.json"
    require(not checkpoint.exists(), "Restart proof already exists here; use the after phase or a new report directory.")
    with httpx.Client(base_url=url, timeout=60, follow_redirects=False) as organizer:
        require(organizer.get("/api/health").status_code == 200, "Hosted health check failed.")
        admin = login(organizer, codes["admin_code"], "Cloud rehearsal organizer")
        initial = response_json(organizer.get("/api/state", headers=admin), 200, "Practice state")
        assert_practice(initial)
        graders = [login(organizer, codes["grader_code"], f"Cloud rehearsal grader {index + 1}") for index in range(4)]
        admin["X-Contest-ID"] = initial["contest_id"]
        for headers in graders:
            headers["X-Contest-ID"] = initial["contest_id"]
        verify_access(organizer, admin, graders[0], url)
        expected = {(row["team_id"], row["slip_number"]): row for row in initial["slips"]}
        initial_by_id = {row["id"]: row for row in initial["slips"]}
        jobs = []
        for team in range(41, 61):
            for number in range(1, 19):
                entry = planned(team, number)
                identity = (team, number)
                if identity in expected:
                    require(all(expected[identity][key] == entry[key] for key in ("question", "low", "high")),
                            "A rehearsal slot contains different existing data; refusing to alter it.")
                else:
                    jobs.append(entry)
                    expected[identity] = entry
        require(jobs, "No unused practice slots remain for the concurrent retry test.")
        duplicate_entry = jobs.pop()
        retry_headers = {**graders[0], "Idempotency-Key": uuid.uuid4().hex}
        retry_body = slip_body(duplicate_entry)
        secret_values = [*codes.values(), *(row["Authorization"][7:] for row in [admin, *graders])]
        question_texts = [row["text"] for row in initial["questions"]]
        stop = threading.Event()
        lock = threading.Lock()
        reader_errors, reader_times, save_times, saved_ids = [], [], [], []

        def observer(index):
            path = ("/api/state", "/api/scoreboard", "/api/team-results", "/api/team-results?team_id=41")[index]
            with httpx.Client(base_url=url, timeout=60, follow_redirects=False) as client:
                while not stop.is_set():
                    started = time.perf_counter()
                    try:
                        payload = response_json(client.get(path, headers=admin if index == 0 else {}), 200, "Concurrent viewer")
                        if index:
                            assert_public(payload, secret_values, question_texts, board=index == 1)
                        with lock:
                            reader_times.append(time.perf_counter() - started)
                    except Exception as exc:
                        with lock:
                            reader_errors.append(type(exc).__name__ + ": " + str(exc))
                    stop.wait(.5)

        def writer(index):
            with httpx.Client(base_url=url, timeout=60, follow_redirects=False) as client:
                for entry in jobs[index::4]:
                    headers = {**graders[index], "Idempotency-Key": uuid.uuid4().hex}
                    started = time.perf_counter()
                    result = response_json(client.post("/api/slips", headers=headers, json=slip_body(entry)), 201, "Concurrent save")
                    with lock:
                        save_times.append(time.perf_counter() - started)
                        saved_ids.append(result["slip"]["id"])

        readers = [threading.Thread(target=observer, args=(index,), daemon=True) for index in range(4)]
        for reader in readers:
            reader.start()
        started = time.perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(writer, range(4)))

            def duplicate(_):
                with httpx.Client(base_url=url, timeout=60, follow_redirects=False) as client:
                    return response_json(client.post("/api/slips", headers=retry_headers, json=retry_body), 201, "Concurrent identical retry")

            with ThreadPoolExecutor(max_workers=2) as pool:
                retry_responses = list(pool.map(duplicate, range(2)))
            require(retry_responses[0] == retry_responses[1], "Identical concurrent retries returned different outcomes.")
            saved_ids.append(retry_responses[0]["slip"]["id"])
        finally:
            stop.set()
            for reader in readers:
                reader.join(timeout=65)
        require(not reader_errors, "Concurrent viewer failed: " + (reader_errors[0] if reader_errors else ""))
        require(all(not reader.is_alive() for reader in readers), "A concurrent viewer did not finish.")
        require(len(set(saved_ids)) == len(jobs) + 1, "Acknowledged writes reused an unexpected slip identity.")
        final_state = response_json(organizer.get("/api/state", headers=admin), 200, "Final state")
        assert_oracle(final_state, expected)
        final_by_id = {row["id"]: row for row in final_state["slips"]}
        require(all({key: item for key, item in final_by_id[identity].items() if key != "counting"}
                    == {key: item for key, item in value.items() if key != "counting"}
                    for identity, value in initial_by_id.items()), "Existing practice slips were changed.")
        board = response_json(organizer.get("/api/scoreboard"), 200, "Public board")
        public_results = response_json(organizer.get("/api/team-results"), 200, "Public team results")
        assert_public(board, secret_values, question_texts, board=True)
        assert_public(public_results, secret_values, question_texts)
        require(board["standings"] == final_state["standings"], "Public board is not synchronized with staff standings.")
        verify_backup(organizer, admin, directory, "before", len(expected))
        proof = {"url": url, "admin": admin, "graders": graders, "expected_state": final_state,
                 "public_board": board, "public_results": public_results, "retry_headers": retry_headers,
                 "retry_body": retry_body, "retry_response": retry_responses[0]}
        private_json(checkpoint, proof)
        report = {"url": url, "before_restart": "passed", "after_restart": "pending",
                  "scope": "Real HTTPS requests; software throughput, not human grading speed",
                  "initial_slips": len(initial["slips"]), "new_slips": len(jobs) + 1, "total_slips": len(expected),
                  "grader_sessions": 4, "concurrent_viewers": 4, "elapsed_seconds": round(time.perf_counter() - started, 2),
                  "save_latency": timings(save_times), "viewer_latency": timings(reader_times),
                  "concurrent_duplicate": "one saved slip", "fraction_score_oracle": "passed",
                  "access_controls": "passed", "public_privacy": "passed", "https_join_code": "passed",
                  "backup_integrity_and_references": "passed", "original_practice_data": "preserved"}
        private_json(directory / "results.json", report)
        return report


def after(url, directory, codes):
    proof = json.loads((directory / "private-restart.json").read_text(encoding="utf-8"))
    require(proof["url"] == url, "Restart proof belongs to a different host.")
    with httpx.Client(base_url=url, timeout=60, follow_redirects=False) as client:
        require(client.get("/api/health").status_code == 200, "Restarted service is not healthy.")
        state = response_json(client.get("/api/state", headers=proof["admin"]), 200, "Restored organizer session")
        require(state == proof["expected_state"], "Contest state changed across the service restart.")
        for headers in proof["graders"]:
            response_json(client.get("/api/state", headers=headers), 200, "Restored grader session")
        require(response_json(client.get("/api/scoreboard"), 200, "Restored board") == proof["public_board"], "Public board changed across restart.")
        require(response_json(client.get("/api/team-results"), 200, "Restored team results") == proof["public_results"], "Public team results changed across restart.")
        replay = response_json(client.post("/api/slips", headers=proof["retry_headers"], json=proof["retry_body"]), 201, "Post-restart response-loss retry")
        require(replay == proof["retry_response"], "The persisted retry returned a different result.")
        require(response_json(client.get("/api/state", headers=proof["admin"]), 200, "State after retry") == state,
                "Replaying the acknowledged slip changed the contest or added a duplicate.")
        expected = {(row["team_id"], row["slip_number"]): row for row in state["slips"]}
        assert_oracle(state, expected)
        verify_access(client, proof["admin"], proof["graders"][0], url)
        verify_backup(client, proof["admin"], directory, "after", len(expected))
    report = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    report.update(after_restart="passed", restored_slips=len(expected), persisted_staff_sessions=5,
                  lost_response_retry="same response, no duplicate", public_results_after_restart="unchanged",
                  backup_after_restart="integrity and references passed")
    private_json(directory / "results.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Explicit HTTPS origin of the new cloud practice deployment")
    parser.add_argument("--phase", required=True, choices=("before", "after"))
    parser.add_argument("--report-dir", type=Path, default=ROOT / "test-results" / "cloud")
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    require(parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
            and parsed.path in ("", "/") and not parsed.query and not parsed.fragment,
            "Supply an HTTPS origin without credentials, a path, or query parameters.")
    url = args.url.rstrip("/")
    directory = args.report_dir.resolve()
    require(directory.is_relative_to((ROOT / "test-results").resolve()), "Private test artifacts must stay under the ignored test-results folder.")
    directory.mkdir(parents=True, exist_ok=True)
    codes = json.loads((ROOT / "data" / "railway-access.json").read_text(encoding="utf-8"))
    codes = {key: codes[key] for key in ("admin_code", "grader_code")}
    require(all(isinstance(value, str) and len(value) >= 24 for value in codes.values()), "Cloud access file is missing valid staff codes.")
    report = (before if args.phase == "before" else after)(url, directory, codes)
    print(json.dumps(report, indent=2), flush=True)
    print("Cloud rehearsal report: " + str(directory / "results.json"), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("Cloud rehearsal stopped: " + type(exc).__name__ + ": " + str(exc), file=sys.stderr)
        raise SystemExit(1) from None
