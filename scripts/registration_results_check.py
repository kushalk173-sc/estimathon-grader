"""Check the public trip from team registration to live results on a disposable contest."""

from playwright.sync_api import expect, sync_playwright

from grader_entry_check import server
from projector_check import launch_browser
from public_registration_check import set_open


def check_widths(page):
    for width in (320, 390, 720, 768, 1440):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (page.url, width)


def main():
    with server() as (_, url, api), sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={"width": 390, "height": 460}, reduced_motion="reduce")
        lookups, errors = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: lookups.append(req.url) if "/api/team-results" in req.url else None)
        set_open(api, True)
        page.goto(url + "/register")
        field = page.locator("#team-name")
        field.fill("Entry Team 51")
        field.press("Enter")
        expect(page.locator("#registration-error")).to_contain_text("already")
        expect(field).to_be_focused()
        expect(field).to_have_attribute("aria-invalid", "true")
        field.fill("Paper & Ink")
        field.press("Enter")
        expect(page.locator("#team-number")).to_have_text("Team 1")
        expect(page.locator("#receipt-results")).to_have_attribute("href", "/team-results?team_id=1")
        check_widths(page)
        page.locator("#receipt-results").click()
        expect(page.locator("#result-team")).to_contain_text("Paper & Ink")
        check_widths(page)

        page.goto(url + "/team-results")
        number = page.locator("#team-results-number")
        number.fill("1e2")
        number.press("Enter")
        expect(number).to_be_focused()
        expect(number).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#lookup-error")).to_contain_text("digits")
        assert all(path.endswith("?team_id=1") for path in lookups), lookups
        number.fill("450")
        number.press("Enter")
        expect(page.locator("#lookup-error")).to_contain_text("Team not found")
        number.fill("51")
        page.set_viewport_size({"width": 390, "height": 460})
        number.press("Enter")
        expect(page.locator("#result-team")).to_be_focused()
        expect(page.locator("#result-team")).to_contain_text("Team 51")
        expect(page.locator("#team-results-status")).to_contain_text("Live")
        number.fill("52")
        expect(page.locator("#team-results-content")).to_be_empty()
        page.route("**/api/team-results*", lambda route: route.abort("failed"))
        number.press("Enter")
        expect(page.locator("#team-results-status")).to_contain_text("Offline")
        expect(page.locator("#team-results-content")).to_be_empty()
        page.unroute("**/api/team-results*")
        expect(page.locator("#result-team")).to_contain_text("Team 52", timeout=7000)
        expect(page.locator("#team-results-status")).to_contain_text("Live")
        assert not errors, errors
        browser.close()
        print("Registration, lookup, keyboard focus, responsive widths and offline recovery passed.")


if __name__ == "__main__":
    main()
