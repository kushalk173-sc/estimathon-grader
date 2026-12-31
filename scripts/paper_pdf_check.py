"""Direct PDF-download browser checks against a disposable local contest only."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from pathlib import Path
import json
import math
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import traceback

import httpx
from playwright.sync_api import expect, sync_playwright
from pypdf import PdfReader
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.main import create_app
from app.paper_codes import parse_code
from projector_check import launch_browser

OUT = ROOT / "test-results"
LOGO_SIZES = {(1121, 1200), (614, 313)}
PDF_BUTTON = '[data-action="paper-pdf"]'
PACKAGE_ROUTE = "**/api/paper-slips-package?*"


def inspect_pdf(path, team_ids, slips_per_team=18, private_strings=(), trial=False):
    """Virtually cut downloaded sheets and verify complete fixed-position bundles."""
    import pymupdf
    reader = PdfReader(path)
    assert len(reader.pages) == (1 if trial else math.ceil(len(team_ids) / 8) * slips_per_team)
    all_text, identities = [], []
    for index, page in enumerate(reader.pages):
        group = team_ids[(index // slips_per_team) * 8:(index // slips_per_team + 1) * 8]
        number = index % slips_per_team + 1
        assert abs(float(page.mediabox.width) - 595.2756) < .001
        assert abs(float(page.mediabox.height) - 841.8898) < .001
        text = page.extract_text()
        assert [int(value) for value in re.findall(r"\bTEAM\s+(\d+)", text)] == group, text
        assert [int(value) for value in re.findall(r"\bSLIP\s+(\d+)", text)] == [number] * len(group), text
        assert ("TRIAL" in text) == trial
        for label in ("QUESTION", "MINIMUM", "MAXIMUM"):
            assert len(re.findall(r"\b" + label + r"\b", text)) == len(group)
        resources = page["/Resources"]["/XObject"]
        draws = Counter()
        for operands, operator in page.get_contents().operations:
            if operator == b"Do":
                obj = resources[operands[0]].get_object()
                if obj.get("/Subtype") == "/Image":
                    draws[(int(obj["/Width"]), int(obj["/Height"]))] += 1
        assert set(draws) == LOGO_SIZES, draws
        assert all(count == len(group) for count in draws.values()), draws
        identities.extend((team, number) for team in group)
        all_text.append(text)
    with pymupdf.open(path) as document:
        for index, page in enumerate(document):
            group = team_ids[(index // slips_per_team) * 8:(index // slips_per_team + 1) * 8]
            number = index % slips_per_team + 1
            width, height = page.rect.width, page.rect.height
            for slot in range(8):
                x, y = slot % 2 * width / 2, slot // 2 * height / 4
                text = page.get_text(clip=pymupdf.Rect(x+.1, y+.1, x+width/2-.1, y+height/4-.1))
                if slot < len(group):
                    assert re.findall(r"\bTEAM\s+(\d+)\b", text) == [str(group[slot])]
                    assert re.findall(r"\bSLIP\s+(\d+)\b", text) == [str(number)]
                else:
                    assert not text.strip(), text
    combined = "\n".join(all_text)
    for secret in private_strings:
        assert secret not in combined
    assert "Answer key" not in combined and "Print paper slips" not in combined
    expected = [(team, number) for offset in range(0, len(team_ids), 8)
                for number in range(1, slips_per_team + 1) for team in team_ids[offset:offset+8]]
    if trial:
        expected = [(team, 1) for team in team_ids[:8]]
    assert identities == expected
    return {"pages": len(reader.pages), "slips": len(identities), "logos_on_every_slip": True,
            "a4_page_size": True, "fixed_cut_stack_slots": True, "trial": trial,
            "bytes": Path(path).stat().st_size}


def inspect_qr_pdf(path, contest_id, team, slips_per_team=18):
    """Decode the vector QR codes after the PDF renderer paints the real pages."""
    import pymupdf
    from PIL import Image
    import zxingcpp
    document = pymupdf.open(path)
    found = []
    try:
        for page in document:
            bitmap = page.get_pixmap(matrix=pymupdf.Matrix(4, 4), alpha=False)
            rendered = Image.frombytes("RGB", (bitmap.width, bitmap.height), bitmap.samples)
            for barcode in zxingcpp.read_barcodes(rendered):
                found.append(parse_code(barcode.text))
    finally:
        document.close()
    assert sorted((item["team_id"], item["slip_number"]) for item in found) == [(team, number) for number in range(1, slips_per_team + 1)]
    assert all(item["contest_id"] == contest_id for item in found)
    return {"decoded_codes": len(found), "contest_bound": True, "render_dpi": 288}


def sign_in(page, url, code):
    page.goto(url)
    page.locator("#grader-name").fill("PDF rehearsal organizer")
    page.locator("#access-code").fill(code)
    page.get_by_role("button", name="Open grading desk").click()
    expect(page.locator("#slip-line")).to_be_visible()
    page.locator('.nav [data-view="setup"]').click()
    expect(page.locator(PDF_BUTTON)).to_be_visible()


def held_response(page, held):
    for _ in range(100):
        if held:
            return
        page.wait_for_timeout(25)
    raise AssertionError("PDF response was not intercepted")


def save_download(page, path, filename):
    captured = []
    on_download = lambda download: captured.append(download)
    page.on("download", on_download)
    try:
        page.locator(PDF_BUTTON).click()
        deadline = time.monotonic() + 120
        while len(captured) < 2 and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        assert len(captured) == 2, [item.suggested_filename for item in captured]
        trial_name = filename.removesuffix(".pdf") + "-trial.pdf"
        assert [item.suggested_filename for item in captured] == [trial_name, filename]
        trial_path = path.with_name(path.stem + "-trial.pdf")
        captured[0].save_as(trial_path)
        captured[1].save_as(path)
    finally:
        page.remove_listener("download", on_download)
    expect(page.locator(PDF_BUTTON)).to_be_enabled()
    expect(page.locator('[data-action="paper-pdf-again"][data-kind="trial"]')).to_be_visible()
    expect(page.locator('[data-action="paper-pdf-again"][data-kind="full"]')).to_be_visible()
    return path, trial_path


def run(url, application, report):
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        context = browser.new_context(viewport={"width": 1440, "height": 1040}, accept_downloads=True)
        browser_actions = []
        context.expose_binding("recordPdfBrowserAction", lambda source, action: browser_actions.append(action))
        context.add_init_script("""window.print=()=>window.recordPdfBrowserAction('print');
          const originalOpen=window.open.bind(window);
          window.open=(...args)=>{window.recordPdfBrowserAction('open');return originalOpen(...args)};""")
        page = context.new_page()
        errors, downloads, pages, requests = [], [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("download", lambda download: downloads.append(download.suggested_filename))
        context.on("page", lambda new_page: pages.append(new_page))
        page.on("request", lambda request: requests.append(request.url))
        try:
            sign_in(page, url, application.state.admin_code)
            token = page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
            with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=120) as client:
                before = client.get("/api/state").json()
                contest_id = before["contest_id"]
                client.headers["X-Contest-ID"] = contest_id
                queue_before = client.get("/api/queue").json()
                private = (application.state.admin_code, application.state.grader_code, "91234567890123456789",
                           *(team["name"] for team in before["teams"]))
                expect(page.get_by_role("button", name="Save PDFs", exact=True)).to_be_visible()
                assert page.get_by_role("button", name=re.compile("print", re.I)).count() == 0
                expect(page.locator("#print-codes")).not_to_be_checked()
                page.locator("#print-team").select_option("51")
                first, first_trial = save_download(page, OUT / "paper-pdf-team-51.pdf", "estimathon-slips-team-51.pdf")
                report["one_team"] = inspect_pdf(first, [51], private_strings=private)
                report["one_page_trial"] = inspect_pdf(first_trial, [51], private_strings=private, trial=True)
                assert not [request for request in requests if "/api/paper-codes" in request]
                page.locator("#print-codes").check()
                coded, coded_trial = save_download(page, OUT / "paper-pdf-team-51-qr.pdf", "estimathon-slips-team-51-with-qr.pdf")
                report["optional_qr"] = inspect_pdf(coded, [51], private_strings=private)
                inspect_pdf(coded_trial, [51], private_strings=private, trial=True)
                report["optional_qr"].update(inspect_qr_pdf(coded, contest_id, 51))
                page.locator("#print-codes").uncheck()
                page.locator("#print-team").select_option("all")
                started = time.perf_counter()
                all_teams, all_trial = save_download(page, OUT / "paper-pdf-all-teams.pdf", "estimathon-slips-all-teams.pdf")
                elapsed = time.perf_counter() - started
                report["all_teams"] = inspect_pdf(all_teams, list(range(1, 61)), private_strings=private)
                report["all_team_trial"] = inspect_pdf(all_trial, list(range(1, 61)), private_strings=private, trial=True)
                report["all_teams"]["download_seconds"] = round(elapsed, 2)
                # Browser download policies may block one automatic save. Either file
                # must remain individually available without creating a new package.
                package_requests_before = len([request for request in requests if "/api/paper-slips-package" in request])
                for kind, expected_file in (("trial", all_trial), ("full", all_teams)):
                    with page.expect_download(timeout=30000) as retry:
                        page.locator(f'[data-action="paper-pdf-again"][data-kind="{kind}"]').click()
                    fallback = OUT / f"paper-pdf-fallback-{kind}.pdf"
                    retry.value.save_as(fallback)
                    assert fallback.read_bytes() == expected_file.read_bytes()
                assert len([request for request in requests if "/api/paper-slips-package" in request]) == package_requests_before
                report["individual_download_fallback"] = True
                assert client.get("/api/state").json() == before
                assert client.get("/api/queue").json() == queue_before
                report["no_contest_or_queue_mutations"] = True

                # A setup change in another organizer's browser invalidates the
                # prepared pair, so the old files cannot be offered again.
                count_before = len(downloads)
                response = client.put("/api/settings", json={"contest_name": "Changed paper-sheet setup"})
                assert response.status_code == 200, response.text
                expect(page.locator("#paper-downloads")).to_be_hidden(timeout=10000)
                assert len(downloads) == count_before
                report["changed_setup_invalidates_prepared_downloads"] = True

                # A completed old request must not replace a newer pair after
                # the organizer leaves and re-enters Setup while it is pending.
                page.locator("#print-team").select_option("51")
                held_old_package = []

                def hold_first_package(route):
                    if not held_old_package:
                        held_old_package.append((route, route.fetch(timeout=120000)))
                    else:
                        route.continue_()

                page.route(PACKAGE_ROUTE, hold_first_package)
                try:
                    page.locator(PDF_BUTTON).click()
                    held_response(page, held_old_package)
                    page.locator('.nav [data-view="grade"]').click()
                    page.locator('.nav [data-view="setup"]').click()
                    page.locator("#print-team").select_option("52")
                    newer, newer_trial = save_download(page, OUT / "paper-pdf-newer-selection.pdf", "estimathon-slips-team-52.pdf")
                    inspect_pdf(newer, [52], private_strings=private)
                    inspect_pdf(newer_trial, [52], private_strings=private, trial=True)
                    count_before = len(downloads)
                    held_old_package[0][0].fulfill(response=held_old_package[0][1])
                    expect(page.locator("#toast")).to_contain_text(re.compile("replaced|latest selection", re.I))
                    assert len(downloads) == count_before
                    with page.expect_download(timeout=30000) as latest_again:
                        page.locator('[data-action="paper-pdf-again"][data-kind="full"]').click()
                    assert latest_again.value.suggested_filename == "estimathon-slips-team-52.pdf"
                    newer_again = OUT / "paper-pdf-newer-selection-again.pdf"
                    latest_again.value.save_as(newer_again)
                    assert newer_again.read_bytes() == newer.read_bytes()
                finally:
                    page.unroute(PACKAGE_ROUTE, hold_first_package)
                report["older_request_cannot_replace_newer_prepared_files"] = True

                # Freeze only the first validation response at setup A. Allow
                # normal polling to observe setup B before delivering old A.
                held_old_state = []

                def hold_first_state(route):
                    if not held_old_state:
                        held_old_state.append((route, route.fetch(timeout=30000)))
                    else:
                        route.continue_()

                page.wait_for_function("!polling")
                page.evaluate("polling=true")
                page.route("**/api/state", hold_first_state)
                try:
                    count_before = len(downloads)
                    page.locator(PDF_BUTTON).click()
                    held_response(page, held_old_state)
                    page.evaluate("polling=false")
                    changed_name = "Newer setup observed while PDF validation waited"
                    response = client.put("/api/settings", json={"contest_name": changed_name})
                    assert response.status_code == 200, response.text
                    page.wait_for_function("name => state?.settings.contest_name === name", arg=changed_name, timeout=10000)
                    held_old_state[0][0].fulfill(response=held_old_state[0][1])
                    expect(page.locator(PDF_BUTTON)).to_be_enabled()
                    expect(page.locator("#toast")).to_contain_text(re.compile("setup changed|request was replaced", re.I))
                    expect(page.locator("#paper-downloads")).to_be_hidden()
                    assert len(downloads) == count_before
                finally:
                    page.evaluate("polling=false")
                    page.unroute("**/api/state", hold_first_state)
                report["older_state_response_cannot_overrule_newer_polled_setup"] = True

                # A failed download keeps the selection and supports an ordinary retry.
                page.locator("#print-team").select_option("52")
                page.locator("#print-codes").check()
                count_before = len(downloads)
                page.route(PACKAGE_ROUTE, lambda route: route.abort("failed"))
                page.locator(PDF_BUTTON).click()
                expect(page.locator("#toast")).to_contain_text("Could not reach")
                expect(page.locator(PDF_BUTTON)).to_be_enabled()
                expect(page.locator("#print-team")).to_have_value("52")
                expect(page.locator("#print-codes")).to_be_checked()
                assert len(downloads) == count_before
                page.unroute(PACKAGE_ROUTE)
                retried, retried_trial = save_download(page, OUT / "paper-pdf-team-52-retry.pdf", "estimathon-slips-team-52-with-qr.pdf")
                inspect_pdf(retried, [52], private_strings=private)
                inspect_pdf(retried_trial, [52], private_strings=private, trial=True)
                report["failed_download_preserves_selection_and_retries"] = True

                # The completed file must be discarded if its operator signs out.
                held = []
                page.route(PACKAGE_ROUTE, lambda route: held.append((route, route.fetch(timeout=120000))))
                page.locator(PDF_BUTTON).click()
                held_response(page, held)
                expect(page.locator(PDF_BUTTON)).to_be_disabled()
                count_before = len(downloads)
                page.locator('[data-action="logout"]').click()
                expect(page.locator("#login-form")).to_be_visible()
                held[0][0].fulfill(response=held[0][1])
                expect(page.locator("#toast")).to_contain_text(re.compile("sign-in|contest changed|request was replaced", re.I))
                assert len(downloads) == count_before
                page.unroute(PACKAGE_ROUTE)
                report["signout_discards_inflight_pdf"] = True

                # A reset racing the completed PDF cannot download old-event sheets.
                sign_in(page, url, application.state.admin_code)
                token = page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
                client.headers["Authorization"] = f"Bearer {token}"
                page.locator("#print-team").select_option("51")
                held = []
                page.route(PACKAGE_ROUTE, lambda route: held.append((route, route.fetch(timeout=120000))))
                page.locator(PDF_BUTTON).click()
                held_response(page, held)
                count_before = len(downloads)
                response = client.post("/api/reset", json={"confirm": "RESET CONTEST"})
                assert response.status_code == 200
                held[0][0].fulfill(response=held[0][1])
                expect(page.locator("#toast")).to_contain_text(re.compile("contest.*(changed|reset|replaced)|sign-in|request was replaced", re.I))
                page.wait_for_timeout(100)
                assert len(downloads) == count_before
                page.unroute(PACKAGE_ROUTE)
                report["contest_reset_discards_inflight_pdf"] = True
                report["print_calls"] = browser_actions.count("print")
                report["window_open_calls"] = browser_actions.count("open")
                # Edge can open its own downloads hub after several downloads.
                # It is browser chrome, not a popup created by the application.
                app_pages = [opened.url for opened in pages if opened.url != "edge://downloads-hub/"]
                report["opened_app_pages"] = app_pages
                assert not browser_actions and not app_pages
                assert not errors, errors
                report.update(status="passed", no_print_dialog=True, no_popup=True, page_errors=[])
        except Exception as exc:
            report.update(status="failed", error=str(exc), traceback=traceback.format_exc())
            page.screenshot(path=str(OUT / "paper-pdf-failure.png"), full_page=True)
            raise
        finally:
            context.close()
            browser.close()


def main():
    OUT.mkdir(exist_ok=True)
    artifacts = ROOT / ".test-artifacts"
    artifacts.mkdir(exist_ok=True)
    report = {"scope": "Disposable local contest; actual downloaded PDFs and browser fault recovery"}
    try:
        with tempfile.TemporaryDirectory(prefix="paper-pdf-", dir=artifacts) as directory:
            database = Path(directory) / "contest.db"
            application = create_app(database)
            application.state.seed_demo()
            with closing(sqlite3.connect(database)) as conn:
                with conn:
                    conn.execute("UPDATE questions SET answer=? WHERE number=1", ("91234567890123456789",))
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
                assert server.started
                run(f"http://127.0.0.1:{port}", application, report)
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                assert not thread.is_alive()
    finally:
        (OUT / "paper-pdf-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
