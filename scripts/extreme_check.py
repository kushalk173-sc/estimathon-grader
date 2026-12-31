"""Socket-level load and abrupt-process-death rehearsal; uses disposable data only."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from io import BytesIO
import json
import os
from pathlib import Path
import random
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def serve(db, port):
    os.environ["ESTIMATHON_DB"] = str(db)
    import uvicorn
    from app.main import create_app
    app = create_app(db)
    app.state.port = port
    db.with_suffix(".ready.json").write_text(json.dumps({
        "pid": os.getpid(), "db": str(db), "admin_code": app.state.admin_code,
        "grader_code": app.state.grader_code,
    }), encoding="utf-8")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="error", access_log=False)


class Server:
    def __init__(self, db):
        self.db = db
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.process = None

    def start(self):
        self.log = self.db.with_suffix(".log").open("a", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--child", str(self.db), str(self.port)],
            cwd=ROOT, stdout=self.log, stderr=self.log,
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                if httpx.get(self.url + "/api/health", timeout=.5).status_code == 200:
                    self.info = json.loads(self.db.with_suffix(".ready.json").read_text(encoding="utf-8"))
                    assert Path(self.info["db"]).resolve() == self.db.resolve()
                    return
            except httpx.HTTPError:
                pass
            time.sleep(.05)
        raise RuntimeError("Disposable server did not start; see " + str(self.db.with_suffix(".log")))

    def kill(self):
        if self.process is None:
            return
        # PID is written by this test's own child and verified against its DB path.
        # This is deliberately an abrupt termination, not a graceful shutdown.
        try:
            os.kill(self.info["pid"], signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.log.close()
        self.process = None


def workbook(team_count):
    from openpyxl import Workbook
    book = Workbook()
    teams = book.active
    teams.title = "Teams"
    teams.append(["Team Number", "Team Name"])
    for team in range(1, team_count + 2):
        teams.append([team, f"Synthetic team {team:03d}"])
    answers = book.create_sheet("Answers")
    answers.append(["Question", "Answer", "Text"])
    for question in range(1, 14):
        answers.append([question, question * 100, "Synthetic stress-test answer"])
    settings = book.create_sheet("Settings")
    settings.append(["Key", "Value"])
    for key, value in {"contest_name": "Disposable extreme rehearsal", "question_count": 13,
                       "slip_limit": 18, "numbered_slips": True}.items():
        settings.append([key, value])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def login(client, code, name):
    result = client.post("/api/login", json={"name": name, "code": code})
    assert result.status_code == 200, result.text
    return {"Authorization": "Bearer " + result.json()["token"]}


def assert_score_model(state):
    """Independent Fraction oracle; never imports the application's scorer."""
    expected = []
    for team in state["teams"]:
        slips = [s for s in state["slips"] if s["team_id"] == team["id"]]
        latest = {}
        for slip in sorted(slips, key=lambda s: s["slip_number"]):
            latest[slip["question"]] = slip
        penalties, good_count = 0, 0
        for question, slip in latest.items():
            low, high = Fraction(slip["low"]), Fraction(slip["high"])
            if low <= question * 100 <= high:
                good_count += 1
                penalties += high // low
        expected.append((int((10 + penalties) * 2 ** (13 - good_count)), team["id"], good_count, len(slips)))
    expected.sort()
    last_score, rank = None, 0
    assert len(expected) == len(state["standings"])
    for index, ((score, team, good, used), actual) in enumerate(zip(expected, state["standings"]), 1):
        if score != last_score:
            rank = index
        assert (int(actual["score"]), actual["team_id"], actual["good_count"], actual["slips_used"], actual["rank"]) == (score, team, good, used, rank)
        last_score = score
    counting = {(s["team_id"], s["question"]): s for s in state["slips"] if s["counting"]}
    for slip in state["slips"]:
        assert counting[(slip["team_id"], slip["question"])]["slip_number"] >= slip["slip_number"]


def run(team_count, graders, pace_ms=0):
    directory = ROOT / "test-results" / ("extreme-" + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    server = Server(directory / "contest.db")
    result = {}
    stop = threading.Event()
    read_errors, read_times, acknowledgements = [], [], []
    try:
        server.start()
        with httpx.Client(base_url=server.url, timeout=30) as organizer:
            admin = login(organizer, server.info["admin_code"], "Stress organizer")
            response = organizer.post("/api/import", headers=admin, files={"file": ("stress.xlsx", workbook(team_count))})
            assert response.status_code == 200, response.text
            initial = organizer.get("/api/state", headers=admin).json()
            contest_id = initial.get("contest_id")
            sessions = [login(organizer, server.info["grader_code"], f"Concurrent grader {i+1}") for i in range(graders)]

            def observer(index):
                with httpx.Client(base_url=server.url, timeout=30) as client:
                    while not stop.is_set():
                        path = "/api/state" if index == 0 else "/api/scoreboard"
                        started = time.perf_counter()
                        try:
                            response = client.get(path, headers=admin if index == 0 else {})
                            assert response.status_code == 200, response.text
                            data = response.json()
                            assert len(data["standings"]) == team_count + 1
                            assert all(0 <= row["slips_used"] <= 18 for row in data["standings"])
                            if index:
                                assert "questions" not in data and "slips" not in data
                            read_times.append(time.perf_counter() - started)
                        except Exception as exc:
                            read_errors.append(str(exc))
                        stop.wait(.2)

            def writer(index):
                elapsed = []
                headers = {**sessions[index], **({"X-Contest-ID": contest_id} if contest_id else {})}
                with httpx.Client(base_url=server.url, timeout=30) as client:
                    for team in range(index + 1, team_count + 1, graders):
                        numbers = list(range(1, 19))
                        random.Random(team).shuffle(numbers)
                        for number in numbers:
                            question = (number - 1) % 13 + 1
                            answer = question * 100
                            low = answer - 25
                            high = answer - 1 if (team + number) % 7 == 0 else answer + number
                            line = f"{team} {number} {question} {low} {high}"
                            key = str(uuid.uuid4())
                            started = time.perf_counter()
                            response = client.post("/api/slips", headers={**headers, "Idempotency-Key": key}, json={"line": line, "allow_duplicate": True})
                            elapsed.append(time.perf_counter() - started)
                            assert response.status_code == 201, response.text
                            acknowledgements.append(response.json()["slip"]["id"])
                            if pace_ms:
                                time.sleep(pace_ms / 1000)
                return elapsed

            readers = [threading.Thread(target=observer, args=(i,), daemon=True) for i in range(4)]
            for thread in readers:
                thread.start()
            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=graders) as pool:
                batches = list(pool.map(writer, range(graders)))
            duration = time.perf_counter() - started
            stop.set()
            for thread in readers:
                thread.join(timeout=30)
            assert not read_errors, read_errors
            timings = sorted(t for batch in batches for t in batch)
            snapshot = organizer.get("/api/state", headers=admin).json()
            assert len(snapshot["slips"]) == team_count * 18
            assert len(set(acknowledgements)) == team_count * 18
            assert_score_model(snapshot)
            result["socket_load"] = {
                "teams": team_count, "grader_sessions": graders, "simultaneous_viewers": 4,
                "pause_between_submissions_ms": pace_ms,
                "slips_saved": len(snapshot["slips"]), "seconds": round(duration, 2),
                "median_ms": round(statistics.median(timings)*1000, 1),
                "p95_ms": round(timings[int(len(timings)*.95)]*1000, 1),
                "max_ms": round(max(timings)*1000, 1), "reader_requests": len(read_times),
                "reader_p95_ms": round(sorted(read_times)[int(len(read_times)*.95)]*1000, 1),
                "independent_score_oracle": "passed",
            }
            print(json.dumps(result["socket_load"]), flush=True)

            # Freeze and terminate with a live WAL and a committed entry whose
            # response is treated as lost. The retry after restart must be safe.
            assert organizer.post("/api/freeze", headers=admin, json={"frozen": True}).status_code == 200
            frozen = organizer.get("/api/scoreboard").json()
            retry_key = str(uuid.uuid4())
            retry_body = {"line": f"{team_count+1} 1 1 100 100"}
            retry_headers = {**sessions[0], "Idempotency-Key": retry_key, **({"X-Contest-ID": contest_id} if contest_id else {})}
            lost_response = organizer.post("/api/slips", headers=retry_headers, json=retry_body)
            assert lost_response.status_code == 201, lost_response.text
            expected_id = lost_response.json()["slip"]["id"]
            server.kill()
            with sqlite3.connect(server.db) as db:
                assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert not db.execute("PRAGMA foreign_key_check").fetchall()
                existing = {row[0] for row in db.execute("SELECT id FROM slips WHERE deleted=0")}
                assert set(acknowledgements).issubset(existing)
                assert expected_id in existing
            server.start()
            # Same port and persisted staff session: reconnect without re-login.
            with httpx.Client(base_url=server.url, timeout=30) as recovered:
                restored = recovered.get("/api/state", headers=admin)
                assert restored.status_code == 200
                assert len(restored.json()["slips"]) == team_count * 18 + 1
                assert_score_model(restored.json())
                assert recovered.get("/api/scoreboard").json() == frozen
                replay = recovered.post("/api/slips", headers=retry_headers, json=retry_body)
                assert replay.status_code == 201, replay.text
                assert replay.json()["slip"]["id"] == expected_id
                assert len(recovered.get("/api/state", headers=admin).json()["slips"]) == team_count * 18 + 1
                backup = recovered.get("/api/backup", headers=admin)
                assert backup.status_code == 200, backup.text
                backup_path = directory / "downloaded-backup.db"
                backup_path.write_bytes(backup.content)
                with sqlite3.connect(backup_path) as restored_db:
                    assert restored_db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    assert restored_db.execute("SELECT COUNT(*) FROM slips WHERE deleted=0").fetchone()[0] == team_count * 18 + 1
            result["abrupt_restart"] = {"acknowledged_slips_recovered": len(acknowledgements)+1,
                                        "integrity_check": "ok", "frozen_snapshot": "preserved",
                                        "session": "preserved", "lost_response_retry": "exactly one entry",
                                        "downloaded_backup": "verified"}
            print(json.dumps(result["abrupt_restart"]), flush=True)
        (directory / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print("Extreme rehearsal passed. Report: " + str(directory / "results.json"), flush=True)
    finally:
        stop.set()
        server.kill()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        serve(Path(sys.argv[2]).resolve(), int(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--teams", type=int, default=240)
        parser.add_argument("--graders", type=int, default=8)
        parser.add_argument("--pace-ms", type=int, default=0, help="Optional pause per grader between saves")
        args = parser.parse_args()
        if not 1 <= args.teams <= 1000 or not 1 <= args.graders <= 16:
            parser.error("Use 1–1000 teams and 1–16 graders.")
        if not 0 <= args.pace_ms <= 10000:
            parser.error("Use a pace from 0 to 10000 milliseconds.")
        run(args.teams, args.graders, args.pace_ms)
