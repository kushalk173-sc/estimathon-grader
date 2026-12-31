"""Public projector QR toggle, readability, and score isolation.

Synthetic public responses and a static-only server: no contest database opens.
The fake HTTPS origin has a realistic hosted URL length and is routed locally.
"""
from copy import deepcopy
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
import re
import threading
import traceback
from urllib.parse import parse_qs, urlsplit

from PIL import Image
import qrcode
import zxingcpp
from playwright.sync_api import expect, sync_playwright

from projector_check import OUT, StaticHandler, launch_browser, rank_rows
from projector_round_check import round_payload
from projector_rank_first_check import all_pages, ids, inspect_visible_totals


ORIGIN = 'https://projector-signup-long-hostname.example.test'
SIGNUP_URL = ORIGIN + '/register'


class SignupFixtureServer(ThreadingHTTPServer):
    # Playwright's synthetic HTTPS route fetches each deferred script and style in parallel.
    request_queue_size = 32


def registration(count, *, opened=True):
    return {'contest_id': 'synthetic-qr-contest', 'contest_name': 'Apex practice Estimathon',
            'open': opened, 'version': 1, 'team_count': count, 'capacity': 56,
            'remaining': max(0, 56-count)}


def advance(page, controller, key='registration_requests'):
    before = controller[key]
    page.clock.run_for(2200)
    for _ in range(30):
        page.wait_for_timeout(50)
        if controller[key] > before:
            return
    raise AssertionError(f'{key} did not advance independently')


def qr_fit(page):
    detail = page.evaluate("""() => {
      const image=document.querySelector('#projector-registration-qr');
      const targets=['#projector-registration','#projector-registration-link','#projector-registration-toggle',
        '#projector-registration-qr','.projector-title','.projector-timer','.projector-live',
        '.projector-fullscreen','#board-content'];
      const boxes=targets.map(selector=>({selector,node:document.querySelector(selector)}))
        .filter(item=>item.node.getClientRects().length).map(({selector,node})=>{
          const b=node.getBoundingClientRect();
          return {selector,left:b.left,right:b.right,top:b.top,bottom:b.bottom,width:b.width,height:b.height};
        });
      const qr=boxes.find(b=>b.selector==='#projector-registration-qr');
      const table=boxes.find(b=>b.selector==='#board-content');
      const siblings=boxes.filter(b=>['.projector-title','.projector-timer','.projector-live','.projector-fullscreen'].includes(b.selector));
      return {width:qr.width,height:qr.height,loaded:image.complete&&image.naturalWidth>0,
        aboveScores:qr.bottom<=table.top+1,
        overlap:siblings.filter(b=>qr.left<b.right-1&&qr.right>b.left+1&&qr.top<b.bottom-1&&qr.bottom>b.top+1),
        overflow:boxes.filter(b=>b.left<0||b.top<0||b.right>innerWidth+1||b.bottom>innerHeight+1),
        scrollWidth:document.documentElement.scrollWidth,scrollHeight:document.documentElement.scrollHeight,
        viewportWidth:innerWidth,viewportHeight:innerHeight};
    }""")
    assert detail['loaded'] and detail['aboveScores'], detail
    assert not detail['overlap'] and not detail['overflow'], detail
    assert detail['scrollWidth'] <= detail['viewportWidth'] + 1, detail
    assert detail['scrollHeight'] <= detail['viewportHeight'] + 1, detail
    expected = 320 if detail['viewportWidth'] >= 2400 else 160 if detail['viewportWidth'] >= 1500 else 112
    assert detail['width'] == detail['height'] == expected, detail
    screenshot = page.locator('#projector-registration-qr').screenshot()
    decoded = zxingcpp.read_barcodes(Image.open(BytesIO(screenshot)))
    assert len(decoded) == 1 and decoded[0].text == SIGNUP_URL, [item.text for item in decoded]
    detail['rendered_qr_decodes'] = True
    return detail


def run_case(browser, local_url, viewport, mode, count, report, *, initial_qr_failure=False, delayed_qr=False):
    payload = round_payload(team_count=count)
    payload['display'].update(mode=mode, phase='ready' if mode=='round' else 'final')
    # Ten-digit totals give the open registration prompt the hardest ordinary fit.
    for row in payload['board']['standings']:
        row['score'] = '9999999999'
    rank_rows(payload['board']['standings'])
    control = {'payload':payload, 'registration':registration(count), 'registration_requests':0,
               'board_requests':0, 'qr_requests':0, 'registration_failure':False,
               'qr_failure':initial_qr_failure, 'registration_hang':False, 'qr_hold':delayed_qr}
    context = browser.new_context(viewport=viewport)
    page = context.new_page();page.clock.install()
    errors, requests, held, held_qr = [], [], [], []
    page.on('pageerror', lambda error:errors.append(str(error)))
    page.on('request', lambda request:requests.append((request.method,request.url,request.headers)))

    def respond(route):
        parsed = urlsplit(route.request.url)
        if parsed.path == '/api/projector':
            control['board_requests'] += 1
            route.fulfill(status=200,content_type='application/json',body=json.dumps(control['payload']))
        elif parsed.path == '/api/registration':
            control['registration_requests'] += 1
            if control['registration_hang']:
                held.append(route)
            elif control['registration_failure']:
                route.abort('failed')
            else:
                route.fulfill(status=200,content_type='application/json',body=json.dumps(control['registration']))
        elif parsed.path == '/api/qr':
            control['qr_requests'] += 1
            target = parse_qs(parsed.query)['url'][0]
            assert target == SIGNUP_URL, target
            if control['qr_hold']:
                held_qr.append(route)
            elif control['qr_failure']:
                route.fulfill(status=503,body='temporarily unavailable')
            else:
                data=BytesIO();qrcode.make(target).save(data,format='PNG')
                route.fulfill(status=200,content_type='image/png',body=data.getvalue())
        else:
            assert parsed.path in {'/scoreboard','/static/styles.css','/static/app.js','/static/paper.js','/static/team-results.js','/favicon.ico'} or parsed.path.startswith('/static/'), parsed.path
            route.fulfill(response=route.fetch(url=local_url + parsed.path + ('?'+parsed.query if parsed.query else '')))

    page.route(ORIGIN+'/**',respond)
    label=f'{mode}-{count}-{viewport["width"]}x{viewport["height"]}'+('-qr-retry' if initial_qr_failure else '-late-image' if delayed_qr else '')
    result={'case':label};report['cases'].append(result)
    try:
        page.goto(ORIGIN+'/scoreboard',wait_until='domcontentloaded')
        expect(page.locator('.round-columns' if mode=='round' else '.rank-columns')).to_be_visible()
        signup=page.locator('#projector-registration')
        toggle=page.locator('#projector-registration-toggle')
        expect(toggle).to_be_visible()
        expect(toggle).to_be_enabled()
        expect(toggle).to_have_text('Add teams')
        expect(toggle).to_have_attribute('aria-controls','projector-registration')
        expect(toggle).to_have_attribute('aria-expanded','false')
        expect(signup).to_be_hidden()
        assert control['qr_requests']==0
        advance(page,control)
        expect(signup).to_be_hidden()
        assert control['qr_requests']==0
        result['hidden_initially_without_qr_fetch']=True

        if viewport['width']==1920 and count==7 and not initial_qr_failure and not delayed_qr:
            control['registration']['open']=False
            advance(page,control);expect(toggle).to_be_disabled()
            control['registration'].update(open=True,remaining=0,team_count=56)
            advance(page,control);expect(toggle).to_be_disabled()
            control['registration_failure']=True
            advance(page,control);expect(toggle).to_be_disabled()
            control['registration_failure']=False
            control['registration'].update(remaining=49,team_count=7)
            advance(page,control);expect(toggle).to_be_enabled();expect(signup).to_be_hidden()
            assert control['qr_requests']==0
            result['unavailable_disables_unrequested_toggle']=True

        toggle.focus();toggle.press('Enter')
        expect(toggle).to_have_text('Hide QR')
        expect(toggle).to_be_enabled()
        if delayed_qr:
            expect(signup).to_be_hidden()
            toggle.click()
            expect(toggle).to_have_text('Add teams')
            control['qr_hold']=False
            assert len(held_qr)==1
            data=BytesIO();qrcode.make(SIGNUP_URL).save(data,format='PNG')
            held_qr[0].fulfill(status=200,content_type='image/png',body=data.getvalue())
            page.wait_for_function('document.querySelector("#projector-registration-qr").naturalWidth>0')
            advance(page,control)
            expect(signup).to_be_hidden()
            expect(toggle).to_have_attribute('aria-expanded','false')
            toggle.click()
            result['late_image_does_not_reopen_hidden_qr']=True
        if initial_qr_failure:
            expect(signup).to_be_hidden()
            expect(toggle).to_be_enabled()
            control['qr_failure']=False
            advance(page,control)
            result['image_failure_recovers']=True
        expect(signup).to_be_visible()
        expect(toggle).to_have_attribute('aria-expanded','true')
        expect(page.locator('#projector-registration-link')).to_have_attribute('href',SIGNUP_URL)
        expect(signup).to_contain_text('Scan to register your team')
        result['qr']=qr_fit(page)
        if viewport['width']>=1920:
            assert len(ids(page,mode))==count
            if mode=='round':
                assert page.locator('.round-table thead').first.locator('th').all_text_contents()[2:-2] == [f'Q{i}' for i in range(1,14)]
        result.update(all_pages(page,mode,payload))
        page.screenshot(path=str(OUT/f'projector-signup-{label}.png'))
        page.evaluate('window.originalSignupQR=document.querySelector("#projector-registration-qr")')
        image_requests=control['qr_requests']
        advance(page,control);advance(page,control)
        assert page.evaluate('window.originalSignupQR===document.querySelector("#projector-registration-qr")')
        assert control['qr_requests']==image_requests
        result['stable_image_across_polls']=True

        toggle.focus();toggle.press('Space')
        expect(signup).to_be_hidden()
        expect(toggle).to_have_text('Add teams')
        expect(toggle).to_have_attribute('aria-expanded','false')
        advance(page,control);advance(page,control)
        expect(signup).to_be_hidden()
        assert control['qr_requests']==image_requests
        toggle.press('Enter');expect(signup).to_be_visible()
        assert control['qr_requests']==image_requests
        result['keyboard_and_explicit_hide_survive_polling']=True

        if viewport['width']==1920 and count==7 and not initial_qr_failure and not delayed_qr:
            control['payload']=deepcopy(payload);control['payload']['board']['frozen']=True
            advance(page,control)
            expect(page.locator('#projector-status')).to_contain_text(re.compile('frozen',re.I))
            control['registration']['open']=False
            advance(page,control);expect(signup).to_be_hidden()
            expect(toggle).to_have_text('Hide QR');expect(toggle).to_be_enabled()
            control['registration'].update(open=True,remaining=0,team_count=56)
            advance(page,control);expect(signup).to_be_hidden()
            control['registration'].update(remaining=49,team_count=7)
            advance(page,control);expect(signup).to_be_visible()
            result['closed_full_reopen_while_frozen']=True
            control['registration_failure']=True
            advance(page,control);expect(signup).to_be_hidden()
            expect(toggle).to_have_text('Hide QR');expect(toggle).to_be_enabled()
            # The failed sign-up endpoint must not prevent new score values appearing.
            control['payload']['board']['frozen']=False
            control['payload']['board']['standings'][0]['score']='23'
            rank_rows(control['payload']['board']['standings'])
            advance(page,control,'board_requests')
            inspect_visible_totals(page,mode,control['payload'])
            assert page.locator(f'.{"round-total" if mode=="round" else "rank-score"}').first.inner_text()=='23'
            assert page.evaluate('boardOnline') is True
            toggle.click()
            expect(toggle).to_have_text('Add teams');expect(toggle).to_be_disabled()
            control['registration_failure']=False
            advance(page,control);expect(signup).to_be_hidden();expect(toggle).to_be_enabled()
            toggle.click();expect(signup).to_be_visible()
            result['status_failure_does_not_stop_scores']=True
            # A hanging request is also isolated, not just a quick error response.
            control['registration_hang']=True
            advance(page,control)
            control['payload']['board']['standings'][0]['score']='24'
            advance(page,control,'board_requests')
            assert page.locator(f'.{"round-total" if mode=="round" else "rank-score"}').first.inner_text()=='24'
            page.clock.run_for(6000);page.wait_for_timeout(100)
            expect(signup).to_be_hidden()
            control['registration_hang']=False
            for route in held:
                try: route.abort('failed')
                except Exception: pass
            advance(page,control);expect(signup).to_be_visible()
            result['status_timeout_does_not_stop_scores']=True
            # Reset closes sign-up even if its old frozen score display still exists.
            control['registration']=registration(0,opened=False)
            control['registration']['contest_id']='replacement-contest'
            advance(page,control);expect(signup).to_be_hidden()
            result['replacement_closes_prompt']=True
            control['registration']=registration(count)
            control['registration']['contest_id']='replacement-contest'
            advance(page,control)
            before_reload=control['qr_requests']
            page.reload(wait_until='domcontentloaded')
            expect(page.locator('#projector-registration-toggle')).to_be_enabled()
            expect(page.locator('#projector-registration-toggle')).to_have_text('Add teams')
            expect(page.locator('#projector-registration')).to_be_hidden()
            assert control['qr_requests']==before_reload
            result['reload_resets_display_choice']=True
        assert not errors,errors
        assert all(method=='GET' for method,_,_ in requests)
        allowed={'/api/projector','/api/registration','/api/qr'}
        assert all(urlsplit(url).path in allowed for _,url,_ in requests if '/api/' in url)
        assert all('authorization' not in headers for _,_,headers in requests)
        assert page.locator('#presentation-controls,#answer-key-form,.sidebar').count()==0
        result.update(status='passed',page_errors=errors,read_only=True)
    except Exception as error:
        result.update(status='failed',error=str(error),traceback=traceback.format_exc())
        page.screenshot(path=str(OUT/f'projector-signup-failure-{label}.png'),full_page=True)
        raise
    finally:
        context.close()


def check_loopback(browser, origin, report):
    """Only advertise a phone QR from a loopback page with a known shareable origin."""
    context = browser.new_context(viewport={"width": 320, "height": 568})
    page = context.new_page()
    payload = round_payload(team_count=1)
    payload["board"]["settings"]["contest_name"] = "District contest " + "long" * 24
    first = payload["board"]["standings"][0]
    first.update(team_id=1000000, team_name="An unusually long team name", score="1" + "0" * 300)
    requests = []
    page.route("**/api/projector", lambda route: route.fulfill(json=payload))
    page.route("**/api/registration", lambda route: route.fulfill(json=registration(1)))

    def qr(route):
        url = parse_qs(urlsplit(route.request.url).query)["url"][0]
        requests.append(url)
        data = BytesIO()
        qrcode.make(url).save(data, format="PNG")
        route.fulfill(content_type="image/png", body=data.getvalue())

    page.route("**/api/qr?*", qr)
    try:
        page.goto(origin + "/scoreboard")
        expect(page.locator("#projector-local-signup")).to_be_visible()
        expect(page.locator("#projector-registration-toggle")).to_be_hidden()
        assert not requests
        page.route("**/scoreboard", lambda route: route.fulfill(
            content_type="text/html",
            body=route.fetch().text().replace("<head>", '<head><meta name="registration-origin" content="https://classroom.example.test">')
        ))
        for mode in ("round", "final"):
            payload["display"].update(mode=mode, phase="final" if mode == "final" else "ready")
            page.reload()
            page.locator("#projector-registration-toggle").click()
            expect(page.locator("#projector-registration")).to_be_visible()
            assert requests[-1] == "https://classroom.example.test/register"
            expect(page.locator("#projector-registration-link")).to_have_attribute("href", requests[-1])
            board = page.locator("#board-content")
            expect(board).to_have_attribute("tabindex", "0")
            assert board.evaluate("b => b.scrollWidth <= b.clientWidth + 1")
            assert page.evaluate("document.documentElement.scrollHeight <= innerHeight + 1")
            row = board.locator('tr[data-team-id="1000000"]')
            assert row.locator(".board-team-link").bounding_box()["y"] < board.bounding_box()["y"] + board.bounding_box()["height"]
            assert row.locator(".round-team-name,.rank-team-name").bounding_box()["width"] > 60
            assert "".join(row.locator(".exact-board-number").inner_text().replace(",", "").split()) == first["score"]
        report["cases"].append({"status": "passed", "loopback_signup": True, "narrow_extreme_score": True})
    finally:
        context.close()


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    report={'description':'Public Add teams / Hide QR button, real QR decoding and independent score polling; synthetic data only','cases':[]}
    server=SignupFixtureServer(('127.0.0.1',0),StaticHandler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with sync_playwright() as playwright:
            browser=launch_browser(playwright)
            try:
                local=f'http://127.0.0.1:{server.server_port}'
                check_loopback(browser, local, report)
                for width,height in ((1920,1080),(3840,2160)):
                    for mode in ('round','final'):
                        for count in (7,55):
                            run_case(browser,local,{'width':width,'height':height},mode,count,report)
                for mode in ('round','final'):
                    run_case(browser,local,{'width':1280,'height':720},mode,55,report)
                run_case(browser,local,{'width':1920,'height':1080},'round',7,report,initial_qr_failure=True)
                run_case(browser,local,{'width':1920,'height':1080},'round',7,report,delayed_qr=True)
                report['status']='passed'
            finally:browser.close()
    except Exception:
        report['status']='failed';raise
    finally:
        server.shutdown();server.server_close();thread.join(timeout=5)
        (OUT/'projector-signup-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'cases':len(report['cases']),'report':str(OUT/'projector-signup-report.json')}))


if __name__=='__main__':main()
