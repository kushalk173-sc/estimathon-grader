"""Manual paper-workflow browser rehearsal, always against a disposable database.

Run from the repository root. No scanner, printer, or live contest is required.
The report distinguishes software fault recovery from physical-event throughput.
"""
from __future__ import annotations

import json
from pathlib import Path
import socket
import sys
import threading
import time
import uuid

import httpx
from playwright.sync_api import expect, sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.main import create_app
from paper_pdf_check import inspect_pdf, save_download

OUT = ROOT / "test-results"


def navigate(page, view):
    if page.locator(".shell.entry-only").count():
        page.locator('[data-action="entry-focus"]').click()
    page.locator(f'.nav [data-view="{view}"]').click()
    expect(page.locator(f'.nav [data-view="{view}"]')).to_have_attribute("aria-current", "page")


def sign_in(page, url, name, code):
    page.goto(url)
    page.locator("#grader-name").fill(name)
    page.locator("#access-code").fill(code)
    page.get_by_role("button", name="Open grading desk").click()
    expect(page.locator("#slip-line")).to_be_visible()


def manual_intake(page, team, number):
    navigate(page, "queue")
    page.locator("#intake-team").fill(str(team))
    page.locator("#intake-slip").fill(str(number))
    page.locator('#intake-form button[type="submit"]').click()


def enter(page, line):
    page.locator("#slip-line").fill(line)
    page.locator("#slip-line").press("Enter")


def note(page, text):
    page.locator("#queue-reason").fill(text)
    page.locator('#queue-action-form button[type="submit"]').click()
    expect(page.locator("#queue-action-form")).to_be_hidden()


def check_fit(page, name):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{name} overflows horizontally"


def await_held(page, held):
    for _ in range(100):
        if held:
            return
        page.wait_for_timeout(25)
    raise AssertionError("Expected committed response was not intercepted")


def rehearsal(browser, url, app, report):
    errors = []
    contexts = [browser.new_context(viewport={"width": 1440, "height": 1000}) for _ in range(3)]
    grader, organizer, station = [context.new_page() for context in contexts]
    for page in (grader, organizer, station):
        page.on("pageerror", lambda error: errors.append(str(error)))
    sign_in(grader, url, "Manual grader", app.state.grader_code)
    sign_in(organizer, url, "Paper organizer", app.state.admin_code)
    token = organizer.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
    api = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=20)

    def papers(team_id=51):
        return [item for item in api.get("/api/queue").json()["items"] if item["team_id"] == team_id]

    def paper(number, team_id=51):
        return next(item for item in papers(team_id) if item["slip_number"] == number and item["status"] != "void")

    def slips(team_id=51):
        return [item for item in api.get("/api/state").json()["slips"] if item["team_id"] == team_id]

    # A received slip can be confirmed after its committed response is lost.
    lost_intake = []
    def lose_intake(route):
        response = route.fetch()
        assert response.status in (200, 201)
        lost_intake.append(route.request.headers)
        route.abort("failed")
    grader.route("**/api/intake", lose_intake)
    manual_intake(grader, 51, 1)
    expect(grader.locator("#intake-error")).to_contain_text("unconfirmed")
    assert len(papers()) == 1 and paper(1)["status"] == "waiting" and slips() == []
    grader.unroute("**/api/intake")
    grader.reload()
    expect(grader.locator("#pending-notice")).to_contain_text("confirmation")
    replayed = []
    grader.on("request", lambda request: replayed.append(request.headers) if request.url.endswith("/api/intake") and request.method == "POST" else None)
    grader.get_by_role("button", name="Retry safely").click()
    expect(grader.locator("#pending-notice")).to_be_hidden()
    assert replayed[-1]["idempotency-key"] == lost_intake[0]["idempotency-key"]
    assert len(papers()) == 1
    report["checks"].append("Manual intake response loss, reload and same-key retry created one receipt")

    # Claiming fills only identity; typing and Enter remain the main grading path.
    navigate(grader, "queue")
    grader.locator('[data-action="claim-next"]').click()
    expect(grader.locator("#grade-selection")).to_contain_text("Team 51 · Slip 1")
    expect(grader.locator("#slip-line")).to_have_value("51 1 ")
    assert slips() == []
    lost_grade = []
    def lose_grade(route):
        response = route.fetch()
        assert response.status == 201
        lost_grade.append(route.request.headers)
        route.abort("failed")
    grader.route("**/api/slips", lose_grade)
    enter(grader, "51 1 1 50 150")
    expect(grader.locator("#entry-error")).to_contain_text("unconfirmed")
    assert paper(1)["status"] == "graded" and len(slips()) == 1
    grader.unroute("**/api/slips")
    grader.reload()
    expect(grader.locator("#pending-notice")).to_contain_text("confirmation")
    grader.get_by_role("button", name="Retry safely").click()
    expect(grader.locator("#pending-notice")).to_be_hidden()
    expect(grader.locator("#readback")).to_contain_text("Slip 1")
    assert len(slips()) == 1 and len(papers()) == 1
    report["checks"].append("Claimed manual grade commits with receipt atomically and survives lost response/reload")

    # An unreadable paper can be held immediately, without inventing an answer.
    grader.locator("#slip-line").fill("51 2")
    grader.locator('[data-action="set-aside"]').click()
    grader.locator("#queue-reason").fill("PRIVATE NOTE: lower bound needs confirmation")
    grader.get_by_role("button", name="Keep note for later").click()
    navigate(grader, "queue")
    grader.reload()
    grader.locator('[data-action="queue-resume-note"]').click()
    expect(grader.locator("#queue-reason")).to_have_value("PRIVATE NOTE: lower bound needs confirmation")
    note(grader, "PRIVATE NOTE: lower bound needs confirmation")
    assert paper(2)["status"] == "review" and len(slips()) == 1
    navigate(organizer, "queue")
    organizer.locator('#queue-filter [data-status="review"]').click()
    organizer.locator(f'[data-queue-id="{paper(2)["id"]}"] [data-action="queue-resolve"]').click()
    note(organizer, "Organizer confirmed lower bound with team")
    assert paper(2)["status"] == "waiting"
    navigate(grader, "grade")
    grader.locator("#slip-line").fill("")
    navigate(grader, "queue")
    grader.locator('#queue-filter [data-status="waiting"]').click()
    grader.locator(f'[data-queue-id="{paper(2)["id"]}"] [data-action="queue-claim"]').click()
    enter(grader, "51 2 2 1k 10k")
    expect(grader.locator("#readback")).to_contain_text("Slip 2")
    assert paper(2)["status"] == "graded" and len(slips()) == 2
    report["checks"].append("Manual clarification, preserved draft, organizer resolution and grading require no scanner")

    # Public feedback freezes processing together with scores and excludes notes.
    station.goto(url + "/team-results?team_id=51")
    expect(station.locator("#team-results-content")).to_contain_text("2/18 graded slips")
    assert "PRIVATE NOTE" not in station.locator("body").inner_text()
    assert api.post("/api/freeze", json={"frozen": True}).status_code == 200
    expect(station.locator("#team-results-status")).to_contain_text("frozen", timeout=7000)
    frozen_html = station.locator("#team-results-content").inner_html()

    # Explicit takeover makes an old desk's claim unusable while retaining paper.
    manual_intake(grader, 51, 3)
    expect(grader.locator("#intake-readback")).to_contain_text("Slip 3")
    grader.locator('[data-action="claim-next"]').click()
    expect(grader.locator("#grade-selection")).to_contain_text("Slip 3")
    navigate(organizer, "queue")
    organizer.locator('#queue-filter [data-status="claimed"]').click()
    organizer.locator(f'[data-queue-id="{paper(3)["id"]}"] [data-action="queue-takeover"]').click()
    note(organizer, "Physical paper handed to organizer")
    expect(organizer.locator("#grade-selection")).to_contain_text("Slip 3")
    enter(grader, "51 3 3 100k 300k")
    expect(grader.locator("#entry-error")).not_to_be_empty()
    assert len(slips()) == 2
    expect(grader.get_by_role("button", name="Clear outdated selection")).to_be_visible(timeout=7000)
    claimed_before_clear = paper(3)
    clear_requests = []
    def capture_clear_request(request):
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            clear_requests.append(request.url)
    grader.on("request", capture_clear_request)
    grader.get_by_role("button", name="Clear outdated selection").click()
    expect(grader.locator("#grade-selection")).to_be_empty()
    expect(grader.locator("#slip-line")).to_have_value("51 3 3 100k 300k")
    grader.remove_listener("request", capture_clear_request)
    assert clear_requests == [] and paper(3) == claimed_before_clear
    report["checks"].append("Clearing an outdated claim preserves typed bounds and makes no server mutation")
    enter(organizer, "51 3 3 100k 300k")
    expect(organizer.locator("#readback")).to_contain_text("Slip 3")
    assert len(slips()) == 3 and paper(3)["status"] == "graded"
    station.wait_for_timeout(2300)
    assert station.locator("#team-results-content").inner_html() == frozen_html
    report["checks"].append("Explicit physical handoff invalidates old claim; public frozen receipt/grade details do not change")

    station.route("**/api/team-results*", lambda route: route.abort("failed"))
    expect(station.locator("#team-results-status")).to_contain_text("Offline", timeout=7000)
    assert station.locator("#team-results-content").inner_html() == frozen_html
    station.unroute("**/api/team-results*")
    assert api.post("/api/freeze", json={"frozen": False}).status_code == 200
    expect(station.locator("#team-results-status")).to_contain_text("Live", timeout=7000)
    expect(station.locator("#team-results-content")).to_contain_text("3/18 graded slips", timeout=7000)
    station.screenshot(path=str(OUT / "paper-team-results.png"), full_page=True)
    station.set_viewport_size({"width": 390, "height": 844})
    check_fit(station, "Mobile team results")
    report["checks"].append("Public feedback retains last frozen result offline and recovers live; mobile fits")

    # A delayed success must not erase a clarification edited after submission.
    grader.locator("#slip-line").fill("53 1")
    grader.locator('[data-action="set-aside"]').click()
    old_note = "Original note: unreadable lower bound"
    newer_note = "Newer note: team confirmed the digit is 9; organizer must review"
    grader.locator("#queue-reason").fill(old_note)
    held_note = []
    grader.route("**/api/intake", lambda route: held_note.append((route, route.fetch())))
    grader.locator('#queue-action-form button[type="submit"]').click()
    await_held(grader, held_note)
    assert paper(1, 53)["reason"] == old_note
    grader.locator("#queue-reason").fill(newer_note)
    held_note[0][0].fulfill(response=held_note[0][1])
    grader.unroute("**/api/intake")
    expect(grader.locator("#pending-notice")).to_be_hidden()
    expect(grader.locator("#queue-action-form")).to_be_visible()
    expect(grader.locator("#queue-reason")).to_have_value(newer_note)
    assert paper(1, 53)["reason"] == old_note and slips(53) == []
    grader.reload()
    navigate(grader, "queue")
    grader.locator('[data-action="queue-resume-note"]').click()
    expect(grader.locator("#queue-reason")).to_have_value(newer_note)
    grader.get_by_role("button", name="Keep note for later").click()
    navigate(grader, "grade")
    grader.locator("#slip-line").fill("54 1")
    replacement_prompts = []
    def reject_replacement(dialog):
        replacement_prompts.append(dialog.message)
        dialog.dismiss()
    grader.once("dialog", reject_replacement)
    grader.locator('[data-action="set-aside"]').click()
    await_held(grader, replacement_prompts)
    assert len(replacement_prompts) == 1 and "Replace" in replacement_prompts[0]
    expect(grader.locator("#queue-action-form")).to_be_hidden()
    retained = grader.evaluate("JSON.parse(sessionStorage.getItem('estimathon.workflow')).note")
    assert retained["team_id"] == 53 and retained["reason"] == newer_note
    grader.once("dialog", lambda dialog: dialog.accept())
    grader.locator('[data-action="set-aside"]').click()
    expect(grader.locator("#queue-reason")).to_have_value("")
    note(grader, "Question 1 is clear, but the paper's minimum exceeds its maximum")
    assert paper(1, 54)["status"] == "review"
    report["checks"].append("Delayed note success preserves newer text through reload; replacing another paper's unsaved note requires confirmation")

    # An actual invalid paper is counted, then corrected without changing identity.
    navigate(organizer, "queue")
    organizer.locator('#queue-filter [data-status="review"]').click()
    organizer.locator(f'[data-queue-id="{paper(1, 54)["id"]}"] [data-action="queue-adjudicate"]').click()
    organizer.locator("#queue-reason").fill("Organizer confirmed the original paper has reversed bounds")
    organizer.locator('#queue-action-form button[type="submit"]').click()
    assert not organizer.locator("#queue-question").evaluate("input => input.checkValidity()")
    assert paper(1, 54)["status"] == "review" and slips(54) == []
    organizer.locator("#queue-question").fill("1")
    organizer.locator('#queue-action-form button[type="submit"]').click()
    expect(organizer.locator("#queue-action-form")).to_be_hidden()
    invalid = slips(54)[0]
    assert invalid["invalid_reason"] and invalid["low"] == invalid["high"] == ""
    navigate(organizer, "grade")
    expect(organizer.locator("#readback")).to_contain_text("Counted as miss")
    expect(organizer.locator("#readback")).to_contain_text("No valid interval recorded")
    navigate(organizer, "log")
    organizer.locator("#log-search").fill("54")
    organizer.locator(f'[data-action="edit"][data-id="{invalid["id"]}"]').click()
    expect(organizer.locator("#edit-team")).to_be_disabled()
    expect(organizer.locator("#edit-slip")).to_have_attribute("readonly", "")
    organizer.locator("#edit-low").fill("50")
    organizer.locator("#edit-high").fill("150")
    organizer.get_by_role("button", name="Save correction").click()
    expect(organizer.locator("#edit-form")).to_be_hidden()
    corrected = slips(54)[0]
    assert corrected["id"] == invalid["id"] and corrected["good"] and not corrected["invalid_reason"]
    assert paper(1, 54)["status"] == "graded" and len(slips(54)) == 1
    report["checks"].append("Organizer adjudication requires a known question, records empty bounds explicitly and can be corrected in the log")

    # Original quick direct typing remains usable, and printing needs no barcode.
    navigate(organizer, "grade")
    enter(organizer, "52 1 1 50 150")
    # Team 54's previous readback also says "Slip 1". Wait for this paper's
    # identity so the assertion cannot run before the new save has completed.
    expect(organizer.locator("#readback h3")).to_contain_text("Team 52")
    expect(organizer.locator("#readback")).to_contain_text("Slip 1")
    assert len(slips(52)) == 1 and paper(1, 52)["source"] == "direct"
    navigate(organizer, "setup")
    expect(organizer.locator("#print-codes")).not_to_be_checked()
    manifests = []
    organizer.on("request", lambda request: manifests.append(request.url) if "/api/paper-codes" in request.url else None)
    organizer.locator("#print-team").select_option("51")
    paper_pdf, trial_pdf = save_download(
        organizer, OUT / "paper-manual-team-51.pdf", "estimathon-slips-team-51.pdf"
    )
    inspect_pdf(paper_pdf, [51])
    inspect_pdf(trial_pdf, [51], trial=True)
    assert len(contexts[1].pages) == 1
    assert manifests == []
    report["checks"].append("Original five-field direct grading and paired trial/full A4 cut-stack PDFs work with barcodes off and no print popup")

    navigate(organizer, "queue")
    organizer.locator('#queue-filter [data-status="all"]').click()
    organizer.locator("#queue-search").fill("51")
    organizer.screenshot(path=str(OUT / "paper-queue.png"), full_page=True)
    organizer.set_viewport_size({"width": 390, "height": 844})
    check_fit(organizer, "Mobile queue")
    assert errors == [], errors
    report["page_errors"] = errors
    report["checks"].append("Queue fits mobile width; no uncaught browser errors")
    api.close()
    for context in contexts:
        context.close()


def main():
    OUT.mkdir(exist_ok=True)
    database = OUT / f"paper-browser-{uuid.uuid4().hex[:8]}.db"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = create_app(database)
    app.state.port = port
    app.state.seed_demo()
    url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    report = {"passed": False, "checks": [], "disposable_database": str(database), "scope": "Software fault rehearsal; no measured human throughput, scanner or physical printing claims"}
    started = time.perf_counter()
    thread.start()
    try:
        for _ in range(100):
            try:
                if httpx.get(url + "/api/health", timeout=1).is_success:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.1)
        else:
            raise RuntimeError("Disposable test server did not start")
        with sync_playwright() as playwright:
            chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            browser = playwright.chromium.launch(headless=True, **({"executable_path": str(chrome)} if chrome.exists() else {}))
            try:
                rehearsal(browser, url, app, report)
            finally:
                browser.close()
        report["passed"] = True
        print(f"Paper workflow browser rehearsal passed: {len(report['checks'])} checks.")
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        report["seconds"] = round(time.perf_counter() - started, 2)
        (OUT / "paper-workflow-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        server.should_exit = True
        thread.join(timeout=10)


if __name__ == "__main__":
    main()
