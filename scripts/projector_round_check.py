"""Browser checks for the round question grid and shared clock.

Synthetic public responses are served by a static-only server. No application
database is opened by these layout, timer, privacy, and failure checks.
"""
from __future__ import annotations

from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
import re
import threading
import traceback

from playwright.sync_api import expect, sync_playwright

from projector_check import OUT, StaticHandler, HUGE_SCORE, projector_payload, rank_rows, synthetic_board, pump, launch_browser


ROWS = ".round-table tbody tr[data-team-id]"


def round_payload(*, team_count=60, extreme=False):
    board = synthetic_board(team_count=team_count, extreme=extreme)
    for team in board["standings"]:
        for cell in team["question_results"]:
            if cell["question"] == 2:
                cell.update(status="good", ratio="0")
            elif cell["question"] == 3:
                cell.update(status="miss", ratio=None)
            elif cell["question"] == 4:
                cell.update(status="blank", ratio=None)
        if team["team_id"] == 1:
            team["question_results"][0]["ratio"] = HUGE_SCORE
    return projector_payload(board, mode="round", phase="ready", remaining=1800,
                             pending=[{"team_id": 1, "count": 2}, {"team_id": 14, "count": 1}])


def visible_ids(page):
    return page.locator(ROWS).evaluate_all("rows=>rows.map(row=>Number(row.dataset.teamId))")


def ranked_ids(payload):
    return [team["team_id"] for team in sorted(payload["board"]["standings"],
            key=lambda team: (team["rank"], team["team_id"]))]


def fit_details(page):
    details = page.evaluate("""() => {
      const selectors=['.projector-shell','#board-content','.round-columns','.round-list',
        '.round-table','.round-table tr','.round-table th','.round-table td',
        '#projector-clock','#projector-phase','#projector-status','#round-page-label'];
      const visible=node=>node.getClientRects().length&&getComputedStyle(node).visibility!=='hidden';
      const boxes=[...new Set(selectors.flatMap(selector=>[...document.querySelectorAll(selector)]))]
        .filter(visible).map(node=>{const b=node.getBoundingClientRect();
          return {tag:node.tagName,cls:node.className,id:node.id,team:node.dataset.teamId,
            left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height};});
      const cells=[...document.querySelectorAll('.round-table td[data-question],.round-total,.round-rank,.round-graded,.round-pending')]
        .filter(visible).map(node=>{const b=node.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(node);
          const t=range.getBoundingClientRect();return {text:node.innerText,cls:node.className,
            left:b.left,right:b.right,top:b.top,bottom:b.bottom,textLeft:t.left,textRight:t.right,textTop:t.top,textBottom:t.bottom,
            font:getComputedStyle(node).fontSize,clientWidth:node.clientWidth,scrollWidth:node.scrollWidth};});
      return {viewport:{width:innerWidth,height:innerHeight},
        scroll:{width:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight},
        rows:document.querySelectorAll('.round-table tbody tr[data-team-id]').length,
        font:getComputedStyle(document.querySelector('.round-table td[data-question]')).fontSize,
        overflow:boxes.filter(b=>b.left < -1||b.top < -1||b.right>innerWidth+1||b.bottom>innerHeight+1),
        numericOverflow:cells.filter(c=>c.scrollWidth>c.clientWidth+1||c.textLeft<c.left-1||c.textRight>c.right+1||c.textTop<c.top-1||c.textBottom>c.bottom+1)};
    }""")
    assert details["scroll"]["width"] <= details["viewport"]["width"] + 1, details
    assert details["scroll"]["height"] <= details["viewport"]["height"] + 1, details
    assert not details["overflow"], details["overflow"]
    assert not details["numericOverflow"], details["numericOverflow"]
    minimum = 25 if details["viewport"]["width"] >= 3000 else 14
    assert float(details["font"].removesuffix("px")) >= minimum, details
    return details


def check_question_states(page, payload):
    questions = page.locator(ROWS).first.locator('td[data-question]').evaluate_all(
        'nodes=>nodes.map(n=>Number(n.dataset.question))')
    assert questions == list(range(questions[0], questions[-1] + 1))
    for identifier in visible_ids(page):
        row = page.locator(f'{ROWS}[data-team-id="{identifier}"]')
        cells = row.locator("td[data-question]")
        assert cells.evaluate_all("nodes=>nodes.map(n=>Number(n.dataset.question))") == questions
        for question, text, status in ((2, '0', 'good'), (3, 'X', 'miss'), (4, '—', 'blank')):
            if question in questions:
                expect(row.locator(f'[data-question="{question}"]')).to_have_text(text)
                expect(row.locator(f'[data-question="{question}"]')).to_have_class(re.compile('round-' + status))
        expected = next(t for t in payload["board"]["standings"] if t["team_id"] == identifier)
        assert row.locator(".round-rank").inner_text().strip() == str(expected["rank"])
        graded = row.locator(".round-graded").inner_text().replace(" ", "")
        assert graded == f'{expected["slips_used"]}/18', graded
        exact = re.sub(r"[\s,]", "", row.locator(".round-total").inner_text())
        assert exact == expected["score"], (identifier, exact, expected["score"])
        assert "≈" not in row.locator(".round-total").inner_text()
    headings = page.locator(".round-table thead").first.locator("th").all_text_contents()
    headings = [re.sub(r"\s+", " ", heading).strip() for heading in headings]
    assert headings[:2] == ["Rank", "Team # / Name"], headings
    assert headings[2:-2] == [f"Q{q}" for q in questions], headings
    assert headings[-2] == "Total", headings
    assert headings[-1].replace(" ", "").lower() == "slipsgraded", headings
    assert len(headings) == len(questions) + 4, headings
    assert page.locator(".round-pending").count() == 0
    clock = page.locator("#projector-clock").bounding_box()
    grid = page.locator(".round-columns").bounding_box()
    assert clock["y"] + clock["height"] <= grid["y"]
    body = page.locator("body").inner_text()
    assert not re.search(r"\bFree\b|\bRailway\b|\btrial\b", body, re.I), body
    assert re.search("graded", body, re.I)
    assert not re.search(r"slips? left|submissions? left", body, re.I)
    assert page.locator("#presentation-controls,[data-action='presentation'],#round-duration").count() == 0
    assert not page.locator(".round-columns img,.round-columns script").count()
    assert not page.evaluate("Boolean(window.projectorInjection)")
    assert "Infinity" not in body
    if 1 in visible_ids(page) and 1 in questions:
        cell = page.locator(f'{ROWS}[data-team-id="1"] [data-question="1"]')
        assert "≈" in cell.inner_text()
        titles = [cell.get_attribute("title") or ""] + cell.locator("[title]").evaluate_all("nodes=>nodes.map(n=>n.title)")
        assert HUGE_SCORE in " ".join(titles)


def check_all_question_pages(page, payload, width):
    def visible_questions():
        return page.locator(ROWS).first.locator('td[data-question]').evaluate_all(
            'nodes=>nodes.map(n=>Number(n.dataset.question))')
    first = visible_questions()
    if width >= 1920:
        assert first == list(range(1, 14)), first
    seen = []
    for _ in range(13):
        questions = visible_questions()
        assert questions == list(range(len(seen) + 1, len(seen) + len(questions) + 1)), questions
        seen.extend(questions)
        check_question_states(page, payload)
        fit_details(page)
        if len(seen) == 13:
            break
        page.locator('[data-action="round-question-next"]').click()
    assert seen == list(range(1, 14)), seen
    while visible_questions() != first:
        page.locator('[data-action="round-question-prev"]').click()


def check_all_team_pages(page, payload, width):
    seen = []
    first = visible_ids(page)
    expected = ranked_ids(payload)
    assert first == expected[:len(first)]
    if width >= 1920:
        assert first == expected, first
    for _ in range(20):
        ids = visible_ids(page)
        assert ids == expected[len(seen):len(seen) + len(ids)]
        assert not set(seen).intersection(ids), (seen, ids)
        seen.extend(ids)
        check_all_question_pages(page, payload, width)
        if len(seen) == len(expected):
            break
        button = page.locator('[data-action="round-next"]')
        expect(button).to_be_visible()
        expect(button).to_be_enabled()
        button.click()
    assert seen == expected, seen
    while visible_ids(page) != first:
        page.locator('[data-action="round-prev"]').click()
    return {"all_teams_reachable": len(seen), "visible_together": len(first)}


def run_case(browser, url, viewport, report):
    controller = {"payload": round_payload(), "offline": False, "requests": 0}
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    # Deliberately wrong laptop wall clock: the server's remaining time must win.
    page.clock.install(time=2_208_988_800_000)
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))

    def respond(route):
        controller["requests"] += 1
        if controller["offline"]:
            route.abort("failed")
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(controller["payload"]))

    page.route("**/api/projector", respond)
    label = f'{viewport["width"]}x{viewport["height"]}'
    result = {"viewport": label}
    report["cases"].append(result)
    try:
        page.goto(url + "/scoreboard")
        expect(page.locator(".round-columns")).to_be_visible()
        expect(page.locator("#projector-clock")).to_have_text("30:00")
        expect(page.locator("#projector-subtitle")).to_contain_text("Rank order")
        for identifier in (1, 3):
            expect(page.locator(f'{ROWS}[data-team-id="{identifier}"] .round-rank')).to_have_text("1")
        result["initial_fit"] = fit_details(page)
        result.update(check_all_team_pages(page, controller["payload"], viewport["width"]))
        page.screenshot(path=str(OUT / f"projector-round-{label}.png"))
        original_ids = visible_ids(page)
        page.clock.run_for(65000)
        assert visible_ids(page) == original_ids
        result["no_rotation_after_seconds"] = 65

        # A new leader must move to the first row on the next update.
        board = controller["payload"]["board"]
        next(row for row in board["standings"] if row["team_id"] == 60)["score"] = "10"
        rank_rows(board["standings"])
        pump(page, controller)
        assert visible_ids(page) == ranked_ids(controller["payload"])[:len(original_ids)]
        assert visible_ids(page)[0] == 60
        assert visible_ids(page) != original_ids
        original_ids = visible_ids(page)
        result["live_rank_reordering"] = True
        result["ties_preserve_shared_rank"] = True
        check_all_team_pages(page, controller["payload"], viewport["width"])

        display = controller["payload"]["display"]
        display.update(phase="running", remaining_seconds=125, version=2, ends_at="2026-11-30T12:02:05+00:00")
        pump(page, controller)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?2:0[345]"))
        # Changing Date.now cannot jump a running countdown.
        before_jump = page.locator("#projector-clock").inner_text()
        page.clock.set_system_time(2_524_608_000_000)
        assert page.locator("#projector-clock").inner_text() == before_jump
        display.update(remaining_seconds=122, ends_at="2026-11-30T12:02:02+00:00")
        pump(page, controller)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?2:0[012]"))
        display.update(phase="paused", remaining_seconds=57, version=3, ends_at=None)
        pump(page, controller)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?0:57"))
        expect(page.locator("#projector-phase")).to_contain_text(re.compile("paused", re.I))
        page.clock.run_for(61000)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?0:57"))
        display.update(phase="running", remaining_seconds=3, version=4, ends_at="2026-11-30T12:00:03+00:00")
        pump(page, controller)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?0:0[123]"))
        display.update(phase="finalising", remaining_seconds=0, ends_at=None)
        pump(page, controller)
        expect(page.locator("#projector-clock")).to_have_text(re.compile(r"0?0:00"))
        expect(page.locator("#projector-phase")).to_contain_text(re.compile("finalis|time|grading", re.I))
        assert visible_ids(page) == original_ids

        frozen = deepcopy(controller["payload"])
        frozen["board"]["frozen"] = True
        frozen["pending"] = None
        controller["payload"] = frozen
        pump(page, controller)
        expect(page.locator("#projector-status")).to_contain_text(re.compile("frozen", re.I))
        frozen_text = page.locator(".round-columns").inner_text()
        controller["offline"] = True
        pump(page, controller)
        expect(page.locator(".projector-shell")).to_contain_text(re.compile("offline|reconnect|disconnected", re.I))
        assert page.locator(".round-columns").inner_text() == frozen_text
        assert visible_ids(page) == original_ids
        result["offline_fit"] = fit_details(page)
        page.screenshot(path=str(OUT / f"projector-round-frozen-offline-{label}.png"))
        controller["offline"] = False
        controller["payload"] = round_payload()
        pump(page, controller)
        expect(page.locator("#projector-status")).not_to_contain_text(re.compile("offline|reconnect|disconnected", re.I))
        expect(page.locator("#projector-clock")).to_have_text("30:00")
        assert visible_ids(page) == ranked_ids(controller["payload"])[:len(original_ids)]
        assert not errors, errors
        assert not [request for request in requests if "/api/" in request and not request.endswith(("/api/projector", "/api/registration"))]
        result.update(status="passed", page_errors=errors, polls=controller["requests"],
                      server_clock_ignores_laptop_time=True, pause_preserves_remaining=True,
                      deadline_keeps_question_feedback=True, rank_order=True)
    except Exception as exc:
        result.update(status="failed", error=str(exc), traceback=traceback.format_exc())
        page.screenshot(path=str(OUT / f"projector-round-failure-{label}.png"), full_page=True)
        raise
    finally:
        context.close()


def check_small_screen(browser, url, width, height, count, report):
    """A clipped grid can pass a document-only overflow check. Inspect the cells too."""
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    page.clock.install()
    controller = {"payload": round_payload(team_count=count), "requests": 0}

    def respond(route):
        controller["requests"] += 1
        route.fulfill(json=controller["payload"])

    page.route("**/api/projector", respond)
    result = {"viewport": f"{width}x{height}", "teams": count}
    report["cases"].append(result)
    try:
        page.goto(url + "/scoreboard")
        expect(page.locator(".round-table")).to_be_visible()
        result["initial_fit"] = fit_details(page)
        team = page.locator(".board-team-link").first
        expect(team).to_have_attribute("href", "/team-results?team_id=1")
        expect(team).to_have_attribute("rel", "noopener")
        team.focus()
        page.evaluate("""() => {
          window.firstTeam = document.querySelector('.board-team-link');
          window.clockChanges = 0;
          new MutationObserver(() => window.clockChanges++)
            .observe(document.querySelector('#projector-clock'), {childList: true});
        }""")
        pump(page, controller)
        expect(team).to_be_focused()
        assert page.evaluate("window.firstTeam.isConnected && !window.clockChanges")
        assert page.locator(".round-question").first.bounding_box()["width"] >= 20
        assert page.locator(".round-graded").first.bounding_box()["width"] >= 40
        if width <= 390:
            page.locator("#skip-scores").press("Enter")
            expect(page.locator("#projector-round-footer button").first).to_be_focused()
            next_question = page.get_by_role("button", name="Next questions")
            first_label = page.locator("#round-question-label").inner_text()
            next_question.press("Enter")
            expect(page.locator("#round-question-label")).not_to_have_text(first_label)
            expect(page.locator("#board-range")).to_contain_text(page.locator("#round-question-label").inner_text())
            pump(page, controller)
            expect(next_question).to_be_focused()
            page.keyboard.press("Shift+ArrowLeft")
            expect(page.locator("#round-question-label")).to_have_text(first_label)
        summary = page.locator(".projector-menu summary")
        summary.press("Enter")
        expect(page.get_by_role("link", name="Privacy")).to_be_visible()
        page.keyboard.press("Escape")
        expect(summary).to_be_focused()
        expect(page.get_by_role("link", name="Privacy")).to_be_hidden()
        if count > 30 and width <= 390:
            controller["payload"]["display"].update(mode="final", phase="final")
            pump(page, controller)
            expect(page.locator(".rank-table")).to_be_visible()
            first = page.locator(".rank-table tbody tr").first.get_attribute("data-team-id")
            page.keyboard.press("ArrowRight")
            expect(page.locator(".rank-table tbody tr").first).not_to_have_attribute("data-team-id", first)
        result["status"] = "passed"
    finally:
        context.close()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report = {"description": "Rank-first question feedback, exact total scores, shared clock and graded counts; synthetic public responses only", "cases": []}
    server = ThreadingHTTPServer(("127.0.0.1", 0), StaticHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                for width, height in ((1280, 720), (1920, 1080), (3840, 2160)):
                    run_case(browser, f"http://127.0.0.1:{server.server_port}", {"width": width, "height": height}, report)
                for width, height, count in ((320, 568, 5), (390, 844, 60), (768, 1024, 60)):
                    check_small_screen(browser, f"http://127.0.0.1:{server.server_port}", width, height, count, report)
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
        (OUT / "projector-round-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")
    print(json.dumps({"status": report["status"], "viewports": [case["viewport"] for case in report["cases"]], "report": str(OUT / "projector-round-report.json")}))


if __name__ == "__main__":
    main()
