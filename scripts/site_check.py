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


def check_ticks(page, endpoint):
    ticks = page.locator(".ruler-ticks span:visible")
    expect(ticks.first).to_have_text("0")
    expect(ticks.last).to_have_text(endpoint)
    assert ticks.evaluate_all("""labels => {
        let right = 0;
        return labels.every(label => {
            const text = document.createRange();
            text.selectNodeContents(label);
            const box = text.getBoundingClientRect();
            const fits = text.getClientRects().length === 1 && box.left >= right && box.right <= innerWidth;
            right = box.right;
            return fits;
        });
    }"""), (page.viewport_size, ticks.all_text_contents())


def drag_thumb(page, side, fraction):
    # The ranges overlap. Start on the real handle, including its vertical offset
    # when the interval is too narrow to fit both handles on the same line.
    slider = page.locator(f"#drag-{side}")
    slider.scroll_into_view_if_needed()
    axis = page.locator(".practice-axis").bounding_box()
    box = slider.bounding_box()
    position = slider.evaluate("el => (el.valueAsNumber - el.min) / (el.max - el.min)")
    y = box["y"] + box["height"] / 2
    page.mouse.move(axis["x"] + position * axis["width"], y)
    page.mouse.down()
    page.mouse.move(axis["x"] + fraction * axis["width"], y, steps=8)
    page.mouse.up()
    end = slider.evaluate("el => (el.valueAsNumber - el.min) / (el.max - el.min)")
    assert abs(end - fraction) * axis["width"] <= 2, (side, end, fraction)
    expect(page.locator(f"#practice-{side}")).to_have_value(slider.input_value())


def check_ruler(page):
    page.evaluate("document.fonts.ready")
    check_ticks(page, "16,000")
    low, high = page.locator("#drag-low"), page.locator("#drag-high")
    drag_thumb(page, "low", .25)
    expect(high).to_have_value("12000")
    low_value = low.input_value()
    drag_thumb(page, "high", .55)
    expect(low).to_have_value(low_value)
    expect(page.locator("#practice-verdict")).to_have_text("Miss")

    page.locator("#practice-high").fill("10080")
    page.locator("#practice-low").fill("10080")
    expect(low).to_have_value("10080")
    expect(high).to_have_value("10080")
    expect(page.locator("#practice-verdict")).to_contain_text("ratio 1")
    low.press("ArrowLeft")
    high.press("ArrowRight")
    expect(page.locator("#practice-low")).to_have_value("10079")
    expect(page.locator("#practice-high")).to_have_value("10081")
    drag_thumb(page, "low", .35)
    expect(high).to_have_value("10081")
    page.locator("#practice-high").fill("999999")
    expect(high).to_have_value("999999")
    check_ticks(page, "1,000,000")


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
                if path == "/":
                    check_ruler(page)
                if path == "/unknown":
                    page.evaluate("document.fonts.ready")
                    assert page.locator(".missing-number").evaluate("""box => {
                        const code = document.createRange();
                        code.selectNodeContents(box.querySelector('span'));
                        return code.getClientRects().length === 1 && box.scrollWidth <= box.clientWidth;
                    }"""), width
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
