"""Rehearse draft protection, exact search and setup on a disposable local desk."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from grader_entry_check import expect_fields, fields, mode, server, sign_in
from projector_check import launch_browser


def seed_desk(api):
    # The synthetic workbook has teams 1 and 11, questions 1 and 11, and a full roster.
    sample = Path(__file__).resolve().parents[1] / "samples" / "demo-contest.xlsx"
    result = api.post("/api/import", files={"file": (sample.name, sample.read_bytes())})
    result.raise_for_status()
    api.headers["X-Contest-ID"] = result.json()["contest_id"]
    for line in ("1 1 1 50 150", "11 11 11 1000 1500", "1 2 2 175 235", "2 1 1 95 115"):
        api.post("/api/slips", json={"line": line}).raise_for_status()


def navigate(page, view):
    menu = page.locator("#menu-toggle")
    if menu.is_visible():
        menu.click()
    link = page.locator(f'.nav [data-view="{view}"]')
    link.click()
    expect(link).to_have_attribute("aria-current", "page")


def choose_team(page, team, *, confirm=None):
    prompts = []

    def respond(dialog):
        prompts.append((dialog.type, dialog.message))
        if confirm:
            dialog.accept()
        else:
            dialog.dismiss()

    page.on("dialog", respond)
    try:
        page.locator("#team-search").fill(str(team))
        page.locator('[data-action="choose-team"]').click()
    finally:
        page.remove_listener("dialog", respond)
    if confirm is None:
        assert not prompts, prompts
    else:
        assert len(prompts) == 1 and prompts[0][0] == "confirm", prompts
        assert f"Team {team}" in prompts[0][1], prompts


def check_drafts(page):
    line = page.locator("#slip-line")
    draft = "1 3 2 100 3k"
    line.fill(draft)
    choose_team(page, 1)
    expect(line).to_have_value(draft)
    choose_team(page, 11, confirm=False)
    expect(line).to_have_value(draft)
    expect(line).to_be_focused()
    choose_team(page, 11, confirm=True)
    expect(line).to_have_value("11 ")

    mode(page, "fields")
    partial = ("11", "12", "", "3.5 B", "")
    fields(page, partial)
    choose_team(page, 11)
    expect_fields(page, partial)
    choose_team(page, 1, confirm=False)
    expect_fields(page, partial)
    choose_team(page, 1, confirm=True)
    expect_fields(page, ("1", "", "", "", ""))


def check_search(page):
    navigate(page, "log")
    for query in ("1", " Team 1 "):
        page.locator("#log-search").fill(query)
        expect(page.locator("#log-table .table-team small")).to_have_text(["Team 1", "Team 1"])
    for query, label in (("Q1", "Question"), ("Slip 1", "Slip")):
        page.locator("#log-search").fill(query)
        value = "Q1" if label == "Question" else "1"
        expect(page.locator(f'#log-table td[data-label="{label}"]')).to_have_text([value, value])

    navigate(page, "audit")
    teams = page.locator("#audit-content .audit-team")
    expect(teams).to_have_count(60)
    for query, team in (("1", 1), ("Team 11", 11), (" Team 1 ", 1)):
        page.locator("#audit-search").fill(query)
        expect(teams).to_have_count(1)
        expect(teams.locator("h2 small")).to_contain_text(f"Team {team} ·")

    navigate(page, "queue")
    page.locator('#queue-filter [data-status="all"]').click()
    rows = page.locator("#queue-table tbody tr")
    expect(rows).to_have_count(4)
    for query in ("1", "Team 1", "Q1", "Slip 1"):
        page.locator("#queue-search").fill(query)
        expect(rows).to_have_count(2)
        expect(page.locator("#queue-table")).not_to_contain_text("Team 11")


def check_setup(page):
    page.set_viewport_size({"width": 320, "height": 768})
    navigate(page, "setup")
    expect(page.locator("#self-registration-status")).to_have_text("Full")
    expect(page.locator('[data-action="registration-toggle"]')).to_be_disabled()
    expect(page.locator("#registration-sharing")).to_be_hidden()
    page.locator("#setup-jump").select_option(label="Round clock")
    page.locator('#setup-jump-form button[type="submit"]').press("Enter")
    clock = page.get_by_role("heading", name="Round clock", exact=True)
    expect(clock).to_be_focused()
    expect(clock).to_be_in_viewport()
    page.locator("#contest-name").fill("Unsaved practice rules")
    page.locator("#base-score").fill("25")
    navigate(page, "grade")
    navigate(page, "setup")
    expect(page.locator("#contest-name")).to_have_value("Unsaved practice rules")
    expect(page.locator("#base-score")).to_have_value("25")
    expect(page.locator("#rules-status")).to_contain_text("Unsaved")
    expect(page.locator("#rules-revert")).to_be_visible()


def main():
    with server() as (app, url, api), sync_playwright() as playwright:
        seed_desk(api)
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        page.set_default_timeout(15000)
        expect.set_options(timeout=15000)
        errors, writes = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        sign_in(page, url, app.state.admin_code)
        page.on("request", lambda req: writes.append(req.url) if req.method != "GET" else None)
        check_drafts(page)
        check_search(page)
        check_setup(page)
        assert not errors, errors
        assert not writes, writes
        browser.close()
    print("Desk drafts, exact searches, full registration and mobile setup passed.")


if __name__ == "__main__":
    main()
