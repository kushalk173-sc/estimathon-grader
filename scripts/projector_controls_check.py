"""Organizer and grader browser rehearsal against a disposable local contest."""
from __future__ import annotations

from pathlib import Path
import json
import re
import socket
import sys
import tempfile
import threading
import time
import traceback

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.main import create_app
from projector_check import launch_browser


OUT = ROOT / "test-results"


def sign_in(page, url, name, code):
    page.goto(url)
    page.locator("#grader-name").fill(name)
    page.locator("#access-code").fill(code)
    page.get_by_role("button", name="Open grading desk").click()
    expect(page.locator("#slip-line")).to_be_visible()
    if page.locator(".shell.entry-only").count():
        page.locator('[data-action="entry-focus"]').click()
    page.locator('.nav [data-view="board"]').click()


def button(page, action):
    return page.locator(f'[data-action="presentation"][data-presentation="{action}"]')


def wait_phase(client, expected):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        display = client.get("/api/projector").json()["display"]
        if display["phase"] == expected:
            return display
        time.sleep(.05)
    raise AssertionError(f"Expected server phase {expected}; received {display['phase']}.")


def run(url, application, report):
    with sync_playwright() as playwright, httpx.Client(base_url=url, timeout=10) as client:
        browser = launch_browser(playwright)
        organizer_context = browser.new_context(viewport={"width": 1440, "height": 1000})
        grader_context = browser.new_context(viewport={"width": 1440, "height": 1000})
        public_context = browser.new_context(viewport={"width": 1920, "height": 1080})
        organizer, grader, projector = organizer_context.new_page(), grader_context.new_page(), public_context.new_page()
        organizer.on("dialog", lambda dialog: dialog.accept())
        errors = []
        for page in (organizer, grader, projector):
            page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            organizer.route("**/api/projector", lambda route: route.abort())
            sign_in(organizer, url, "Projector rehearsal organizer", application.state.admin_code)
            expect(organizer.locator("#presentation-controls")).to_be_visible()
            expect(organizer.locator("#presentation-connection")).to_contain_text("Retrying")
            expect(organizer.locator("#round-duration")).to_be_disabled()
            organizer.unroute("**/api/projector")
            expect(organizer.locator("#round-duration")).to_be_enabled(timeout=10000)
            expect(organizer.locator("#presentation-connection")).to_have_text("Clock synced")
            report["first_clock_request_recovered"] = True
            with organizer.expect_popup() as popup:
                organizer.locator('tr[data-team-id="1"] .board-team-link').click()
            exact = popup.value
            expect(exact.locator("#team-results-number")).to_have_value("1")
            expect(exact.get_by_role("heading", name=re.compile(r"Team 1\b"))).to_be_visible()
            expect(exact.get_by_role("heading", name="Question results")).to_be_visible()
            exact.close()
            report["team_link_opens_exact_results"] = True
            sign_in(grader, url, "Projector rehearsal grader", application.state.grader_code)
            assert grader.locator("#presentation-controls").count() == 0
            assert grader.locator('[data-action="presentation"]').count() == 0
            projector.goto(url + "/scoreboard")
            expect(projector.locator(".round-table tbody tr")).to_have_count(60)
            expect(projector.locator("#projector-clock")).to_have_text("30:00")
            organizer.locator("#round-duration").fill("2")
            organizer.wait_for_timeout(2600)
            expect(organizer.locator("#round-duration")).to_have_value("2")
            assert organizer.evaluate("document.activeElement.id") == "round-duration"
            organizer.locator("#presentation-duration-form").get_by_role("button").click()
            expect(projector.locator("#projector-clock")).to_have_text(re.compile(r"0?2:00"), timeout=10000)
            button(organizer, "start").click()
            running = wait_phase(client, "running")
            assert 116 <= running["remaining_seconds"] <= 120
            expect(projector.locator("#projector-phase")).to_contain_text(re.compile("running|round|time remaining", re.I), timeout=10000)
            button(organizer, "pause").click()
            paused = wait_phase(client, "paused")
            expect(projector.locator("#projector-phase")).to_contain_text(re.compile("paused", re.I), timeout=10000)
            paused_text = projector.locator("#projector-clock").inner_text()
            projector.reload()
            expect(projector.locator("#projector-clock")).to_have_text(paused_text)
            assert client.get("/api/projector").json()["display"]["remaining_seconds"] == paused["remaining_seconds"]
            button(organizer, "resume").click()
            resumed = wait_phase(client, "running")
            assert resumed["remaining_seconds"] <= paused["remaining_seconds"]
            button(organizer, "end").click()
            wait_phase(client, "finalising")
            expect(projector.locator("#projector-clock")).to_have_text(re.compile(r"0?0:00"), timeout=10000)
            expect(projector.locator(".round-table tbody tr")).to_have_count(60)
            organizer.locator('[data-action="freeze"]').click()
            expect(projector.locator("#projector-status")).to_contain_text(re.compile("frozen", re.I), timeout=10000)
            assert client.get("/api/scoreboard").json()["frozen"] is True
            button(organizer, "reveal").click()
            final = wait_phase(client, "final")
            assert final["mode"] == "final"
            assert client.get("/api/scoreboard").json()["frozen"] is False
            expect(organizer.locator('[data-action="freeze"]')).not_to_contain_text(re.compile("unfreeze", re.I))
            expect(projector.locator(".rank-table tbody tr")).to_have_count(60, timeout=10000)
            assert projector.locator(".round-table").count() == 0
            button(organizer, "round").click()
            expect(projector.locator(".round-table tbody tr")).to_have_count(60, timeout=10000)
            assert client.get("/api/projector").json()["display"]["mode"] == "round"
            assert projector.locator('[data-action="presentation"],#presentation-controls').count() == 0
            assert not errors, errors
            report.update(status="passed", shared_duration=True, start_pause_resume_end=True,
                          paused_reload_preserved=True, final_reveal_and_return=True,
                          duration_draft_survives_poll=True, final_reveal_unfreezes_scores=True,
                          grader_cannot_control=True, public_has_no_staff_controls=True, page_errors=errors)
        except Exception as exc:
            report.update(status="failed", error=str(exc), traceback=traceback.format_exc())
            # Only the public screen is safe to capture; staff setup may show codes.
            projector.screenshot(path=str(OUT / "projector-controls-public-failure.png"), full_page=True)
            raise
        finally:
            organizer_context.close()
            grader_context.close()
            public_context.close()
            browser.close()


def main():
    OUT.mkdir(exist_ok=True)
    artifacts = ROOT / ".test-artifacts"
    artifacts.mkdir(exist_ok=True)
    report = {"scope": "Disposable local contest and separate organizer, grader, and public browser contexts"}
    try:
        with tempfile.TemporaryDirectory(prefix="projector-controls-", dir=artifacts) as directory:
            assert Path(directory).resolve().is_relative_to(artifacts.resolve())
            application = create_app(Path(directory) / "contest.db")
            application.state.seed_demo()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port,
                                                 log_level="critical", access_log=False))
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started and time.monotonic() < deadline:
                    time.sleep(.05)
                assert server.started, "Disposable server did not start."
                run(f"http://127.0.0.1:{port}", application, report)
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                assert not thread.is_alive(), "Disposable server did not stop."
    finally:
        (OUT / "projector-controls-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
