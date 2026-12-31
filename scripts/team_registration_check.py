"""Name-only registration and recovery checks on disposable local contests."""
from pathlib import Path
import json
import re
import sys
import traceback
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grader_entry_check import server, sign_in
from projector_check import launch_browser

OUT = ROOT / 'test-results'


def current(api):
    response = api.get('/api/state')
    response.raise_for_status()
    return response.json()


def add_at_other_desk(api, name):
    response = api.post('/api/teams', json={'name': name},
                        headers={'Idempotency-Key': uuid4().hex})
    assert response.status_code == 201, response.text
    return response.json()['team']


def expect_registered(page, number, name):
    expect(page.locator('#team-add-result')).to_contain_text(f'Team {number}')
    expect(page.locator('#team-add-result')).to_contain_text(name)
    expect(page.locator('#team-roster-list')).to_contain_text(name)
    expect(page.locator('#pending-notice')).to_be_hidden()


def signup(page, name, number):
    page.locator('#new-team-name').fill(name)
    page.locator('#new-team-name').press('Enter')
    expect_registered(page, number, name.strip())


def main():
    OUT.mkdir(exist_ok=True)
    errors, registrations = [], []
    report = {}
    with server() as (application, url, api), sync_playwright() as playwright:
        browser = launch_browser(playwright)
        contexts = []
        try:
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            contexts.append(context)
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('request', lambda request: registrations.append(request)
                    if request.url.endswith('/api/teams') else None)
            sign_in(page, url, application.state.admin_code, 'Registration organizer')
            page.locator('.nav [data-view="setup"]').click()
            form = page.locator('#add-team-form')
            expect(form).to_be_visible()
            expect(form.locator('input:not([type="hidden"])')).to_have_count(1)
            expect(page.locator('#new-team-name')).to_have_attribute('maxlength', '100')
            before = current(api)
            signup(page, "  Quantum π's  ", 1)
            after = current(api)
            assert len(after['teams']) == len(before['teams']) + 1
            assert after['teams'][0] == {'id': 1, 'name': "Quantum π's"}
            assert after['questions'] == before['questions'] and after['slips'] == before['slips']
            expect(page.locator('#new-team-name')).to_have_value('')
            report['name_only_signup_returns_number_and_trims_name'] = True

            # A state refresh without a roster change must leave the print selection alone,
            # including apostrophes whose HTML serialization differs from their text.
            page.locator('#print-team').select_option('1')
            page.locator('#print-team').evaluate("""select=>{
                window.registrationPrintOption=select.selectedOptions[0];
                window.registrationPrintMutations=[];
                window.registrationPrintObserver=new MutationObserver(records=>window.registrationPrintMutations.push(...records));
                window.registrationPrintObserver.observe(select,{childList:true,subtree:true});
            }""")
            response = api.put('/api/settings', json={'contest_name': 'Unchanged-roster polling check'},
                               headers={'Idempotency-Key': uuid4().hex})
            assert response.status_code == 200, response.text
            expect(page.locator('#contest-label')).to_have_text('Unchanged-roster polling check', timeout=15000)
            expect(page.locator('#print-team')).to_have_value('1')
            assert page.locator('#print-team').evaluate("""select=>{
                const stable=select.selectedOptions[0]===window.registrationPrintOption &&
                    window.registrationPrintMutations.length===0;
                window.registrationPrintObserver.disconnect();
                return stable;
            }""")
            expect(page.locator('#print-team option[value="1"]')).to_have_text("1 · Quantum π's")
            report['apostrophe_names_do_not_rebuild_unchanged_print_options'] = True

            hostile = '<img src=x onerror="window.teamInjected=true"> Δ'
            signup(page, hostile, 2)
            assert page.evaluate('window.teamInjected') is None
            expect(page.locator('#team-roster-list img')).to_have_count(0)
            report['unicode_and_literal_names_are_escaped'] = True

            # Duplicate form events must still represent one registration.
            count = len(current(api)['teams'])
            page.locator('#new-team-name').fill('Double submit')
            page.evaluate("const form=document.querySelector('#add-team-form');form.requestSubmit();form.requestSubmit();")
            expect_registered(page, 3, 'Double submit')
            assert len(current(api)['teams']) == count + 1
            assert sum(team['name'] == 'Double submit' for team in current(api)['teams']) == 1
            report['duplicate_submit_creates_one_team'] = True

            # A rejected save is shown next to the team field and preserves its name.
            page.route('**/api/teams', lambda route: route.fulfill(
                status=422, content_type='application/json',
                body=json.dumps({'detail': 'Use a team name of 1 to 100 characters.'})))
            page.locator('#new-team-name').fill('Rejected draft')
            page.locator('#new-team-name').press('Enter')
            expect(page.locator('#team-add-error')).to_contain_text('1 to 100')
            expect(page.locator('#new-team-name')).to_have_value('Rejected draft')
            expect(page.locator('#pending-notice')).to_be_hidden()
            page.unroute('**/api/teams')
            report['validation_error_is_inline_and_keeps_draft'] = True

            # Commit at the host, lose the reply, reload, then retry the same saved request.
            committed = []
            def lose_committed_reply(route):
                response = route.fetch()
                assert response.status == 201
                committed.append(response.json()['team'])
                route.abort('failed')
            page.route('**/api/teams', lose_committed_reply)
            page.locator('#new-team-name').fill('Lost response')
            page.locator('#new-team-name').press('Enter')
            expect(page.locator('#pending-notice')).to_be_visible()
            expect(page.locator('#team-add-error')).to_contain_text(re.compile('unconfirmed|Retry safely', re.I))
            assert committed and committed[0]['id'] == 4
            stored = page.evaluate("JSON.parse(localStorage.getItem('estimathon.pending'))")
            assert stored['kind'] == 'team_add'
            count = len(current(api)['teams'])
            page.unroute('**/api/teams')
            page.reload()
            expect(page.locator('#pending-notice')).to_be_visible()
            expect(page.locator('#new-team-name')).to_have_value('Lost response')
            page.locator('[data-action="retry-pending"]').click()
            expect_registered(page, 4, 'Lost response')
            assert len(current(api)['teams']) == count
            assert sum(team['name'] == 'Lost response' for team in current(api)['teams']) == 1
            assert registrations[-1].headers['idempotency-key'] == stored['key']
            report['lost_reply_reload_retry_returns_same_team'] = True

            # A second organizer's registration must not rebuild active inputs.
            grader_context = browser.new_context(viewport={'width': 1280, 'height': 900})
            contexts.append(grader_context)
            grader = grader_context.new_page()
            grader.on('pageerror', lambda error: errors.append(str(error)))
            sign_in(grader, url, application.state.grader_code, 'Registration grader')
            expect(grader.locator('#add-team-form')).to_have_count(0)
            grader.locator('#slip-line').fill('51 2 2 1000 5000')
            grader.locator('#slip-line').evaluate("input=>{window.registrationGradeInput=input;input.focus();input.setSelectionRange(4,4)}")
            page.locator('#contest-name').fill('Unsaved rule draft')
            page.locator('#new-team-name').fill('Unfinished registration')
            page.locator('#new-team-name').evaluate("input=>{window.registrationNameInput=input;input.focus();input.setSelectionRange(3,7)}")
            other = add_at_other_desk(api, 'Another desk')
            assert other['id'] == 5
            expect(page.locator('#team-roster-list')).to_contain_text('Another desk', timeout=15000)
            grader.wait_for_function("number=>[...document.querySelectorAll('#team-options option')].some(option=>option.value.startsWith(number+' · '))", arg=other['id'], timeout=15000)
            expect(page.locator('#new-team-name')).to_have_value('Unfinished registration')
            expect(page.locator('#contest-name')).to_have_value('Unsaved rule draft')
            assert page.locator('#new-team-name').evaluate("input=>input===window.registrationNameInput && document.activeElement===input && input.selectionStart===3 && input.selectionEnd===7")
            expect(grader.locator('#slip-line')).to_have_value('51 2 2 1000 5000')
            assert grader.locator('#slip-line').evaluate("input=>input===window.registrationGradeInput && document.activeElement===input && input.selectionStart===4 && input.selectionEnd===4")
            expect(page.locator('#print-team option')).to_have_count(len(current(api)['teams']) + 1)
            report['polling_preserves_registration_rules_and_grader_caret'] = True

            # Navigation preserves the unsubmitted registration too.
            page.locator('.nav [data-view="grade"]').click()
            page.locator('.nav [data-view="setup"]').click()
            expect(page.locator('#new-team-name')).to_have_value('Unfinished registration')
            page.locator('#new-team-name').fill('')
            report['navigation_preserves_registration_draft'] = True
            panel = page.locator('section.panel').filter(has=page.locator('#add-team-form'))
            for width in (320, 390, 768, 1440):
                page.set_viewport_size({'width': width, 'height': 1000})
                expect(form).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
                if width in (390, 1440):
                    panel.screenshot(path=str(OUT / f'team-registration-{width}.png'))
            report['responsive_registration_panel'] = True

            # Fill the remaining places from another desk; the displayed capacity updates.
            page.locator('#new-team-name').fill('Capacity draft')
            while len(current(api)['teams']) < 56:
                add_at_other_desk(api, f'Registration {len(current(api)["teams"])+1}')
            expect(page.locator('#team-count')).to_contain_text('56', timeout=15000)
            expect(page.locator('#add-team-form button[type="submit"]')).to_be_disabled()
            expect(page.locator('#team-add-help')).to_contain_text(re.compile('56|limit|full', re.I))
            assert len(current(api)['teams']) == 56
            report['capacity_updates_from_other_desk'] = True

            # Recovery from an old contest cannot register a team in its replacement.
            response = api.post('/api/reset', json={'confirm': 'RESET CONTEST'})
            assert response.status_code == 200
            api.headers['X-Contest-ID'] = response.json()['contest_id']
            page.reload()
            expect(page.locator('#add-team-form')).to_be_visible()
            expect(page.locator('#new-team-name')).to_have_value('')
            expect(page.locator('[data-action="demo"]')).to_be_enabled()
            page.route('**/api/teams', lambda route: route.abort('failed'))
            page.locator('#new-team-name').fill('Old contest draft')
            page.locator('#new-team-name').press('Enter')
            expect(page.locator('#pending-notice')).to_be_visible()
            page.unroute('**/api/teams')
            response = api.post('/api/reset', json={'confirm': 'RESET CONTEST'})
            assert response.status_code == 200
            api.headers['X-Contest-ID'] = response.json()['contest_id']
            page.reload()
            page.locator('[data-action="retry-pending"]').click()
            expect(page.locator('#team-add-error')).to_contain_text(re.compile('reset|replaced|changed', re.I))
            assert not current(api)['teams']
            page.once('dialog', lambda dialog: dialog.accept())
            page.locator('[data-action="discard-pending"]').click()
            expect(page.locator('#pending-notice')).to_be_hidden()
            expect(page.locator('[data-action="demo"]')).to_be_enabled()
            page.locator('[data-action="demo"]').evaluate('button=>window.registrationPracticeButton=button')
            signup(page, 'Fresh round', 1)
            expect(page.locator('[data-action="demo"]')).to_be_disabled()
            assert page.locator('[data-action="demo"]').evaluate('button=>button===window.registrationPracticeButton')
            assert not current(api)['questions']
            assert len(current(api)['teams']) == 1
            report['stale_pending_registration_cannot_cross_reset'] = True
            report['empty_contest_signup_starts_at_one_without_answers'] = True
            report['first_registration_disables_practice_without_reload'] = True

            grader.goto(url + '/#setup')
            expect(grader.locator('#add-team-form')).to_have_count(0)
            report['admin_only_registration'] = True
            assert all('idempotency-key' in request.headers and 'x-contest-id' in request.headers
                       for request in registrations)
            report['registration_requests_have_recovery_and_contest_keys'] = True
        finally:
            for context in contexts:
                context.close()
            browser.close()
    assert not errors, errors
    report.update(status='passed', page_errors=errors, live_data_touched=False)
    (OUT / 'team-registration-browser-report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
