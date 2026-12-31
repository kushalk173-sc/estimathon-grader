"""Focused grading and draft-safety checks using disposable local contests."""
from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time
import traceback

import httpx
from openpyxl import Workbook
from playwright.sync_api import expect, sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.main import create_app
from projector_check import launch_browser

OUT = ROOT / "test-results"
FIELDS = ("team", "slip", "question", "low", "high")


def workbook(numbered=True):
    book = Workbook()
    teams = book.active
    teams.title = "Teams"
    teams.append(["Team Number", "Team Name"])
    for number in range(51, 61):
        teams.append([number, f"Entry Team {number}"])
    answers = book.create_sheet("Answers")
    answers.append(["Question", "Answer", "Text"])
    for row in ((1, 100, "First estimate"), (2, 4000, "Second estimate"), (3, 200000, "Third estimate")):
        answers.append(row)
    settings = book.create_sheet("Settings")
    settings.append(["Key", "Value"])
    for key, value in {"contest_name": "Grader entry rehearsal", "question_count": 3,
                       "slip_limit": 18, "base_score": 10, "miss_multiplier": 2,
                       "numbered_slips": numbered}.items():
        settings.append([key, value])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def import_setup(api, numbered=True):
    response = api.post("/api/import", files={"file": ("entry.xlsx", workbook(numbered),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert response.status_code == 200, response.text
    api.headers["X-Contest-ID"] = response.json()["contest_id"]


@contextmanager
def server(numbered=True):
    artifacts = ROOT / ".test-artifacts"
    artifacts.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="grader-entry-", dir=artifacts) as directory:
        application = create_app(Path(directory) / "contest.db")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        instance = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port,
                                                 log_level="critical", access_log=False))
        thread = threading.Thread(target=instance.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not instance.started and time.monotonic() < deadline:
                time.sleep(.05)
            assert instance.started
            url = f"http://127.0.0.1:{port}"
            with httpx.Client(base_url=url, timeout=20) as api:
                response = api.post("/api/login", json={"name": "Entry verification organizer", "code": application.state.admin_code})
                assert response.status_code == 200
                api.headers["Authorization"] = "Bearer " + response.json()["token"]
                api.headers["X-Contest-ID"] = api.get("/api/state").json()["contest_id"]
                import_setup(api, numbered)
                yield application, url, api
        finally:
            instance.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()


def sign_in(page, url, code, name="Entry grader"):
    page.goto(url)
    page.locator("#grader-name").fill(name)
    page.locator("#access-code").fill(code)
    page.get_by_role("button", name="Open grading desk").click()
    expect(page.locator("#entry-form")).to_be_visible()


def mode(page, value):
    page.locator(f'[data-action="entry-mode"][data-mode="{value}"]').click()
    expect(page.locator("#field-team" if value == "fields" else "#slip-line")).to_be_visible()


def fields(page, values):
    for key, value in zip(FIELDS, values):
        page.locator(f"#field-{key}").fill(str(value))


def expect_fields(page, values):
    for key, value in zip(FIELDS, values):
        expect(page.locator(f"#field-{key}")).to_have_value(str(value))


def submit_fields(page):
    page.locator("#field-high").press("Enter")


def saved(page, team, slip):
    expect(page.locator("#readback")).to_contain_text(f"Team {team}")
    expect(page.locator("#readback")).to_contain_text(f"Slip {slip}")
    expect(page.locator("#pending-notice")).to_be_hidden()


def slips(api, team=None):
    rows = api.get("/api/state").json()["slips"]
    return rows if team is None else [row for row in rows if row["team_id"] == team]


def await_held(page, held):
    for _ in range(100):
        if held:
            return
        page.wait_for_timeout(25)
    raise AssertionError("The expected grade request was not intercepted")


def workspace(page):
    if page.locator(".shell.entry-only").count():
        page.locator('[data-action="entry-focus"]').click()
    expect(page.locator(".sidebar")).to_be_visible()


def focus(page):
    if not page.locator(".shell.entry-only").count():
        page.locator('[data-action="entry-focus"]').click()
    expect(page.locator(".sidebar")).not_to_be_visible()


def fit(page, label):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
    for key in FIELDS:
        if page.locator(f"#field-{key}").is_visible():
            box = page.locator(f"#field-{key}").bounding_box()
            assert box and box["width"] >= 60, (label, key, box)


def numbered_case(browser, application, url, api, report):
    contexts = [browser.new_context(viewport={"width": 1440, "height": 1040}) for _ in range(2)]
    admin, grader = [context.new_page() for context in contexts]
    errors = []
    for page in (admin, grader):
        page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        sign_in(admin, url, application.state.admin_code, "Entry organizer")
        expect(admin.locator(".sidebar")).to_be_visible()
        sign_in(grader, url, application.state.grader_code)
        expect(grader.locator(".shell")).to_have_class(re.compile("entry-only"))
        for selector in (".sidebar", "#desk-stats", "#recent-slips", ".desk-side"):
            expect(grader.locator(selector)).not_to_be_visible()
        expect(grader.locator('[data-action="entry-focus"]')).to_contain_text("Workspace")
        expect(grader.locator("#readback")).to_have_attribute("role", "status")
        expect(grader.locator("#readback")).to_have_attribute("aria-live", "polite")
        expect(grader.locator("#entry-error")).to_have_attribute("role", "alert")
        grader.screenshot(path=str(OUT / "grader-entry-line-1440.png"), full_page=True)
        report["role_defaults_and_entry_only"] = True

        mode(grader, "fields")
        # Tab order follows the physical paper; Enter saves the five named fields.
        grader.locator("#field-team").fill("51")
        for key, value in (("slip", "1"), ("question", "1"), ("low", "50"), ("high", "150")):
            grader.keyboard.press("Tab")
            expect(grader.locator(f"#field-{key}")).to_be_focused()
            grader.keyboard.type(value)
        submit_fields(grader)
        saved(grader, 51, 1)
        expect(grader.locator("#readback")).to_contain_text("Good interval")
        expect_fields(grader, ("", "", "", "", ""))
        expect(grader.locator("#field-team")).to_be_focused()
        assert slips(api, 51)[0]["low"] == "50" and slips(api, 51)[0]["high"] == "150"
        fields(grader, (52, 1, 1, "500", "1k"))
        submit_fields(grader)
        saved(grader, 52, 1)
        expect(grader.locator("#readback")).to_contain_text("Missed answer")
        assert slips(api, 52)[0]["high"] == "1000"
        report["keyboard_save_readback_and_shorthand"] = True

        mode(grader, "line")
        grader.locator("#slip-line").fill("52 2 2 1k 5k")
        mode(grader, "fields")
        expect_fields(grader, (52, 2, 2, "1k", "5k"))
        mode(grader, "line")
        expect(grader.locator("#slip-line")).to_have_value("52 2 2 1k 5k")
        mode(grader, "fields")
        fields(grader, (53, "", 2, "1k", "5k"))
        grader.locator("#field-low").focus()
        grader.locator("#field-low").evaluate("input=>input.setSelectionRange(1,1)")
        grader.wait_for_timeout(2500)
        expect_fields(grader, (53, "", 2, "1k", "5k"))
        expect(grader.locator("#field-low")).to_be_focused()
        assert grader.locator("#field-low").evaluate("input=>input.selectionStart") == 1
        grader.reload()
        expect(grader.locator("#field-team")).to_be_visible()
        expect_fields(grader, (53, "", 2, "1k", "5k"))
        mode(grader, "line")
        expect(grader.locator("#slip-line")).to_have_value("53 ? 2 1k 5k")
        mode(grader, "fields")
        expect_fields(grader, (53, "", 2, "1k", "5k"))
        before = slips(api)
        submit_fields(grader)
        expect(grader.locator("#entry-error")).not_to_be_empty()
        assert slips(api) == before
        fields(grader, (53, 1, 2, "1 2", "5k"))
        submit_fields(grader)
        expect(grader.locator("#entry-error")).not_to_be_empty()
        assert slips(api) == before
        fields(grader, ("", "", "", "", ""))
        mode(grader, "line")
        malformed = "53 1 2 1k 5k extra"
        grader.locator("#slip-line").fill(malformed)
        grader.locator('[data-action="entry-mode"][data-mode="fields"]').click()
        expect(grader.locator("#slip-line")).to_be_visible()
        expect(grader.locator("#slip-line")).to_have_value(malformed)
        expect(grader.locator("#entry-error")).not_to_be_empty()
        grader.locator("#slip-line").fill("")
        mode(grader, "fields")
        report["partial_drafts_and_conversion_are_lossless"] = True

        same_draft = []
        grader.route("**/api/slips", lambda route: same_draft.append((route, route.fetch())))
        fields(grader, (53, 1, 1, 50, 150))
        submit_fields(grader)
        await_held(grader, same_draft)
        mode(grader, "line")
        mode(grader, "fields")
        same_draft[0][0].fulfill(response=same_draft[0][1])
        grader.unroute("**/api/slips")
        saved(grader, 53, 1)
        expect_fields(grader, ("", "", "", "", ""))
        report["mode_switch_during_save_keeps_acknowledged_identity"] = True

        held = []
        grader.route("**/api/slips", lambda route: held.append((route, route.fetch())))
        fields(grader, (54, 1, 1, 50, 150))
        submit_fields(grader)
        await_held(grader, held)
        fields(grader, (54, 2, 2, "1k", "5k"))
        submit_fields(grader)
        assert len(held) == 1
        grader.locator("#field-high").evaluate("input=>input.setSelectionRange(1,1)")
        held[0][0].fulfill(response=held[0][1])
        grader.unroute("**/api/slips")
        saved(grader, 54, 1)
        expect_fields(grader, (54, 2, 2, "1k", "5k"))
        expect(grader.locator("#field-high")).to_be_focused()
        assert grader.locator("#field-high").evaluate("input=>input.selectionStart") == 1
        assert len(slips(api, 54)) == 1
        submit_fields(grader)
        saved(grader, 54, 2)
        assert len(slips(api, 54)) == 2
        report["next_draft_survives_inflight_save"] = True

        lost = []
        def lose_response(route):
            response = route.fetch()
            assert response.status == 201
            lost.append(route.request.headers)
            route.abort("failed")
        grader.route("**/api/slips", lose_response)
        fields(grader, (55, 1, 1, 50, 150))
        submit_fields(grader)
        expect(grader.locator("#entry-error")).to_contain_text("unconfirmed")
        assert len(slips(api, 55)) == 1
        grader.unroute("**/api/slips")
        grader.reload()
        expect(grader.locator("#pending-notice")).to_contain_text("confirmation")
        expect_fields(grader, (55, 1, 1, 50, 150))
        replayed = []
        grader.on("request", lambda request: replayed.append(request.headers) if request.url.endswith("/api/slips") and request.method == "POST" else None)
        grader.get_by_role("button", name="Retry safely").click()
        saved(grader, 55, 1)
        expect_fields(grader, ("", "", "", "", ""))
        assert len(slips(api, 55)) == 1
        assert replayed[-1]["idempotency-key"] == lost[0]["idempotency-key"]
        report["lost_response_reload_safe_retry_once"] = True

        workspace(grader)
        receipt = api.post("/api/intake", json={"team_id": 56, "slip_number": 1})
        assert receipt.status_code in (200, 201), receipt.text
        grader.locator('.nav [data-view="queue"]').click()
        grader.locator('[data-action="claim-next"]').click()
        expect(grader.locator("#grade-selection")).to_contain_text("Team 56 · Slip 1")
        expect_fields(grader, (56, 1, "", "", ""))
        fields(grader, (56, 1, "", 50, ""))
        grader.locator('[data-action="set-aside"]').click()
        expect(grader.locator("#queue-action-form")).to_be_visible()
        expect(grader.locator("#edit-dialog")).to_contain_text("Team 56 · Slip 1")
        grader.get_by_role("button", name="Close clarification dialog", exact=True).click()
        expect_fields(grader, (56, 1, "", 50, ""))
        fields(grader, (57, 1, 1, 50, 150))
        submit_fields(grader)
        expect(grader.locator("#entry-error")).to_contain_text(re.compile("match|selected|paper", re.I))
        assert not slips(api, 56) and not slips(api, 57)
        fields(grader, (56, 1, 1, 50, 150))
        submit_fields(grader)
        saved(grader, 56, 1)
        assert next(item for item in api.get("/api/queue").json()["items"] if item["team_id"] == 56)["status"] == "graded"
        report["claimed_paper_prefill_and_identity_guard"] = True

        # An old release acknowledgment must not erase a newer transcription,
        # even if an edit and correction leave the same visible values.
        receipt = api.post("/api/intake", json={"team_id": 58, "slip_number": 1})
        assert receipt.status_code in (200, 201), receipt.text
        grader.locator('[data-action="claim-next"]').click()
        expect(grader.locator("#grade-selection")).to_contain_text("Team 58 · Slip 1")
        fields(grader, (58, 1, "", 50, ""))
        release = []
        grader.route("**/api/queue/*/release", lambda route: release.append((route, route.fetch())))
        grader.locator('[data-action="queue-release"]').click()
        await_held(grader, release)
        grader.locator("#field-low").fill("500")
        grader.locator("#field-low").fill("50")
        release[0][0].fulfill(response=release[0][1])
        grader.unroute("**/api/queue/*/release")
        expect(grader.locator("#pending-notice")).to_be_hidden()
        expect_fields(grader, (58, 1, "", 50, ""))
        assert next(item for item in api.get("/api/queue").json()["items"] if item["team_id"] == 58)["status"] == "waiting"
        fields(grader, ("", "", "", "", ""))
        report["queue_release_keeps_newer_matching_draft"] = True

        # Malformed next-slip typing cannot interrupt cleanup for a confirmed
        # paper release or clarification. Neither action is a grade submission.
        mode(grader, "line")
        malformed_next = "59 2 1 50 150 accidental extra"
        for action, status in (("release", "waiting"), ("review", "review")):
            grader.locator('[data-action="claim-next"]').click()
            expect(grader.locator("#grade-selection")).to_contain_text("Team 58 · Slip 1")
            grader.locator("#slip-line").fill("58 1 1 50 150")
            acknowledged = []
            pattern = f"**/api/queue/*/{action}"
            grader.route(pattern, lambda route: acknowledged.append((route, route.fetch())))
            if action == "review":
                grader.locator('[data-action="queue-review"]').click()
                grader.locator("#queue-reason").fill("Upper bound needs the team's clarification")
                grader.locator('#queue-action-form button[type="submit"]').click()
                await_held(grader, acknowledged)
                grader.get_by_role("button", name="Close clarification dialog", exact=True).click()
            else:
                grader.locator('[data-action="queue-release"]').click()
                await_held(grader, acknowledged)
            grader.locator("#slip-line").fill(malformed_next)
            acknowledged[0][0].fulfill(response=acknowledged[0][1])
            grader.unroute(pattern)
            expect(grader.locator("#pending-notice")).to_be_hidden()
            expect(grader.locator("#grade-selection")).to_be_empty()
            expect(grader.locator("#slip-line")).to_have_value(malformed_next)
            expect(grader.locator("#toast")).not_to_contain_text("Your change was saved. Refresh")
            item = next(item for item in api.get("/api/queue").json()["items"] if item["team_id"] == 58)
            assert item["status"] == status
            if action == "review":
                assert item["reason"] == "Upper bound needs the team's clarification"
                expect(grader.locator("#edit-dialog")).not_to_be_visible()
                grader.locator('.nav [data-view="queue"]').click()
                expect(grader.locator('[data-action="queue-resume-note"]')).to_have_count(0)
                grader.locator('.nav [data-view="grade"]').click()
                expect(grader.locator("#slip-line")).to_have_value(malformed_next)
            grader.locator("#slip-line").fill("")
        mode(grader, "fields")
        report["malformed_new_draft_does_not_block_queue_acknowledgment"] = True
        focus(grader)
        expect(grader.locator("#toast")).not_to_be_visible()

        for width, height in ((1440, 1040), (1280, 720), (390, 844)):
            grader.set_viewport_size({"width": width, "height": height})
            fit(grader, f"Focused fields {width}")
            if width >= 1280:
                for selector in ('#entry-form button[type="submit"]', "#readback"):
                    box = grader.locator(selector).bounding_box()
                    assert box and box["y"] + box["height"] <= height, (width, selector, box)
            grader.screenshot(path=str(OUT / f"grader-entry-fields-{width}.png"), full_page=True)
        grader.set_viewport_size({"width": 1440, "height": 1040})
        report["desktop_mobile_layout"] = True

        # Separate-field drafts belong to a session, never the next person using the laptop.
        fields(grader, (57, 1, 1, 51, 151))
        grader.locator('[data-action="logout"]').click()
        expect(grader.locator("#login-form")).to_be_visible()
        sign_in(grader, url, application.state.grader_code, "Another entry grader")
        if grader.locator("#slip-line").is_visible():
            expect(grader.locator("#slip-line")).to_have_value("")
            mode(grader, "fields")
        expect_fields(grader, ("", "", "", "", ""))
        report["draft_does_not_cross_signin"] = True

        # Reset/import replaces the contest while a complete draft remains on screen.
        fields(grader, (57, 1, 1, 51, 151))
        reset = api.post("/api/reset", json={"confirm": "RESET CONTEST"})
        assert reset.status_code == 200
        api.headers["X-Contest-ID"] = reset.json()["contest_id"]
        import_setup(api)
        grader.wait_for_timeout(2500)
        expect_fields(grader, (57, 1, 1, 51, 151))
        submit_fields(grader)
        expect(grader.locator("#entry-error")).to_contain_text(re.compile("contest.*changed|reset|replaced", re.I))
        assert slips(api) == []
        report["stale_contest_cannot_receive_old_draft"] = True
        assert not errors, errors
        report["page_errors"] = errors
    except Exception:
        grader.screenshot(path=str(OUT / "grader-entry-failure.png"), full_page=True)
        raise
    finally:
        for context in contexts:
            context.close()


def receive_order_case(browser, application, url, api, report):
    context = browser.new_context(viewport={"width": 1440, "height": 1040})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        sign_in(page, url, application.state.grader_code)
        mode(page, "fields")
        # A settings update cannot reinterpret four existing values as five slots.
        fields(page, (51, "", 2, "1k", "5k"))
        assert api.put("/api/settings", json={"numbered_slips": True}).status_code == 200
        page.wait_for_timeout(2500)
        expect_fields(page, (51, "", 2, "1k", "5k"))
        submit_fields(page)
        expect(page.locator("#entry-error")).not_to_be_empty()
        assert slips(api) == []
        assert api.put("/api/settings", json={"numbered_slips": False}).status_code == 200
        page.wait_for_timeout(2500)
        fields(page, ("", "", "", "", ""))
        report["numbering_mode_change_does_not_reinterpret_draft"] = True
        fields(page, (51, "", 2, "1k", "5k"))
        mode(page, "line")
        expect(page.locator("#slip-line")).to_have_value("51 2 1k 5k")
        mode(page, "fields")
        expect_fields(page, (51, "", 2, "1k", "5k"))
        submit_fields(page)
        saved(page, 51, 1)
        assert slips(api, 51)[0]["question"] == 2
        mode(page, "line")
        page.locator("#slip-line").fill("52 7 1 50 150")
        mode(page, "fields")
        expect_fields(page, (52, 7, 1, 50, 150))
        mode(page, "line")
        expect(page.locator("#slip-line")).to_have_value("52 7 1 50 150")
        mode(page, "fields")
        submit_fields(page)
        saved(page, 52, 7)
        assert slips(api, 52)[0]["slip_number"] == 7
        assert not errors, errors
        report["receive_order_auto_and_explicit_slips"] = True
    except Exception:
        page.screenshot(path=str(OUT / "grader-entry-receive-failure.png"), full_page=True)
        raise
    finally:
        context.close()


def main():
    OUT.mkdir(exist_ok=True)
    report = {"scope": "Focused grading in separate browser roles and disposable contests"}
    started = time.monotonic()
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                with server() as (application, url, api):
                    numbered_case(browser, application, url, api, report)
                with server(numbered=False) as (application, url, api):
                    receive_order_case(browser, application, url, api, report)
            finally:
                browser.close()
        report["status"] = "passed"
    except Exception as exc:
        report.update(status="failed", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        report["seconds"] = round(time.monotonic() - started, 2)
        (OUT / "grader-entry-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "traceback"}, indent=2))


if __name__ == "__main__":
    main()
