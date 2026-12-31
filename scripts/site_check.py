"""Exercise public and staff navigation without touching an existing contest."""
from playwright.sync_api import expect, sync_playwright

from grader_entry_check import server, sign_in
from projector_check import launch_browser


def check_layout(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.url
    assert page.locator("h1:visible").count() == 1, page.url
    assert page.locator("meta[name=description]").get_attribute("content")
    assert not page.locator("input[placeholder]").count()
    assert not page.locator(".table-wrap, .nav").evaluate_all(
        "els => els.some(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1)"
    )
    assert not page.locator("svg:visible").evaluate_all(
        "els => els.some(el => el.getBoundingClientRect().width > 96)"
    )


def check_menu(page, selector):
    button = page.locator(selector)
    if button.is_visible():
        button.press("Enter")
        expect(button).to_have_attribute("aria-expanded", "true")
        page.keyboard.press("Escape")
        expect(button).to_be_focused()
        expect(button).to_have_attribute("aria-expanded", "false")
        button.click()


def main():
    with server() as (app, url, api), sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(reduced_motion="reduce")
        errors, writes, paths = [], [], set()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: writes.append(req.url) if req.method != "GET" else None)
        page.goto(url)
        expect(page.locator("#practice-verdict")).to_contain_text("ratio 2")
        for value, result in (("10100", "Miss"), ("10080", "ratio 1"), ("13000", "exceeds"), ("", "integers")):
            page.locator("#practice-low").fill(value)
            expect(page.locator("#practice-verdict")).to_contain_text(result)
        for width in (320, 390, 768, 1024, 1440):
            page.set_viewport_size({"width": width, "height": 844})
            for path in ("/", "/register", "/team-results", "/privacy", "/terms", "/unknown"):
                page.goto(url + path)
                check_menu(page, "#contest-menu")
                check_layout(page)
                paths.update(page.locator("a[href^='/']").evaluate_all("els => els.map(el => el.pathname)"))
        for path,selector in [("/docs",".opblock-summary"),("/redoc","#reference .redoc-wrap")]:
            page.goto(url+path)
            expect(page.locator(selector).first).to_be_visible()
            for width in (320,768,1440):
                page.set_viewport_size({"width": width, "height": 844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (path,width)
        assert not writes, writes
        assert all(api.get(path).status_code == 200 for path in paths)
        sign_in(page, url, app.state.admin_code)
        # Only a successful save triggers the optional tactile feedback.
        page.locator(".desk-instructions summary").click()
        expect(page.locator("#stamp-sound")).not_to_be_checked()
        page.evaluate("""() => {
          window.stamps=0;
          const play=AudioBufferSourceNode.prototype.start;
          AudioBufferSourceNode.prototype.start=function(...args) {
            window.stamps++;
            return play.apply(this,args);
          };
        }""")
        page.locator("#stamp-sound").check()
        page.wait_for_function("stampAudio?.state==='running'")
        page.fill("#slip-line", "51 1 1 10 120")
        page.press("#slip-line", "Enter")
        expect(page.locator("#readback")).to_contain_text("Good interval")
        assert page.evaluate("window.stamps") == 1
        assert page.locator(".saved-label").evaluate("el=>el.getAnimations({subtree:true}).length") == 0
        page.locator("#stamp-sound").uncheck()
        for width in (320, 768, 1025, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            titles = set()
            for slug in ("grade", "queue", "log", "board", "audit", "setup"):
                check_menu(page, "#menu-toggle")
                page.locator(f'.nav [data-view="{slug}"]').click()
                expect(page.locator(f'.nav [data-view="{slug}"]')).to_have_attribute("aria-current","page")
                if slug == "audit":
                    expect(page.locator(".audit-cell").first).to_be_visible()
                if slug == "setup":
                    expect(page.locator("#answer-1")).to_be_visible()
                titles.add(page.title())
                check_layout(page)
            assert len(titles) == 6
        assert not errors, errors
        browser.close()
        print("Public links, practice interval, keyboard navigation and all staff layouts passed.")


if __name__ == "__main__":
    main()
