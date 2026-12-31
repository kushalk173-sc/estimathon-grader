"""Spaced estimate suffixes in individual fields, using disposable contests only."""
from decimal import Decimal
import json
import re
import time
import traceback

from playwright.sync_api import expect, sync_playwright

from grader_entry_check import (
    OUT, FIELDS, server, sign_in, mode, fields, expect_fields, submit_fields,
    saved, slips, workspace, await_held, fit,
)
from projector_check import launch_browser


def check_saved(api, team, number, low, high):
    row = next(row for row in slips(api, team) if row['slip_number'] == number)
    assert Decimal(row['low']) == Decimal(low), row
    assert Decimal(row['high']) == Decimal(high), row
    return row


def record(report, name, **details):
    report['cases'].append({'name': name, 'status': 'passed', **details})


def numbered_cases(browser, application, url, api, report):
    context = browser.new_context(viewport={'width': 1440, 'height': 1040})
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append(request)
            if request.url.endswith('/api/slips') and request.method == 'POST' else None)
    try:
        sign_in(page, url, application.state.grader_code, 'Spaced estimate verifier')
        mode(page, 'fields')
        examples = [
            (' 3.5 B ', ' 4 B ', '3500000000', '4000000000'),
            ('1.2 m', '1.8 M', '1200000', '1800000'),
            ('2.5 k', '4 K', '2500', '4000'),
            ('.25 b', '.5 B', '250000000', '500000000'),
            ('1.25e-3 B', '2e-3 B', '1250000', '2000000'),
            ('1,250 k', '1,500 K', '1250000', '1500000'),
            ('3.5', '4.25', '3.5', '4.25'),
            ('1\u00a0M', '2\u202fM', '1000000', '2000000'),
            (' 3.5 T ', '4 t', '3500000000000', '4000000000000'),
            ('.125 t', '.25 T', '125000000000', '250000000000'),
        ]
        for number, (low, high, expected_low, expected_high) in enumerate(examples, 1):
            fields(page, (51, number, 1, low, high))
            submit_fields(page); saved(page, 51, number)
            check_saved(api, 51, number, expected_low, expected_high)
            assert len(requests[-1].post_data_json['line'].split()) == 5
        record(report, 'decimal_units_and_outer_spaces_save_exactly', examples=len(examples))

        # A draft made before this update stored the spaced values in its line too.
        fields(page, (55, 1, 1, '3.5 T', '4 T'))
        page.evaluate("""() => {
          const draft=JSON.parse(sessionStorage.getItem('estimathon.draft'));
          draft.line='55 1 1 3.5 T 4 T';
          sessionStorage.setItem('estimathon.draft',JSON.stringify(draft));
        }""")
        page.reload(); expect(page.locator('#field-team')).to_be_visible()
        expect_fields(page, ('55', '1', '1', '3.5 T', '4 T'))
        submit_fields(page); saved(page, 55, 1)
        check_saved(api, 55, 1, '3500000000000', '4000000000000')
        assert requests[-1].post_data_json['line']=='55 1 1 3.5T 4T'
        record(report, 'previously_saved_spaced_draft_submits_without_retyping')

        raw = ('52', '1', '2', ' 3.5 T ', '4 T')
        fields(page, raw)
        page.wait_for_timeout(2200)
        expect_fields(page, raw)
        page.reload()
        expect(page.locator('#field-team')).to_be_visible()
        expect_fields(page, raw)
        mode(page, 'line')
        expect(page.locator('#slip-line')).to_have_value('52 1 2 3.5T 4T')
        mode(page, 'fields')
        expect_fields(page, ('52', '1', '2', '3.5T', '4T'))
        submit_fields(page); saved(page, 52, 1)
        check_saved(api, 52, 1, '3500000000000', '4000000000000')
        record(report, 'raw_draft_reload_and_safe_line_conversion')

        fields(page, (53, '', 2, '3.5 B', ''))
        mode(page, 'line')
        expect(page.locator('#slip-line')).to_have_value('53 ? 2 3.5B ?')
        mode(page, 'fields')
        expect_fields(page, ('53', '', '2', '3.5B', ''))
        before = slips(api)
        submit_fields(page)
        expect(page.locator('#entry-error')).not_to_be_empty()
        assert slips(api) == before
        record(report, 'partial_draft_keeps_field_positions')

        invalid = [
            ('low', '3 5'), ('low', '3 .5'), ('low', '3.5 B B'),
            ('low', '1e 3'), ('low', '3.5 K M'),
            ('low', '3 .5 T'), ('low', '3.5 T T'),
            ('team', '5 3'), ('slip', '1 2'), ('question', '1 2'),
        ]
        for key, value in invalid:
            values = dict(zip(FIELDS, ('53', '1', '1', '50', '150')))
            values[key] = value
            fields(page, [values[name] for name in FIELDS])
            sent = len(requests)
            submit_fields(page)
            expect(page.locator('#entry-error')).not_to_be_empty()
            assert slips(api) == before
            assert len(requests) == sent, (key, value)
        record(report, 'ambiguous_spaces_and_spaced_identifiers_rejected', examples=len(invalid))

        # A spaced suffix typed directly in One line remains separate tokens.
        fields(page, ('', '', '', '', '')); mode(page, 'line')
        page.locator('#slip-line').fill('53 1 1 3.5 B 4 B')
        page.locator('#slip-line').press('Enter')
        expect(page.locator('#entry-error')).not_to_be_empty()
        assert slips(api) == before
        page.locator('#slip-line').fill(''); mode(page, 'fields')
        record(report, 'one_line_token_rules_unchanged')

        mode(page, 'line')
        page.locator('#slip-line').fill('56 1 1 3.5T 4t')
        page.locator('#slip-line').press('Enter'); saved(page, 56, 1)
        check_saved(api, 56, 1, '3500000000000', '4000000000000')
        mode(page, 'fields')
        record(report, 'compact_one_line_trillion_upper_and_lowercase')

        for width, height in ((1280, 720), (390, 844)):
            page.set_viewport_size({'width':width, 'height':height})
            expect(page.locator('#entry-help')).to_contain_text('trillion')
            fit(page, f'Trillion legend {width}')
            assert page.locator('#entry-help span').evaluate_all('''spans=>spans.every(span=>{
              const b=span.getBoundingClientRect();
              return b.left>=0&&b.right<=innerWidth&&b.width>0&&b.height>0;
            })''')
            page.screenshot(path=str(OUT/f'spaced-numbers-trillion-{width}.png'),full_page=True)
        page.set_viewport_size({'width':1440, 'height':1040})
        record(report, 'trillion_legend_desktop_mobile_fit')

        held = []
        page.route('**/api/slips', lambda route: held.append((route, route.fetch())))
        fields(page, (53, 1, 1, '3.5 B', '4 B')); submit_fields(page)
        await_held(page, held)
        fields(page, (53, 2, 2, '1.2 M', '1.8 M'))
        held[0][0].fulfill(response=held[0][1]); page.unroute('**/api/slips')
        saved(page, 53, 1)
        expect_fields(page, ('53', '2', '2', '1.2 M', '1.8 M'))
        assert len(slips(api, 53)) == 1
        submit_fields(page); saved(page, 53, 2)
        check_saved(api, 53, 2, '1200000', '1800000')
        record(report, 'new_spaced_draft_survives_delayed_save')

        lost = []
        def lose_reply(route):
            response = route.fetch(); assert response.status == 201
            lost.append((route.request.headers, route.request.post_data_json))
            route.abort('failed')
        page.route('**/api/slips', lose_reply)
        fields(page, (54, 1, 1, '3.5 B', '4 B')); submit_fields(page)
        expect(page.locator('#entry-error')).to_contain_text('unconfirmed')
        assert len(slips(api, 54)) == 1
        page.unroute('**/api/slips'); page.reload()
        expect(page.locator('#pending-notice')).to_contain_text('confirmation')
        expect_fields(page, ('54', '1', '1', '3.5 B', '4 B'))
        page.get_by_role('button', name='Retry safely').click(); saved(page, 54, 1)
        assert len(slips(api, 54)) == 1
        assert requests[-1].headers['idempotency-key'] == lost[0][0]['idempotency-key']
        assert requests[-1].post_data_json == lost[0][1]
        check_saved(api, 54, 1, '3500000000', '4000000000')
        record(report, 'lost_reply_reload_retries_canonical_value_once')

        workspace(page)
        page.locator('.nav [data-view="log"]').click()
        row = check_saved(api, 54, 1, '3500000000', '4000000000')
        page.locator(f'[data-action="edit"][data-id="{row["id"]}"]').click()
        expect(page.locator('#edit-form')).to_be_visible()
        page.locator('#edit-low').fill('2.5 T'); page.locator('#edit-high').fill('3.5 T')
        page.get_by_role('button', name='Save correction', exact=True).click()
        expect(page.locator('#edit-dialog')).not_to_be_visible()
        row = check_saved(api, 54, 1, '2500000000000', '3500000000000')
        assert row['version'] == 2
        record(report, 'correction_boxes_save_spaced_values')
        assert not errors, errors
    except Exception:
        page.screenshot(path=str(OUT/'spaced-numbers-failure.png'), full_page=True)
        raise
    finally:
        context.close()

    context = browser.new_context(viewport={'width': 1440, 'height': 1040})
    page = context.new_page(); page.on('dialog', lambda dialog: dialog.accept())
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        sign_in(page, url, application.state.admin_code, 'Spaced answer verifier')
        page.locator('.nav [data-view="setup"]').click()
        expect(page.locator('#answer-1')).to_be_enabled()
        page.locator('#answer-1').fill('3.5 T')
        page.locator('#answer-2').fill('4 K')
        page.locator('#answer-3').fill('.2 M')
        before_slips = [(row['id'], row['low'], row['high'], row['version']) for row in slips(api)]
        page.locator('#answer-key-form button[type="submit"]').click()
        expect(page.locator('#answer-1')).to_have_value('3500000000000')
        response = api.get('/api/answers'); response.raise_for_status()
        answers = {item['number']: item['answer'] for item in response.json()['questions']}
        assert answers == {1:'3500000000000', 2:'4000', 3:'200000'}, answers
        assert [(row['id'], row['low'], row['high'], row['version']) for row in slips(api)] == before_slips
        record(report, 'answer_key_boxes_save_spaced_values_without_changing_submissions')
        assert not errors, errors
    except Exception:
        page.screenshot(path=str(OUT/'spaced-numbers-answer-key-failure.png'), full_page=True)
        raise
    finally:
        context.close()


def receive_order_case(browser, application, url, api, report):
    context = browser.new_context(viewport={'width': 1280, 'height': 720})
    page = context.new_page(); errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        sign_in(page, url, application.state.grader_code, 'Spaced receive-order verifier')
        mode(page, 'fields')
        fields(page, (51, '', 2, '2.5 k', '4.5 K'))
        mode(page, 'line'); expect(page.locator('#slip-line')).to_have_value('51 2 2.5k 4.5K')
        mode(page, 'fields'); expect_fields(page, ('51', '', '2', '2.5k', '4.5K'))
        submit_fields(page); saved(page, 51, 1)
        row = check_saved(api, 51, 1, '2500', '4500')
        assert row['question'] == 2 and row['good']
        assert not errors, errors
        record(report, 'receive_order_omitted_slip_keeps_question_and_bounds')
    finally:
        context.close()


def main():
    OUT.mkdir(exist_ok=True)
    report = {'scope':'Spaced numeric suffixes in individual input boxes; disposable contests only', 'cases':[]}
    started = time.monotonic()
    try:
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                with server() as (application, url, api):
                    numbered_cases(browser, application, url, api, report)
                with server(numbered=False) as (application, url, api):
                    receive_order_case(browser, application, url, api, report)
            finally:
                browser.close()
        report['status'] = 'passed'
    except Exception as error:
        report.update(status='failed', error=str(error), traceback=traceback.format_exc())
        raise
    finally:
        report['seconds'] = round(time.monotonic()-started, 2)
        (OUT/'spaced-numbers-report.json').write_text(json.dumps(report,indent=2), encoding='utf-8')
        print(json.dumps({'status':report['status'],'cases':len(report['cases']),'seconds':report['seconds']}))


if __name__ == '__main__':
    main()
