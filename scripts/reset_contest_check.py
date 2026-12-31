"""Exercise the full admin reset against a disposable local contest only."""
from pathlib import Path
from contextlib import closing
import json
import sqlite3
import sys
import traceback

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grader_entry_check import server, sign_in
from projector_check import launch_browser

OUT = ROOT / 'test-results'


def main():
    errors, reset_requests = [], []
    report = {}
    with server() as (application, url, api), sync_playwright() as playwright:
        assert api.post('/api/slips', json={'line': '51 1 1 50 150'}).status_code == 201
        before = api.get('/api/state').json()
        browser = launch_browser(playwright)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: reset_requests.append(request)
                if request.url.endswith('/api/reset') else None)
        sign_in(page, url, application.state.admin_code, 'Reset test organizer')
        page.locator('#slip-line').fill('51 2 2 1000 5000')
        page.locator('.nav [data-view="setup"]').click()
        button = page.locator('.page-heading [data-action="reset"]')
        expect(button).to_be_visible()
        for width in (320, 390, 768, 1440):
            page.set_viewport_size({'width': width, 'height': 1000})
            expect(button).to_be_in_viewport()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            button.click()
            expect(page.get_by_role('dialog')).to_be_visible()
            expect(page.locator('#reset-contest-form')).to_contain_text('Remove 10 teams, 3 answers, and 1 saved grade.')
            submit = page.locator('#reset-contest-form button[type="submit"]')
            expect(submit).to_be_disabled()
            page.locator('#reset-contest-confirm').fill('reset contest')
            expect(submit).to_be_disabled()
            page.locator('#reset-contest-confirm').fill('RESET CONTEST')
            expect(submit).to_be_enabled()
            assert page.evaluate('document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth + 1')
            if width in (390, 1440):
                page.locator('dialog').screenshot(path=str(OUT / f'reset-contest-{width}.png'))
            page.get_by_role('button', name='Cancel', exact=True).click()
            expect(page.get_by_role('dialog')).not_to_be_visible()
        assert not reset_requests
        assert api.get('/api/state').json() == before
        report['cancel_wrong_confirmation_and_responsive_layout'] = True

        page.route('**/api/reset', lambda route: route.fulfill(
            status=503, content_type='application/json',
            body=json.dumps({'detail': 'The safety backup could not be saved. No contest data was cleared.'})))
        button.click()
        page.locator('#reset-contest-confirm').fill('RESET CONTEST')
        page.locator('#reset-contest-form button[type="submit"]').click()
        expect(page.locator('#reset-contest-error')).to_contain_text('No contest data was cleared')
        assert api.get('/api/state').json() == before
        expect(page.locator('#reset-contest-form button[type="submit"]')).to_be_enabled()
        page.unroute('**/api/reset')
        report['backup_error_keeps_data_and_dialog'] = True

        opened_contest = page.locator('#reset-contest-form').get_attribute('data-contest-id')
        with page.expect_response(lambda response: response.url.endswith('/api/reset')) as saved:
            page.locator('#reset-contest-form button[type="submit"]').click()
        assert saved.value.status == 200
        result = saved.value.json()
        assert result['backup_file'] and Path(result['backup_file']).is_file()
        with closing(sqlite3.connect(result['backup_file'])) as conn:
            assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert conn.execute('SELECT COUNT(*) FROM teams').fetchone()[0] == 10
            assert conn.execute('SELECT COUNT(*) FROM questions').fetchone()[0] == 3
            assert conn.execute('SELECT COUNT(*) FROM slips').fetchone()[0] == 1
        assert reset_requests[-1].headers['x-contest-id'] == opened_contest
        expect(page.get_by_role('dialog')).not_to_be_visible()
        expect(page.locator('#toast')).to_contain_text('Ready to import new teams and an answer key')
        after = api.get('/api/state').json()
        assert not after['teams'] and not after['questions'] and not after['slips']
        assert after['contest_id'] != before['contest_id']
        expect(page.locator('#workbook-file')).to_be_enabled()
        page.locator('[data-view="grade"]').click()
        expect(page.locator('#slip-line')).to_have_value('')
        expect(page.locator('#slip-line')).to_be_disabled()
        report['full_reset_clears_contest_and_draft'] = True
        report['backup_contains_previous_teams_answers_and_grades'] = True

        api.headers['X-Contest-ID'] = after['contest_id']
        page.locator('.nav [data-view="setup"]').click()
        page.locator('.page-heading [data-action="reset"]').click()
        assert api.post('/api/reset', json={'confirm': 'RESET CONTEST'}).status_code == 200
        expect(page.get_by_role('dialog')).not_to_be_visible(timeout=10000)
        report['changed_contest_closes_old_confirmation'] = True

        grader = browser.new_context()
        grader_page = grader.new_page()
        grader_page.on('pageerror', lambda error: errors.append(str(error)))
        sign_in(grader_page, url, application.state.grader_code, 'Reset test grader')
        expect(grader_page.locator('[data-action="reset"]')).to_have_count(0)
        grader_page.goto(url + '/#setup')
        expect(grader_page.locator('[data-action="reset"]')).to_have_count(0)
        report['organizer_only'] = True
        grader.close()
        context.close()
        browser.close()
    assert not errors, errors
    report.update(status='passed', browser_errors=errors, live_data_touched=False)
    (OUT / 'reset-contest-browser-report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
