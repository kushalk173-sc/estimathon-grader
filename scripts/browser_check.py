"""Real-browser rehearsal against a disposable local contest. Run from repository root."""
from __future__ import annotations

import json
import io
import re
from pathlib import Path
import socket
import sqlite3
import sys
import threading
import time
import uuid

import httpx
import uvicorn
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.main import create_app
from paper_pdf_check import inspect_pdf, save_download

OUT = ROOT / "test-results"


def sign_in(page, url, name, code):
    page.goto(url)
    page.locator("#grader-name").fill(name)
    page.locator("#access-code").fill(code)
    page.get_by_role("button", name="Open grading desk").click()
    expect(page.locator("#slip-line")).to_be_visible()


def navigate(page, section):
    if page.locator(".shell.entry-only").count():
        page.locator('[data-action="entry-focus"]').click()
    menu = page.locator("#menu-toggle")
    if menu.is_visible() and menu.get_attribute("aria-expanded") == "false":
        menu.click()
    page.locator(f'.nav [data-view="{section}"]').click()
    expect(page.locator(f'.nav [data-view="{section}"]')).to_have_attribute("aria-current", "page")


def entry(page, line):
    page.locator("#slip-line").fill(line)
    page.locator("#slip-line").press("Enter")


def await_held(page, held):
    for _ in range(100):
        if held:
            return
        page.wait_for_timeout(25)
    raise AssertionError("The expected intercepted request never arrived")


def assert_fits(page, label):
    overflow = page.evaluate("""() => {
      if (document.documentElement.scrollWidth <= innerWidth) return null;
      return {width:innerWidth,scroll:document.documentElement.scrollWidth, elements:[...document.querySelectorAll('body *')]
        .filter(el => el.getBoundingClientRect().right > innerWidth + 1 && !el.closest('.table-wrap') && !el.closest('.nav'))
        .slice(0,8).map(el=>({tag:el.tagName,cls:el.className,right:el.getBoundingClientRect().right}))};
    }""")
    assert not overflow, f"{label} overflows: {overflow}"


def reliability_rehearsal(browser, url, codes, errors):
    """Fault injection uses only the disposable server constructed by main()."""
    blocked_context=browser.new_context()
    blocked_context.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw new DOMException('Storage blocked','SecurityError')}})")
    blocked=blocked_context.new_page()
    blocked.on("pageerror",lambda error:errors.append(str(error)))
    blocked.goto(url)
    expect(blocked.locator("#login-form")).to_be_visible()
    expect(blocked.locator("#login-error")).to_contain_text("Browser storage is unavailable")
    blocked.locator("#grader-name").fill("Storage blocked")
    blocked.locator("#access-code").fill(codes["grader_code"])
    blocked.get_by_role("button",name="Open grading desk").click()
    expect(blocked.locator("#login-error")).to_contain_text("Allow this site to store data")
    assert blocked.locator(".shell").count()==0
    blocked_context.close()
    context = browser.new_context(viewport={"width": 1440, "height": 1040}, accept_downloads=True)
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    sign_in(page, url, "Reliability host", codes["admin_code"])
    token = page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
    api = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=15)

    def slips(team):
        return [s for s in api.get("/api/state").json()["slips"] if s["team_id"] == team]

    # A response delayed after commit must not erase the NEXT slip already being typed.
    held = []
    page.route("**/api/slips", lambda route: held.append((route, route.fetch())))
    entry(page, "51 1 1 50 150")
    await_held(page, held)
    expect(page.locator("#pending-notice")).to_contain_text("Saving")
    page.locator("#slip-line").fill("51 2 2 1000 6000")
    page.locator("#slip-line").press("Enter")  # Repeated Enter while saving cannot send a second request.
    assert len(held) == 1
    held[0][0].fulfill(response=held[0][1])
    page.unroute("**/api/slips")
    expect(page.locator("#readback")).to_contain_text("Slip 1")
    expect(page.locator("#slip-line")).to_have_value("51 2 2 1000 6000")
    assert len(slips(51)) == 1
    page.locator("#slip-line").press("Enter")
    expect(page.locator("#readback")).to_contain_text("Slip 2")
    expect(page.locator("#readback")).to_have_attribute("role", "status")
    expect(page.locator("#readback")).to_have_attribute("aria-live", "polite")
    expect(page.locator("#slip-line")).to_be_focused()

    # Navigate while the server response is in flight: no null-node errors or lost draft.
    held = []
    page.route("**/api/slips", lambda route: held.append((route, route.fetch())))
    entry(page, "51 3 3 100k 300k")
    await_held(page, held)
    page.locator("#slip-line").fill("51 4 4 1b 4b")
    navigate(page, "log")
    held[0][0].fulfill(response=held[0][1])
    page.unroute("**/api/slips")
    expect(page.locator("#pending-notice")).to_be_hidden()
    navigate(page, "grade")
    expect(page.locator("#readback")).to_contain_text("Slip 3")
    expect(page.locator("#slip-line")).to_have_value("51 4 4 1b 4b")
    page.reload()
    expect(page.locator("#slip-line")).to_have_value("51 4 4 1b 4b")
    page.locator("#slip-line").fill("")

    # Lose the success response after SQLite commit, reload, and safely replay the SAME key.
    lost = []
    def lose_committed_response(route):
        response = route.fetch()
        assert response.status == 201
        lost.append(route.request.headers)
        route.abort("failed")
    page.route("**/api/slips", lose_committed_response)
    entry(page, "52 1 1 50 150")
    expect(page.locator("#entry-error")).to_contain_text("outcome is unconfirmed")
    assert len(slips(52)) == 1
    recovery = page.evaluate("JSON.parse(localStorage.getItem('estimathon.pending'))")
    assert recovery["key"] == lost[0]["idempotency-key"]
    page.unroute("**/api/slips")
    page.reload()
    expect(page.locator("#pending-notice")).to_contain_text("needs confirmation")
    expect(page.locator("#slip-line")).to_have_value("52 1 1 50 150")
    replay_headers = []
    page.on("request", lambda request: replay_headers.append(request.headers) if request.url.endswith("/api/slips") and request.method == "POST" else None)
    page.get_by_role("button", name="Retry safely").click()
    expect(page.locator("#pending-notice")).to_be_hidden()
    expect(page.locator("#readback")).to_contain_text("Slip 1")
    assert len(slips(52)) == 1, "Retry after response loss created a second slip"
    assert replay_headers[-1]["idempotency-key"] == recovery["key"]
    assert replay_headers[-1]["x-contest-id"] == recovery["contest_id"]

    # A genuine second paper slip with identical bounds requires explicit acceptance.
    page.once("dialog", lambda prompt: prompt.accept())
    entry(page, "52 2 1 50 150")
    expect(page.locator("#readback")).to_contain_text("Slip 2")
    assert len(slips(52)) == 2
    assert next(s for s in slips(52) if s["slip_number"] == 2)["counting"]
    entry(page, "52 3 2 500 6000")
    expect(page.locator("#readback")).to_contain_text("Slip 3")

    # Repeat-marked F2 events must never undo another slip.
    before = len(slips(52))
    page.evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{key:'F2',repeat:true,bubbles:true}))")
    assert len(slips(52)) == before
    page.keyboard.press("F2")
    expect(page.locator("#toast")).to_contain_text("removed")
    assert len(slips(52)) == before - 1

    # A failed refresh after a successful save must say SAVED, never outcome unknown.
    page.route("**/api/state*", lambda route: route.abort())
    entry(page, "52 4 3 100k 400k")
    expect(page.locator("#readback")).to_contain_text("Slip 4")
    expect(page.locator("#pending-notice")).to_be_hidden()
    expect(page.locator("#slip-line")).to_have_value("")
    expect(page.locator("#toast")).to_contain_text("Slip saved.")
    assert "unconfirmed" not in page.locator("#entry-error").inner_text()
    page.unroute("**/api/state*")

    # Edit and delete also survive a lost response without a second mutation.
    navigate(page, "log")
    page.locator("#log-search").fill("Interval Scouts")
    target = next(s for s in slips(52) if s["slip_number"] == 4)
    page.locator("#log-search").fill("52")
    expect(page.locator(f'[data-action="edit"][data-id="{target["id"]}"]')).to_be_visible()
    page.locator(f'[data-action="edit"][data-id="{target["id"]}"]').click()
    page.locator("#edit-high").fill("500000")
    def lose_edit(route):
        response = route.fetch()
        assert response.status == 200
        route.abort("failed")
    page.route(f"**/api/slips/{target['id']}", lose_edit)
    page.get_by_role("button", name="Save correction").click()
    expect(page.locator("#edit-error")).to_contain_text("unconfirmed")
    page.get_by_role("button", name="Close edit dialog").click()
    page.unroute(f"**/api/slips/{target['id']}")
    page.get_by_role("button", name="Retry safely").click()
    expect(page.locator("#pending-notice")).to_be_hidden()
    assert next(s for s in slips(52) if s["id"] == target["id"])["version"] == target["version"] + 1
    page.route(f"**/api/slips/{target['id']}?*", lose_edit)
    page.once("dialog", lambda prompt: prompt.accept())
    page.locator(f'[data-action="delete"][data-id="{target["id"]}"]').click()
    expect(page.locator("#pending-notice")).to_contain_text("needs confirmation")
    page.unroute(f"**/api/slips/{target['id']}?*")
    page.get_by_role("button", name="Retry safely").click()
    expect(page.locator("#pending-notice")).to_be_hidden()
    assert not any(s["id"] == target["id"] for s in slips(52))

    # A stale pre-save poll cannot overwrite the newer standings after commit.
    navigate(page,"grade")
    held=[]
    def hold_first_poll(route):
        if not held:
            held.append((route,route.fetch()))
        else:
            route.continue_()
    page.route("**/api/state*",hold_first_poll)
    await_held(page,held)
    entry(page,"54 1 1 50 150")
    expect(page.locator("#readback")).to_contain_text("Slip 1")
    expect(page.locator("#pending-notice")).to_be_hidden()
    expect(page.locator("#recent-slips")).to_contain_text("Prime Time 5")
    before_release=page.locator("#desk-stats").text_content()
    held[0][0].fulfill(response=held[0][1])
    page.unroute("**/api/state*")
    expect(page.locator("#desk-stats")).to_have_text(before_release)
    expect(page.locator("#recent-slips")).to_contain_text("Prime Time 5")

    # The recovery record must be durable BEFORE a write leaves the browser.
    page.evaluate("""() => {
      window.originalSetItem=Storage.prototype.setItem;
      Storage.prototype.setItem=function(key,value){
        if(key==='estimathon.pending')throw new DOMException('Test storage unavailable','QuotaExceededError');
        return window.originalSetItem.call(this,key,value);
      };
    }""")
    entry(page,"54 2 2 1000 6000")
    expect(page.locator("#entry-error")).to_contain_text("Enable browser storage")
    expect(page.locator("#slip-line")).to_have_value("54 2 2 1000 6000")
    assert len(slips(54))==1
    page.evaluate("() => {Storage.prototype.setItem=window.originalSetItem;}")

    # Server errors are conservative: show an unconfirmed outcome, then retry one key.
    page.route("**/api/slips",lambda route:route.fulfill(status=503,content_type="application/json",body='{"detail":"Host is restarting."}'))
    page.locator("#slip-line").press("Enter")
    expect(page.locator("#entry-error")).to_contain_text("unconfirmed")
    page.unroute("**/api/slips")
    page.get_by_role("button",name="Retry safely").click()
    expect(page.locator("#readback")).to_contain_text("Slip 2")
    assert len(slips(54))==2
    page.route("**/api/undo",lose_edit)
    page.keyboard.press("F2")
    expect(page.locator("#pending-notice")).to_contain_text("needs confirmation")
    assert len(slips(54))==1
    page.unroute("**/api/undo")
    page.reload()
    expect(page.locator("#pending-notice")).to_contain_text("needs confirmation")
    page.get_by_role("button",name="Retry safely").click()
    expect(page.locator("#pending-notice")).to_be_hidden()
    assert len(slips(54))==1, "Undo retry removed an additional slip"

    # Two graders sharing a display name still have separate ownership and undo histories.
    graders=[]
    for _ in range(2):
        ctx=browser.new_context(viewport={"width":1280,"height":900})
        grader=ctx.new_page()
        grader.on("pageerror",lambda error: errors.append(str(error)))
        sign_in(grader,url,"Same display name",codes["grader_code"])
        graders.append((ctx,grader))
    first,second=graders[0][1],graders[1][1]
    entry(first,"53 1 1 50 150")
    expect(first.locator("#readback")).to_contain_text("Slip 1")
    for grader in [first,second]:
        navigate(grader,"log")
        grader.locator("#log-search").fill("53")
        expect(grader.locator("#log-table")).to_contain_text("Fermi Friends 5")
    expect(first.locator('#log-table [data-action="edit"]')).to_have_count(1)
    expect(second.locator('#log-table [data-action="edit"]')).to_have_count(0)
    second.keyboard.press("F2")
    expect(second.locator("#toast")).to_contain_text("no entry to undo")
    assert len(slips(53))==1
    for ctx,_ in graders:ctx.close()

    # A delayed poll completing after logout cannot resurrect the signed-out workspace.
    held=[]
    page.route("**/api/state*",lambda route:held.append((route,route.fetch())))
    await_held(page,held)
    page.locator('[data-action="logout"]').click()
    expect(page.locator("#login-form")).to_be_visible()
    held[0][0].fulfill(response=held[0][1])
    page.unroute("**/api/state*")
    expect(page.locator("#login-form")).to_be_visible()
    assert page.locator(".shell").count()==0
    sign_in(page,url,"Reliability host",codes["admin_code"])
    token=page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
    api.headers["Authorization"]=f"Bearer {token}"
    # Genuine revoked session (not a mocked response) returns the browser to sign-in.
    assert api.post("/api/logout").is_success
    page.reload()
    expect(page.locator("#login-form")).to_be_visible()
    sign_in(page,url,"Reliability host",codes["admin_code"])
    token=page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
    api.headers["Authorization"]=f"Bearer {token}"

    # Backup is a valid SQLite file, downloadable without interrupting the contest.
    navigate(page,"setup")
    # A pathological PDF batch is rejected before requesting thousands of slips.
    original_limit=api.get("/api/state").json()["settings"]["slip_limit"]
    assert api.put("/api/settings",json={"slip_limit":500}).is_success
    page.reload()
    page.locator("#print-team").select_option("all")
    page.locator('[data-action="paper-pdf"]').click()
    expect(page.locator("#toast")).to_contain_text("Choose a single team")
    assert api.put("/api/settings",json={"slip_limit":original_limit}).is_success
    page.reload()
    with page.expect_download() as backup:
        page.get_by_role("button",name="Back up database").click()
    backup_path=OUT/"browser-backup.db"
    backup.value.save_as(backup_path)
    with sqlite3.connect(backup_path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert conn.execute("SELECT COUNT(*) FROM slips WHERE deleted=0").fetchone()[0]>100

    # Every view remains usable from a narrow phone through desktop.
    for width in [320,390,768,1440]:
        page.set_viewport_size({"width":width,"height":900})
        for section in ["grade","queue","log","setup","audit","board"]:
            navigate(page,section)
            assert_fits(page,f"{width}px {section}")
        if width==390:
            navigate(page,"grade")
            page.screenshot(path=str(OUT/"mobile-reliable-desk.png"),full_page=True)
    board_context=browser.new_context(viewport={"width":320,"height":900})
    board=board_context.new_page()
    board.on("pageerror",lambda error:errors.append(str(error)))
    board.goto(url+"/scoreboard")
    expect(board.locator("#board-content")).to_contain_text("Pi-Rates")
    assert_fits(board,"320px public scoreboard")

    # Empty states and hostile workbook text: the ONLY reset is this disposable test DB.
    # A saved request from the previous contest can NEVER be replayed into the new one.
    navigate(page,"grade")
    page.route("**/api/slips",lose_committed_response)
    entry(page,"55 1 1 50 150")
    expect(page.locator("#pending-notice")).to_contain_text("needs confirmation")
    old_contest=page.evaluate("JSON.parse(localStorage.getItem('estimathon.pending')).contest_id")
    page.unroute("**/api/slips")
    reset=api.post("/api/reset",json={"confirm":"RESET CONTEST"})
    assert reset.is_success,reset.text
    assert reset.json().get("backup_file")
    assert reset.json()["contest_id"]!=old_contest
    page.reload()
    navigate(page,"grade")
    expect(page.locator("#slip-line")).to_be_disabled()
    page.get_by_role("button",name="Retry safely").click()
    expect(page.locator("#entry-error")).to_contain_text("reset or replaced")
    assert not api.get("/api/state").json()["slips"]
    page.once("dialog",lambda prompt:prompt.accept())
    page.get_by_role("button",name="Clear notice").click()
    expect(page.locator("#pending-notice")).to_be_hidden()
    navigate(page,"audit")
    expect(page.locator("#audit-content")).to_contain_text("No teams")
    navigate(page,"setup")
    from openpyxl import Workbook
    workbook=Workbook()
    workbook.active.title="Teams"
    workbook.active.append(["Team Number","Team Name"])
    hostile='<img src=x onerror="window.__xss=1">'
    workbook.active.append([1,hostile])
    answers=workbook.create_sheet("Answers")
    answers.append(["Question","Answer","Text"])
    for q in range(1,14):answers.append([q,100,'<svg onload="window.__xss=2">'])
    settings=workbook.create_sheet("Settings")
    settings.append(["Key","Value"])
    settings.append(["contest_name",'<script>window.__xss=3</script>'])
    payload=io.BytesIO();workbook.save(payload)
    page.locator("#workbook-file").set_input_files({"name":"hostile-text.xlsx","mimeType":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","buffer":payload.getvalue()})
    page.get_by_role("button",name="Import workbook").click()
    expect(page.locator("#toast")).to_contain_text("Workbook imported")
    navigate(page,"grade")
    page.locator("#slip-line").fill("")  # Explicitly clear the old contest's preserved draft.
    entry(page,"1 1 1 50 150")
    expect(page.locator("#readback")).to_contain_text(hostile)
    for section in ["log","audit","board","setup","grade"]:
        navigate(page,section)
        assert page.evaluate("window.__xss === undefined"),f"XSS executed in {section}"
        assert page.locator('img[src="x"],svg[onload],script:not([src])').count()==0
    board.reload()
    expect(board.locator("#board-content")).to_contain_text(hostile)
    assert board.evaluate("window.__xss === undefined")

    # Receive-order events still grade with four fields; disabled queue endpoints
    # must never turn a healthy connection into a false offline warning.
    assert api.post("/api/reset",json={"confirm":"RESET CONTEST"}).is_success
    settings.append(["numbered_slips",False])
    auto_payload=io.BytesIO();workbook.save(auto_payload)
    imported=api.post("/api/import",files={"file":("receive-order.xlsx",auto_payload.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert imported.is_success,imported.text
    page.reload()
    navigate(page,"grade")
    expect(page.locator("#entry-example")).to_contain_text("12 7 300 5k")
    expect(page.locator("#scan-form")).to_have_count(0)
    queue_requests=[]
    page.route("**/api/queue",lambda route:(queue_requests.append(route.request.url),route.continue_()))
    page.locator("#slip-line").fill("")
    entry(page,"1 1 50 150")
    expect(page.locator("#readback")).to_contain_text("Good")
    page.wait_for_timeout(4300)
    expect(page.locator("[data-connection]")).to_contain_text("Connected")
    navigate(page,"queue")
    expect(page.locator("#intake-team")).to_be_disabled()
    expect(page.locator('[data-action="claim-next"]')).to_be_disabled()
    expect(page.locator("#queue-table")).to_contain_text("No paper")
    assert not queue_requests,"Receive-order mode polled a disabled paper queue"
    page.unroute("**/api/queue")
    assert not errors,errors
    context.close();board_context.close();api.close()
    print("Fault-injection browser checks passed: lost responses, safe replay after reload, preserved next-slip drafts, navigation races, duplicate confirmation, F2 repeat protection, edit/delete replay, session ownership/expiry, private backup, 320–1440px layouts, empty states, and workbook XSS.")


def main():
    OUT.mkdir(exist_ok=True)
    db = OUT / f"browser-{uuid.uuid4().hex[:8]}.db"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    application = create_app(db)
    application.state.port = port
    application.state.seed_demo()
    server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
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
            raise RuntimeError("Test server failed to start")
        with sqlite3.connect(db) as connection:
            codes = {key: json.loads(value) for key, value in connection.execute(
                "SELECT key,value FROM metadata WHERE key IN ('admin_code','grader_code')"
            )}
        with sync_playwright() as p:
            # Prefer an installed browser; fall back to Playwright's bundled Chromium.
            chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
            browser = p.chromium.launch(headless=True, **({"executable_path": str(chrome)} if chrome.exists() else {}))
            context = browser.new_context(viewport={"width": 1440, "height": 1040}, accept_downloads=True)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            page.locator("#grader-name").fill("Browser rehearsal")
            page.locator("#access-code").fill(codes["admin_code"])
            page.get_by_role("button", name="Open grading desk").click()
            expect(page.locator("#slip-line")).to_be_visible()
            page.locator("#slip-line").fill("60 18 1 50 200")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#readback")).to_contain_text("Good")
            expect(page.locator("#readback")).to_contain_text("Interval Scouts 5")
            expect(page.locator("#slip-line")).to_have_value("")
            expect(page.locator("#slip-line")).to_be_focused()
            page.screenshot(path=str(OUT / "grading-desk.png"), full_page=True)
            page.once("dialog", lambda event: event.dismiss())
            page.locator("#slip-line").fill("60 17 1 50 200")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#entry-error")).to_contain_text("duplicate")
            expect(page.locator("#slip-line")).to_have_value("60 17 1 50 200")

            page.locator('[data-view="log"]').first.click()
            page.locator("#log-search").fill("Interval Scouts 5")
            page.get_by_role("button", name="Edit Interval Scouts 5 slip 18").click()
            page.locator("#edit-high").fill("80")
            page.get_by_role("button", name="Save correction").click()
            expect(page.locator("#edit-dialog")).not_to_be_visible()
            expect(page.locator("#log-table")).to_contain_text("Miss")

            page.locator('[data-view="audit"]').first.click()
            page.locator("#audit-search").fill("60")
            expect(page.locator("#audit-content")).to_contain_text("Interval Scouts 5")
            expect(page.locator("#audit-content")).to_contain_text("Miss")
            assert page.locator("#audit-content .audit-none").count() == 12, "Unanswered questions must show blank, not a miss interval"

            page.locator('[data-view="setup"]').first.click()
            expect(page.locator("#connection-intro")).to_contain_text("this computer")
            expect(page.locator("#connection-info img")).to_have_count(0)
            with page.expect_download() as download:
                page.locator('[data-action="export"]').first.click()
            download.value.save_as(OUT / "browser-export.xlsx")
            page.locator("#print-team").select_option("60")
            manual_pdf, manual_trial = save_download(
                page, OUT / "browser-paper-team-60.pdf", "estimathon-slips-team-60.pdf"
            )
            inspect_pdf(manual_pdf, [60])
            inspect_pdf(manual_trial, [60], trial=True)
            assert len(context.pages) == 1, "Paper PDFs must download without a print popup"

            # QR codes are opt-in and are embedded in the downloaded PDF.
            page.locator("#print-codes").check()
            coded_pdf, coded_trial = save_download(
                page, OUT / "browser-paper-team-60-qr.pdf", "estimathon-slips-team-60-with-qr.pdf"
            )
            inspect_pdf(coded_pdf, [60])
            inspect_pdf(coded_trial, [60], trial=True)
            assert len(context.pages) == 1
            page.locator("#print-codes").uncheck()

            # Scanner Enter identifies only: it must not receive or grade the paper.
            staff_token=page.evaluate("JSON.parse(localStorage.getItem('estimathon.session')).token")
            staff_headers={"Authorization":f"Bearer {staff_token}"}
            manifest=httpx.get(url+"/api/paper-codes?team_id=59",headers=staff_headers).json()
            scan_code=next(slip["code"] for slip in manifest["slips"] if slip["slip_number"]==18)
            before_scan=httpx.get(url+"/api/state",headers=staff_headers).json()["slips"]
            before_queue=httpx.get(url+"/api/queue",headers=staff_headers).json()["items"]
            navigate(page,"grade")
            expect(page.locator("#scan-form")).to_be_hidden()
            page.locator("#slip-line").fill("")
            page.locator(".optional-scanner summary").click()
            page.locator("#scan-code").fill("not-a-valid-paper-code")
            page.locator("#scan-code").press("Enter")
            expect(page.locator("#scan-error")).not_to_be_empty()
            page.locator("#scan-code").fill(scan_code)
            page.locator("#scan-code").press("Enter")
            expect(page.locator("#grade-selection")).to_contain_text("Team 59 · Slip 18")
            expect(page.locator("#slip-line")).to_have_value("59 18 ")
            assert httpx.get(url+"/api/state",headers=staff_headers).json()["slips"]==before_scan
            assert httpx.get(url+"/api/queue",headers=staff_headers).json()["items"]==before_queue
            page.reload()
            expect(page.locator("#grade-selection")).to_contain_text("Team 59 · Slip 18")
            page.locator('[data-action="clear-selection"]').click()
            page.locator("#slip-line").fill("")

            public_context = browser.new_context(viewport={"width": 1440, "height": 1000})
            board = public_context.new_page()
            board.goto(url + "/scoreboard")
            expect(board.locator("#board-content")).to_contain_text("Pi-Rates")
            before = httpx.get(url + "/api/scoreboard").json()["standings"]
            navigate(page,"board")
            page.locator('[data-action="freeze"]').click()
            expect(board.locator("#projector-status")).to_contain_text(re.compile("frozen", re.I), timeout=6000)
            page.locator('[data-view="grade"]').first.click()
            page.locator("#slip-line").fill("60 17 2 1k 10k")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#readback")).to_contain_text("Good")
            assert httpx.get(url + "/api/scoreboard").json()["standings"] == before
            page.keyboard.press("F2")
            expect(page.locator("#toast")).to_contain_text("removed")
            page.locator('[data-view="board"]').first.click()
            page.locator('[data-action="freeze"]').click()
            expect(board.locator("#projector-status")).to_contain_text("Live", timeout=6000)
            # The round opens with ranked question results; reveal the simpler final view.
            expect(board.locator(".round-columns")).to_be_visible()
            page.locator('[data-presentation="reveal"]').click()
            expect(board.locator(".rank-columns")).to_be_visible()
            board.screenshot(path=str(OUT / "scoreboard.png"), full_page=True)
            for width,height in [(1280,720),(1920,1080),(3840,2160)]:
                board.set_viewport_size({"width":width,"height":height})
                board.wait_for_timeout(150)
                assert board.evaluate("document.documentElement.scrollHeight <= innerHeight"), "Projector must fit vertically"
                assert_fits(board,f"Projector {width}x{height}")
                expect(board.locator(".rank-table tbody tr")).to_have_count(60)
                expect(board.locator(".rank-list")).to_have_count(3)
                expect(board.locator("[data-action=board-next],#board-order,.score-grid,[data-question]")).to_have_count(0)
                rows=board.locator(".rank-table tbody tr").evaluate_all("rows => rows.map(row => ({id:Number(row.dataset.teamId),bottom:row.getBoundingClientRect().bottom}))")
                assert all(row["bottom"]<=height for row in rows), "A team was pushed off screen"
                assert [row["id"] for row in rows]==[s["team_id"] for s in httpx.get(url+"/api/scoreboard").json()["standings"]], "Projector is not in rank order"
                board.screenshot(path=str(OUT/f"projector-practice-{width}x{height}.png"),full_page=True)

            page.locator('[data-view="grade"]').first.click()
            page.locator("#slip-line").fill("999 1 1 10 20")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#entry-error")).to_contain_text("Unknown team")
            expect(page.locator("#slip-line")).to_have_value("999 1 1 10 20")
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=str(OUT / "mobile-desk.png"), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile viewport overflows"
            for section in ["log", "setup", "audit", "board", "grade"]:
                navigate(page, section)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Mobile {section} overflows"
            page.reload()
            expect(page.locator("#slip-line")).to_be_visible()
            expect(page.locator("#contest-label")).to_contain_text("Practice")
            page.locator('[data-action="logout"]').click()
            expect(page.locator("#login-form")).to_be_visible()
            page.locator("#grader-name").fill("Second grader")
            page.locator("#access-code").fill(codes["grader_code"])
            page.get_by_role("button", name="Open grading desk").click()
            expect(page.locator("#slip-line")).to_be_visible()
            expect(page.locator('[data-view="setup"]')).to_have_count(0)
            page.route("**/api/slips", lambda route: route.abort())
            page.locator("#slip-line").fill("59 18 1 50 200")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#entry-error")).to_contain_text("Could not reach")
            expect(page.locator("#slip-line")).to_have_value("59 18 1 50 200")
            page.unroute("**/api/slips")
            page.locator("#slip-line").press("Enter")
            expect(page.locator("#readback")).to_contain_text("Good")
            assert not errors, errors
            reliability_rehearsal(browser, url, codes, errors)
            browser.close()
        print("Browser rehearsal passed: login, entry, readback, correction, audit, export, printing, freeze, undo, validation, mobile layout, and refresh persistence.")
    finally:
        server.should_exit = True
        thread.join(timeout=10)


if __name__ == "__main__":
    main()
