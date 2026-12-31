"""Adversarial projector checks using synthetic responses and a static-only server.

No application database is opened. Run from the repository root with the project
environment. Screenshots and projector-report.json are saved in test-results/.
"""
from __future__ import annotations

from copy import deepcopy
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import threading
import traceback

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test-results"
HUGE_SCORE = "1" + "0" * 200
ROWS = ".rank-table tbody tr[data-team-id]"


class StaticHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT / "app" / "static"), **kwargs)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/registration":
            payload = json.dumps({"contest_id": "synthetic-projector", "contest_name": "Apex practice Estimathon",
                                  "open": False, "version": 0, "team_count": 0, "capacity": 56, "remaining": 56}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.split("?")[0].rstrip("/") == "/scoreboard":
            self.path = "/index.html"
        elif self.path.startswith("/static/"):
            self.path = self.path[len("/static"):]
        super().do_GET()

    def log_message(self, *_):
        pass


def rank_rows(rows):
    rows.sort(key=lambda row: (int(row["score"]), row["team_id"]))
    for row in rows:
        row["rank"] = next(index + 1 for index, candidate in enumerate(rows) if candidate["score"] == row["score"])
    return rows


def synthetic_board(*, team_count=60, extreme=False):
    names = {1: "Pi-Rates π", 2: "UnbrokenName" * 9,
             3: '<img src=x onerror="window.projectorInjection=true">',
             4: "测量者 · Δύναμη · التقدير · 🚀"}
    scores = {1: "23", 3: "23", 2: HUGE_SCORE if extreme else "10000001", 5: str(int(HUGE_SCORE) + 1) if extreme else "10000002",
              6: "20480", 7: "20481", 8: "34816", 9: "81920", 10: "100000", 11: "999999"}
    rows = [{"team_id": team, "team_name": names.get(team, f"Practice team {team:02d}"),
             "good_count": team % 14, "slips_used": team % 19,
             "score": scores.get(team, str(1000 + 17 * team)),
             "question_results": [{"question": q, "status": "good", "ratio": str(q)} for q in range(1, 14)]}
            for team in range(1, team_count + 1)]
    return {"frozen": False, "updated_at": "2026-11-10T01:00:00+00:00",
            "settings": {"contest_name": "Apex practice Estimathon", "question_count": 13, "slip_limit": 18},
            "standings": rank_rows(rows)}


def projector_payload(board, *, mode="final", phase="final", remaining=0, version=1, pending=None):
    """Synthetic public projector envelope, independent of the real database."""
    return {"board": board,
            "display": {"mode": mode, "phase": phase, "duration_seconds": 1800,
                        "remaining_seconds": remaining,
                        "server_now": "2026-11-30T12:00:00+00:00", "ends_at": None,
                        "version": version},
            "pending": pending}


def launch_browser(playwright):
    options = {"channel": "msedge"} if sys.platform == "win32" else {}
    return playwright.chromium.launch(headless=True, **options)


def row_ids(page):
    return page.locator(ROWS).evaluate_all("rows=>rows.map(row=>Number(row.dataset.teamId))")


def assert_all_teams(page, payload):
    expected = [row["team_id"] for row in payload["standings"]]
    first = row_ids(page)
    if page.viewport_size['width'] >= 1920:
        assert first == expected, first
    seen = []
    exact_examples = {6: '20,480', 7: '20,481', 8: '34,816', 9: '81,920', 10: '100,000', 11: '999,999'}
    for _ in range(len(expected) + 1):
        visible = row_ids(page)
        assert visible and visible == expected[len(seen):len(seen) + len(visible)]
        assert not set(seen).intersection(visible)
        ranks = page.locator(f"{ROWS} .rank-position").all_text_contents()
        assert [int(rank.strip()) for rank in ranks] == [row['rank'] for row in payload['standings'][len(seen):len(seen) + len(visible)]]
        for identifier in visible:
            team = next(row for row in payload['standings'] if row['team_id'] == identifier)
            value = page.locator(f'{ROWS}[data-team-id="{identifier}"] .rank-score').inner_text()
            assert re.sub(r'[\s,]', '', value) == team['score']
            assert '≈' not in value
            if identifier in exact_examples:
                assert value == exact_examples[identifier]
        fit_details(page)
        seen.extend(visible)
        if len(seen) == len(expected):
            break
        page.locator('[data-action="round-next"]').click()
    assert seen == expected
    while row_ids(page) != first:
        page.locator('[data-action="round-prev"]').click()
    assert page.locator("#board-order,[data-action='board-prev'],[data-action='board-next'],[data-action='board-rotate'],[data-action='question-prev'],[data-action='question-next']").count() == 0
    assert page.locator(".score-question,.question-results,[data-question]").count() == 0


def fit_details(page):
    details = page.evaluate("""() => {
      const selectors=['.projector-shell','#board-content','.rank-columns','.rank-list','.rank-table',
        '.rank-table tbody tr','.rank-table th','.rank-table td','#projector-status','#projector-sync'];
      const nodes=[...new Set(selectors.flatMap(selector=>[...document.querySelectorAll(selector)]))];
      const boxes=nodes.filter(node=>node.getClientRects().length&&getComputedStyle(node).visibility!=='hidden').map(node=>{
        const box=node.getBoundingClientRect();
        return {tag:node.tagName,cls:node.className,id:node.id,team:node.dataset.teamId,
          left:box.left,top:box.top,right:box.right,bottom:box.bottom,width:box.width,height:box.height};
      });
      const cells=[...document.querySelectorAll('.rank-score,.rank-position')].map(cell=>{
        const box=cell.getBoundingClientRect(), range=document.createRange();range.selectNodeContents(cell);
        const text=range.getBoundingClientRect();
        return {text:cell.innerText,cls:cell.className,left:box.left,right:box.right,top:box.top,bottom:box.bottom,
          textLeft:text.left,textRight:text.right,textTop:text.top,textBottom:text.bottom,
          clientWidth:cell.clientWidth,scrollWidth:cell.scrollWidth,font:getComputedStyle(cell).fontSize};
      });
      return {viewport:{width:innerWidth,height:innerHeight},scroll:{width:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight},
        boxes,overflow:boxes.filter(box=>box.left < -1||box.top < -1||box.right>innerWidth+1||box.bottom>innerHeight+1),
        numericOverflow:cells.filter(cell=>cell.scrollWidth>cell.clientWidth+1||cell.textLeft<cell.left-1||cell.textRight>cell.right+1||cell.textTop<cell.top-1||cell.textBottom>cell.bottom+1),
        scoreFont:getComputedStyle(document.querySelector('.rank-score')).fontSize,
        hiddenRows:[...document.querySelectorAll('.rank-table tbody tr')].filter(row=>{
          const style=getComputedStyle(row),box=row.getBoundingClientRect();
          return style.display==='none'||style.visibility!=='visible'||Number(style.opacity)===0||box.width<=0||box.height<=0;
        }).map(row=>row.dataset.teamId),
        rows:[...document.querySelectorAll('.rank-table tbody tr')].map(row=>({id:Number(row.dataset.teamId),top:row.getBoundingClientRect().top,left:row.getBoundingClientRect().left}))};
    }""")
    assert details["scroll"]["width"] <= details["viewport"]["width"] + 1, details
    assert details["scroll"]["height"] <= details["viewport"]["height"] + 1, details
    assert not details["overflow"], details["overflow"]
    assert not details["numericOverflow"], details["numericOverflow"]
    assert not details["hiddenRows"], details["hiddenRows"]
    width = details["viewport"]["width"]
    minimum = 40 if width >= 3000 else 24 if width >= 1500 else 18
    assert float(details["scoreFont"].removesuffix("px")) >= minimum, details["scoreFont"]
    for previous, current in zip(details["rows"], details["rows"][1:]):
        assert (abs(previous["left"]-current["left"]) <= 1 and current["top"] > previous["top"]) or current["left"] > previous["left"] + 1
    return details


def run_case(browser, url, viewport, report):
    controller = {"payload": synthetic_board(), "offline": False, "requests": 0}
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    page.clock.install()
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))

    def respond(route):
        controller["requests"] += 1
        if controller["offline"]:
            route.abort("failed")
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(projector_payload(controller["payload"])))

    page.route("**/api/projector", respond)
    label = f'{viewport["width"]}x{viewport["height"]}'
    result = {"viewport": label}
    report["cases"].append(result)
    try:
        page.goto(url + "/scoreboard")
        expect(page.locator(".rank-columns")).to_be_visible()
        assert_all_teams(page, controller["payload"])
        result["initial_fit"] = fit_details(page)
        result["teams_visible"] = page.locator(ROWS).count()
        result["columns"] = page.locator(".rank-list").count()
        assert not page.locator(".rank-columns img,.rank-columns script").count()
        assert not page.evaluate("Boolean(window.projectorInjection)")
        assert "Infinity" not in page.locator(".rank-columns").inner_text()
        page.screenshot(path=str(OUT / f"projector-{label}.png"))
        before_positions = result["initial_fit"]["rows"]
        page.clock.run_for(65000)
        assert_all_teams(page, controller["payload"])
        assert fit_details(page)["rows"] == before_positions
        result["no_rotation_after_seconds"] = 65

        changed = deepcopy(controller["payload"])
        next(row for row in changed["standings"] if row["team_id"] == 60)["score"] = "10"
        rank_rows(changed["standings"])
        controller["payload"] = changed
        pump(page, controller)
        assert_all_teams(page, changed)
        assert row_ids(page)[0] == 60
        frozen = deepcopy(changed)
        frozen["frozen"] = True
        controller["payload"] = frozen
        pump(page, controller)
        expect(page.locator("#projector-status")).to_contain_text(re.compile("frozen", re.I))
        frozen_text = page.locator(".rank-columns").inner_text()
        controller["offline"] = True
        pump(page, controller)
        expect(page.locator(".projector-shell")).to_contain_text(re.compile("offline|reconnect|disconnected", re.I))
        assert page.locator(".rank-columns").inner_text() == frozen_text
        expect(page.locator("#projector-status")).to_contain_text(re.compile("frozen", re.I))
        assert_all_teams(page, frozen)
        result["offline_fit"] = fit_details(page)
        page.screenshot(path=str(OUT / f"projector-frozen-offline-{label}.png"))
        controller["offline"] = False
        controller["payload"] = synthetic_board()
        pump(page, controller)
        expect(page.locator("#projector-status")).not_to_contain_text(re.compile("offline|reconnect|disconnected", re.I))
        assert_all_teams(page, controller["payload"])
        assert row_ids(page)[:2] == [1, 3]
        assert not errors, errors
        assert not [request for request in requests if "/api/" in request and not request.endswith(("/api/projector", "/api/registration"))]
        result.update(status="passed", page_errors=errors, polls=controller["requests"])
    except Exception as exc:
        result.update(status="failed", error=str(exc), traceback=traceback.format_exc())
        page.screenshot(path=str(OUT / f"projector-failure-{label}.png"), full_page=True)
        raise
    finally:
        context.close()


def pump(page, controller):
    before = controller["requests"]
    page.clock.run_for(2200)
    for _ in range(30):
        if controller["requests"] > before:
            page.wait_for_timeout(50)
            return
        page.wait_for_timeout(50)
    raise AssertionError("The scoreboard did not poll during the expected refresh interval")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"description": "Typical scores for all teams in rank order: all at once at Full HD/4K, manual pages permitted on smaller screens; extreme exact-score cases are in projector_rank_first_check.py; no application database opened", "cases": []}
    server = ThreadingHTTPServer(("127.0.0.1", 0), StaticHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                for width, height in ((1280, 720), (1920, 1080), (3840, 2160)):
                    run_case(browser, f"http://127.0.0.1:{server.server_port}", {"width": width, "height": height}, report)
                report["status"] = "passed"
            finally:
                browser.close()
    except Exception:
        report["status"] = "failed"
        raise
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        (OUT / "projector-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")
    print(json.dumps({"status": report["status"], "viewports": [case["viewport"] for case in report["cases"]], "report": str(OUT / "projector-report.json")}))


if __name__ == "__main__":
    main()
