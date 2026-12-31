"""Public team registration browser rehearsal using disposable contests only."""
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


def status(api):
    response = api.get('/api/registration')
    response.raise_for_status()
    return response.json()


def set_open(api, value):
    response = api.post('/api/registration/settings',
                        json={'open': value, 'version': status(api)['version']},
                        headers={'Idempotency-Key': uuid4().hex})
    assert response.status_code == 200, response.text
    return response.json()


def refresh_public(page):
    page.evaluate("window.dispatchEvent(new Event('focus'))")


def receipt(page, name, number=None):
    expect(page.locator('#registration-receipt')).to_be_visible(timeout=15000)
    expect(page.locator('#receipt-name')).to_have_text(name)
    if number is not None:
        expect(page.locator('#team-number')).to_have_text(f'Team {number}')
    return int(page.locator('#team-number').inner_text().split()[-1])


def signup(page, name, number=None):
    expect(page.locator('#team-name')).to_be_enabled(timeout=15000)
    page.locator('#team-name').fill(name)
    page.locator('#register-team').click()
    return receipt(page, name.strip(), number)


def saved_browser(page):
    return page.evaluate("JSON.parse(localStorage.getItem('estimathon.registration'))")


def reset(api):
    response = api.post('/api/reset', json={'confirm': 'RESET CONTEST'})
    assert response.status_code == 200, response.text
    api.headers['X-Contest-ID'] = response.json()['contest_id']


def main():
    OUT.mkdir(exist_ok=True)
    report, errors, requests = {}, [], []
    with server() as (application, url, api), sync_playwright() as playwright:
        browser = launch_browser(playwright)
        contexts = []

        def new_page(public=True, width=390):
            context = browser.new_context(viewport={'width': width, 'height': 900})
            contexts.append(context)
            page = context.new_page()
            page.on('pageerror', lambda error: errors.append(str(error)))
            if public:
                page.on('request', lambda request: requests.append(request)
                        if '/api/' in request.url else None)
                page.goto(url + '/register')
            return page

        try:
            public = new_page()
            expect(public.locator('#registration-form')).to_be_visible()
            expect(public.locator('#registration-closed a')).to_have_attribute('href', '/team-results')
            expect(public.locator('#registration-closed a')).to_be_visible()
            expect(public.locator('#registration-form input:not([type="hidden"])')).to_have_count(1)
            expect(public.locator('#team-name')).to_have_attribute('maxlength', '100')
            expect(public.locator('#register-team')).to_be_disabled()
            expect(public.locator('#registration-status')).to_contain_text(re.compile('closed|not open', re.I))
            initial = status(api)
            assert set(initial) == {'contest_id', 'contest_name', 'open', 'team_count', 'capacity', 'remaining', 'version'}
            assert not initial['open']
            for secret in (application.state.admin_code, application.state.grader_code):
                assert secret not in public.content()
            assert public.evaluate("localStorage.getItem('estimathon.session')") is None
            expect(public.locator('#access-code,#grader-name,.sidebar,#answer-list')).to_have_count(0)
            report['public_name_only_page_has_no_login_or_private_data'] = True
            report['new_contest_registration_starts_closed'] = True

            admin = new_page(False, 1440)
            sign_in(admin, url, application.state.admin_code, 'Public registration organizer')
            admin.locator('.nav [data-view="setup"]').click()
            expect(admin.locator('#add-team-form')).to_be_visible()
            expect(admin.locator('#local-registration')).to_contain_text('only works on this device')
            expect(admin.locator('#registration-qr')).to_have_count(0)
            # Simulate the LAN launcher on an isolated loopback-only test server.
            admin.evaluate('''() => {
                const meta = document.createElement("meta");
                meta.name = "registration-origin";
                meta.content = "http://192.168.1.42:8000";
                document.head.append(meta);
            }''')
            admin.locator('.nav [data-view="setup"]').click()
            expect(admin.locator('#self-registration-link')).to_have_value('http://192.168.1.42:8000/register')
            expect(admin.locator('#registration-qr')).to_be_visible()
            expect(admin.locator('#connection-info img')).to_be_visible()
            expect(admin.locator('#connection-info .connection-url')).to_have_text('http://192.168.1.42:8000')
            toggle = admin.locator('[data-action="registration-toggle"]')
            expect(toggle).to_be_enabled(timeout=15000)
            expect(toggle).to_contain_text('Open registration')
            toggle.click()
            expect(toggle).to_contain_text('Close registration')
            assert status(api)['open']
            report['organizer_has_shareable_link_qr_and_working_open_control'] = True
            refresh_public(public)
            expect(public.locator('#register-team')).to_be_enabled(timeout=15000)
            report['registration_opens_without_public_page_reload'] = True

            before = current(api)
            signup(public, '  Quantum π  ', 1)
            after = current(api)
            assert len(after['teams']) == len(before['teams']) + 1
            assert after['questions'] == before['questions'] and after['slips'] == before['slips']
            assert saved_browser(public)['receipt']['team'] == {'id': 1, 'name': 'Quantum π'}
            assert saved_browser(public)['pending'] is None
            public.reload()
            receipt(public, 'Quantum π', 1)
            assert len(current(api)['teams']) == len(after['teams'])
            report['number_assignment_and_receipt_survive_reload'] = True

            duplicate = new_page()
            duplicate.locator('#team-name').fill('  QUANTUM π  ')
            duplicate.locator('#register-team').click()
            expect(duplicate.locator('#registration-error')).to_contain_text(re.compile('already|registered|name', re.I))
            expect(duplicate.locator('#registration-receipt')).not_to_be_visible()
            assert len(current(api)['teams']) == len(after['teams'])
            assert not saved_browser(duplicate)['pending']
            report['another_team_member_cannot_duplicate_the_team_name'] = True

            literal = '<img src=x onerror="window.registrationInjected=true"> Δ'
            signup(duplicate, literal, 2)
            assert duplicate.evaluate('window.registrationInjected') is None
            expect(duplicate.locator('#receipt-name img')).to_have_count(0)
            for width in (320, 390, 768, 1440):
                duplicate.set_viewport_size({'width': width, 'height': 1000})
                assert duplicate.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
            report['literal_names_are_safe_and_receipt_wraps_at_all_sizes'] = True

            doubles = new_page()
            doubles.locator('#team-name').fill('Double click')
            doubles.evaluate("const form=document.querySelector('#registration-form');form.requestSubmit();form.requestSubmit();")
            receipt(doubles, 'Double click', 3)
            assert sum(team['name'] == 'Double click' for team in current(api)['teams']) == 1
            report['duplicate_submit_events_save_once'] = True

            lost = new_page()
            committed = []
            def lose_reply(route):
                if route.request.method != 'POST':
                    return route.continue_()
                response = route.fetch()
                assert response.status == 201
                committed.append(response.json()['team'])
                route.abort('failed')
            lost.route('**/api/registration', lose_reply)
            lost.locator('#team-name').fill('Lost reply')
            lost.locator('#register-team').click()
            expect(lost.locator('#pending-recovery')).to_be_visible()
            expect(lost.locator('#pending-message')).to_contain_text(re.compile('couldn.t confirm', re.I))
            assert committed == [{'id': 4, 'name': 'Lost reply'}]
            pending = saved_browser(lost)['pending']
            assert pending['name'] == 'Lost reply'
            count = len(current(api)['teams'])
            set_open(api, False)
            lost.unroute('**/api/registration')
            lost.reload()
            expect(lost.locator('#retry-registration')).to_be_enabled()
            lost.locator('#retry-registration').click()
            receipt(lost, 'Lost reply', 4)
            assert len(current(api)['teams']) == count
            retried = [request for request in requests if request.method == 'POST' and request.post_data_json == {'name': 'Lost reply'}]
            assert len(retried) == 2
            assert all(request.headers['idempotency-key'] == pending['key'] for request in retried)
            report['lost_committed_reply_reload_retry_works_after_registration_closes'] = True

            closed = new_page()
            expect(closed.locator('#register-team')).to_be_disabled()
            set_open(api, True)
            refresh_public(closed)
            expect(closed.locator('#register-team')).to_be_enabled(timeout=15000)

            grader = new_page(False, 1280)
            sign_in(grader, url, application.state.grader_code, 'Public registration grader')
            grader.locator('#slip-line').fill('51 2 2 1000 5000')
            grader.locator('#slip-line').evaluate("input=>{window.publicRegistrationGradeInput=input;input.focus();input.setSelectionRange(4,4)}")
            admin.locator('#contest-name').fill('Unfinished rules')
            admin.locator('#new-team-name').fill('Unfinished organizer team')
            admin.locator('#new-team-name').evaluate("input=>{window.publicRegistrationNameInput=input;input.focus();input.setSelectionRange(3,7)}")
            signup(closed, 'Walk-in team', 5)
            expect(admin.locator('#team-roster-list')).to_contain_text('Walk-in team', timeout=15000)
            grader.wait_for_function("[...document.querySelectorAll('#team-options option')].some(option=>option.value==='5 · Walk-in team')", timeout=15000)
            expect(admin.locator('#new-team-name')).to_have_value('Unfinished organizer team')
            expect(admin.locator('#contest-name')).to_have_value('Unfinished rules')
            assert admin.locator('#new-team-name').evaluate("input=>input===window.publicRegistrationNameInput && document.activeElement===input && input.selectionStart===3 && input.selectionEnd===7")
            expect(grader.locator('#slip-line')).to_have_value('51 2 2 1000 5000')
            assert grader.locator('#slip-line').evaluate("input=>input===window.publicRegistrationGradeInput && document.activeElement===input && input.selectionStart===4 && input.selectionEnd===4")
            report['public_signup_updates_staff_rosters_without_losing_drafts_or_carets'] = True

            first, second = new_page(), new_page()
            held = []
            def hold_post(route):
                if route.request.method == 'POST':
                    held.append(route)
                else:
                    route.continue_()
            for page, name in ((first, 'Concurrent A'), (second, 'Concurrent B')):
                page.route('**/api/registration', hold_post)
                page.locator('#team-name').fill(name)
                page.evaluate("document.querySelector('#registration-form').requestSubmit()")
            for _ in range(100):
                if len(held) == 2:
                    break
                first.wait_for_timeout(25)
            assert len(held) == 2
            for route in held:
                route.continue_()
            first_number = receipt(first, 'Concurrent A')
            second_number = receipt(second, 'Concurrent B')
            assert {first_number, second_number} == {6, 7}
            report['simultaneous_devices_receive_distinct_numbers'] = True

            long_name = 'W' * 100
            long_receipt = new_page(width=320)
            signup(long_receipt, long_name, 8)
            assert long_receipt.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            report['maximum_unbroken_name_fits_phone_receipt'] = True

            screenshot = new_page(width=390)
            for width in (320, 390, 768, 1440):
                screenshot.set_viewport_size({'width': width, 'height': 1000})
                expect(screenshot.locator('#registration-form')).to_be_visible()
                assert screenshot.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
                if width in (390, 1440):
                    screenshot.screenshot(path=str(OUT / f'public-registration-{width}.png'), full_page=True)
            public.set_viewport_size({'width': 390, 'height': 900})
            public.screenshot(path=str(OUT / 'public-registration-receipt.png'), full_page=True)
            report['phone_tablet_desktop_registration_layouts_fit'] = True

            screenshot.locator('#team-name').fill('Offline draft')
            screenshot.route('**/api/registration', lambda route: route.abort('failed'))
            refresh_public(screenshot)
            expect(screenshot.locator('#connection-note')).to_be_visible()
            expect(screenshot.locator('#register-team')).to_be_disabled()
            expect(screenshot.locator('#team-name')).to_have_value('Offline draft')
            screenshot.unroute('**/api/registration')
            refresh_public(screenshot)
            expect(screenshot.locator('#register-team')).to_be_enabled(timeout=15000)
            expect(screenshot.locator('#team-name')).to_have_value('Offline draft')
            report['temporary_connection_loss_preserves_unsent_name'] = True

            blocked_context = browser.new_context(viewport={'width': 390, 'height': 900})
            contexts.append(blocked_context)
            blocked_context.add_init_script("""const originalSet=Storage.prototype.setItem;
                Storage.prototype.setItem=function(key,value){
                    if(key==='estimathon.registration')throw new Error('Storage unavailable');
                    return originalSet.call(this,key,value);
                };""")
            blocked = blocked_context.new_page()
            blocked.on('pageerror', lambda error: errors.append(str(error)))
            blocked_posts = []
            blocked.on('request', lambda request: blocked_posts.append(request) if request.method == 'POST' else None)
            blocked.goto(url + '/register')
            expect(blocked.locator('#team-name')).to_be_enabled()
            blocked.locator('#team-name').fill('Unsavable recovery')
            blocked.locator('#register-team').click()
            expect(blocked.locator('#registration-error')).to_contain_text(re.compile('browser|save', re.I))
            assert not blocked_posts
            assert all(team['name'] != 'Unsavable recovery' for team in current(api)['teams'])
            report['unavailable_browser_storage_prevents_unrecoverable_signup'] = True

            # Capacity is shared with manually added teams and appears without reload.
            while len(current(api)['teams']) < 56:
                response = api.post('/api/teams', json={'name': f'Capacity {len(current(api)["teams"])+1}'},
                                    headers={'Idempotency-Key': uuid4().hex})
                assert response.status_code == 201, response.text
            refresh_public(screenshot)
            expect(screenshot.locator('#register-team')).to_be_disabled(timeout=15000)
            expect(screenshot.locator('#registration-status')).to_contain_text(re.compile('full|56|place', re.I))
            assert len(current(api)['teams']) == 56
            lost.reload()
            receipt(lost, 'Lost reply', 4)
            report['shared_56_team_limit_updates_open_pages'] = True

            # A shared registration device needs an explicit second-team action.
            public.locator('#register-another').click()
            expect(public.locator('#another-team-dialog')).to_be_visible()
            assert len(current(api)['teams']) == 56
            public.locator('#confirm-another').click()
            expect(public.locator('#registration-receipt')).not_to_be_visible()
            refresh_public(public)
            expect(public.locator('#register-team')).to_be_disabled(timeout=15000)
            report['shared_device_requires_explicit_another_team_confirmation'] = True

            reset(api)
            assert not status(api)['open']
            set_open(api, True)
            stale = new_page()
            stale.route('**/api/registration', lambda route: route.abort('failed')
                        if route.request.method == 'POST' else route.continue_())
            stale.locator('#team-name').fill('Old contest pending')
            stale.locator('#register-team').click()
            expect(stale.locator('#pending-recovery')).to_be_visible()
            old_pending = saved_browser(stale)['pending']
            reset(api)
            set_open(api, True)
            stale.unroute('**/api/registration')
            stale.reload()
            expect(stale.locator('#stale-registration')).to_be_visible()
            assert not current(api)['teams']
            assert saved_browser(stale)['pending']['key'] == old_pending['key']
            stale.locator('#start-new-registration').click()
            expect(stale.locator('#registration-form')).to_be_visible()
            signup(stale, 'Fresh contest', 1)
            assert len(current(api)['teams']) == 1 and not current(api)['questions']
            lost.reload()
            expect(lost.locator('#stale-registration')).to_be_visible()
            expect(lost.locator('#registration-receipt')).not_to_be_visible()
            report['reset_invalidates_old_pending_and_receipts_until_explicit_restart'] = True
            report['empty_contest_first_public_team_is_one_without_answer_key'] = True

            # Complete a real event setup through the organizer UI after walk-in signup.
            signup(new_page(), 'Second fresh team', 2)
            signup(new_page(), 'Third fresh team', 3)
            teams_before_key = current(api)['teams']
            admin.reload()
            expect(admin.locator('#answer-key-form')).to_be_visible()
            expect(admin.locator('#answer-key-form [data-answer-number]')).to_have_count(13)
            for number in range(1, 14):
                admin.locator(f'[data-answer-number="{number}"]').fill(str(number * 100))
            admin.locator('#answer-key-form button[type="submit"]').click()
            for _ in range(100):
                if len(current(api)['questions']) == 13:
                    break
                admin.wait_for_timeout(50)
            after_key = current(api)
            assert len(after_key['questions']) == 13
            assert after_key['teams'] == teams_before_key
            assert all(question['answer'] == str(question['number'] * 100) for question in after_key['questions'])
            start = admin.locator('[data-action="presentation"][data-presentation="start"]')
            expect(start).to_be_enabled(timeout=15000)
            start.click()
            expect(admin.locator('[data-action="presentation"][data-presentation="pause"]')).to_be_visible()
            grader.reload()
            expect(grader.locator('#slip-line')).to_be_visible()
            grader.locator('#slip-line').fill('1 1 1 50 200')
            grader.locator('#slip-line').press('Enter')
            expect(grader.locator('#entry-error')).to_contain_text('contest changed')
            assert not current(api)['slips']
            grader.locator('#slip-line').fill('')
            grader.locator('#slip-line').fill('1 1 1 50 200')
            grader.locator('#slip-line').press('Enter')
            expect(grader.locator('#readback')).to_contain_text('Team 1')
            expect(grader.locator('#readback')).to_contain_text('Slip 1')
            after_grade = current(api)
            assert after_grade['teams'] == teams_before_key
            assert len(after_grade['slips']) == 1 and after_grade['slips'][0]['good']
            report['organizer_can_save_real_answer_key_start_clock_and_grade_registered_teams'] = True
            toggle = admin.locator('[data-action="registration-toggle"]')
            expect(toggle).to_contain_text('Close registration')
            toggle.click()
            expect(toggle).to_contain_text('Open registration')
            assert not status(api)['open']
            report['organizer_can_close_public_registration'] = True

            assert requests
            assert all('/api/registration' in request.url for request in requests)
            assert all('authorization' not in request.headers for request in requests)
            posts = [request for request in requests if request.method == 'POST']
            assert all('x-contest-id' in request.headers and 'idempotency-key' in request.headers for request in posts)
            assert all(set(request.post_data_json) == {'name'} for request in posts)
            report['public_page_uses_only_public_api_and_name_only_mutations'] = True
        finally:
            for context in contexts:
                context.close()
            browser.close()
    assert not errors, errors
    report.update(status='passed', page_errors=errors, live_data_touched=False)
    (OUT / 'public-registration-browser-report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
