"""Exact visible projector totals and pagination, using synthetic public data only."""
from copy import deepcopy
from http.server import ThreadingHTTPServer
import json
import re
import threading
import traceback

from playwright.sync_api import expect, sync_playwright

from projector_check import OUT, StaticHandler, HUGE_SCORE, launch_browser, pump, rank_rows
from projector_round_check import round_payload


def ids(page, mode):
    return page.locator(f'.{"round" if mode == "round" else "rank"}-table tbody tr[data-team-id]').evaluate_all(
        'rows => rows.map(row => Number(row.dataset.teamId))')


def inspect_visible_totals(page, mode, payload):
    table = 'round' if mode == 'round' else 'rank'
    total = 'round-total' if mode == 'round' else 'rank-score'
    rank = 'round-rank' if mode == 'round' else 'rank-position'
    expected = {row['team_id']: row for row in payload['board']['standings']}
    for identifier in ids(page, mode):
        row = page.locator(f'.{table}-table tbody tr[data-team-id="{identifier}"]')
        value = row.locator('.' + total).inner_text()
        assert re.sub(r'[\s,]', '', value) == expected[identifier]['score'], (identifier, value)
        assert not re.search(r'≈|×|[eE][+-]?\d', value), value
        assert row.locator('.' + rank).inner_text().strip() == str(expected[identifier]['rank'])
        if mode == 'round':
            assert row.locator('.round-graded').inner_text().replace(' ', '') == f"{expected[identifier]['slips_used']}/18"
            rendered = row.locator('td[data-question]').evaluate_all(
                'cells=>cells.map(cell=>({question:Number(cell.dataset.question),text:cell.innerText.trim()}))')
            questions = {cell['question']:cell for cell in expected[identifier]['question_results']}
            for cell in rendered:
                question = questions[cell['question']]
                if question['status'] == 'good' and len(question['ratio']) <= 2:
                    assert cell['text'] == question['ratio'], (identifier, cell, question)
    details = page.evaluate("""() => {
      const cells=[...document.querySelectorAll('.round-total,.rank-score')];
      const clips=[];
      const fonts=[];
      for (const cell of cells) {
        const box=cell.getBoundingClientRect();
        const spans=[...cell.querySelectorAll('.exact-board-number>span')];
        if(!spans.length)throw Error('Exact score has no visible digit lines');
        for(const span of spans){
          const range=document.createRange();range.selectNodeContents(span);
          const rect=range.getBoundingClientRect();
          const style=getComputedStyle(span);fonts.push(parseFloat(style.fontSize));
          if(style.visibility!=='visible'||style.display==='none'||Number(style.opacity)===0||
             rect.left<box.left-1.5||rect.right>box.right+1.5||rect.top<box.top-1.5||rect.bottom>box.bottom+1.5)
            clips.push({text:span.innerText,cell:{left:box.left,right:box.right,top:box.top,bottom:box.bottom},
              span:{left:rect.left,right:rect.right,top:rect.top,bottom:rect.bottom}});
        }
      }
      const boxes=[...document.querySelectorAll('.round-list,.round-table,.rank-list,.rank-table')]
        .map(node=>{const b=node.getBoundingClientRect();return {left:b.left,right:b.right,top:b.top,bottom:b.bottom};});
      return {clips,minimumFont:Math.min(...fonts),rows:cells.length,
        overflow:boxes.filter(b=>b.left < -1||b.right>innerWidth+1||b.top < -1||b.bottom>innerHeight+1),
        scrollWidth:document.documentElement.scrollWidth,scrollHeight:document.documentElement.scrollHeight,
        viewportWidth:innerWidth,viewportHeight:innerHeight};
    }""")
    assert not details['clips'], details['clips']
    assert not details['overflow'], details['overflow']
    assert details['scrollWidth'] <= details['viewportWidth'] + 1, details
    assert details['scrollHeight'] <= details['viewportHeight'] + 1, details
    assert details['minimumFont'] >= (25 if details['viewportWidth'] >= 3000 else 14), details
    return details


def all_pages(page, mode, payload):
    expected = [row['team_id'] for row in sorted(payload['board']['standings'], key=lambda r: (r['rank'], r['team_id']))]
    seen, page_sizes, fits = [], [], []
    for _ in range(len(expected) + 1):
        visible = ids(page, mode)
        assert visible and not set(visible).intersection(seen), (visible, seen)
        assert visible == expected[len(seen):len(seen)+len(visible)], (visible, expected)
        fits.append(inspect_visible_totals(page, mode, payload))
        if mode == 'round':
            def visible_questions():
                return page.locator('.round-table tbody tr').first.locator('td[data-question]').evaluate_all(
                    'cells=>cells.map(cell=>Number(cell.dataset.question))')
            first_questions = visible_questions()
            questions_seen = list(first_questions)
            while questions_seen[-1] < 13:
                page.locator('[data-action="round-question-next"]').click()
                current_questions = visible_questions()
                assert current_questions == list(range(questions_seen[-1] + 1, current_questions[-1] + 1))
                assert ids(page, mode) == visible
                questions_seen.extend(current_questions)
                fits.append(inspect_visible_totals(page, mode, payload))
            assert questions_seen == list(range(1, 14))
            while visible_questions() != first_questions:
                page.locator('[data-action="round-question-prev"]').click()
        page_sizes.append(len(visible))
        seen.extend(visible)
        if len(seen) == len(expected):
            break
        next_page = page.locator('[data-action="round-next"]')
        expect(next_page).to_be_visible()
        next_page.click()
    assert seen == expected
    return {'pages':len(page_sizes),'page_sizes':page_sizes,'all_teams_reachable':len(seen),
            'minimum_digit_font':min(item['minimumFont'] for item in fits)}


def run_case(browser, url, viewport, mode, extreme, count, report, *, ten_digit_totals=False):
    payload = round_payload(team_count=count, extreme=extreme)
    if ten_digit_totals:
        for team in payload['board']['standings']:
            team['score'] = '9999999999'
        rank_rows(payload['board']['standings'])
    if extreme:
        next(row for row in payload['board']['standings'] if row['team_id']==55)['score']='9'*299+'1'
        rank_rows(payload['board']['standings'])
    payload['display'].update(mode=mode,phase='ready' if mode=='round' else 'final')
    controller={'payload':payload,'requests':0,'offline':False}
    if count == 3:
        controller['payload'] = deepcopy(payload)
        controller['payload']['board']['standings'] = []
    context=browser.new_context(viewport=viewport)
    page=context.new_page();page.clock.install()
    errors,requests=[],[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('request',lambda request:requests.append((request.method,request.url)))
    def respond(route):
        controller['requests']+=1
        if controller['offline']:route.abort('failed')
        else:route.fulfill(status=200,content_type='application/json',body=json.dumps(controller['payload']))
    page.route('**/api/projector',respond)
    label=f"{mode}-{'extreme' if extreme else 'typical'}-{count}-{viewport['width']}x{viewport['height']}"
    if ten_digit_totals:
        label += '-ten-digit-totals'
    result={'case':label};report['cases'].append(result)
    try:
        page.goto(url+'/scoreboard')
        if count == 3:
            expect(page.locator('.score-empty')).to_be_visible()
            assert page.locator('tr[data-team-id]').count() == 0
            controller['payload'] = payload
            pump(page, controller)
            result['empty_roster_updates_live'] = True
        expect(page.locator('.round-columns' if mode=='round' else '.rank-columns')).to_be_visible()
        if mode=='round':
            expect(page.locator('#projector-clock')).to_have_text('30:00')
            headings=page.locator('.round-table thead').first.locator('th').all_text_contents()
            assert headings[0]=='Rank' and headings[1]=='Team # / Name',headings
            assert page.locator('.round-pending').count()==0
            if viewport['width']>=1920:
                assert page.locator('.round-table').first.locator('thead th').count()==17
        first=ids(page,mode)
        if not extreme:
            assert len(first)==count
        result.update(all_pages(page,mode,payload))
        page.screenshot(path=str(OUT/f'projector-exact-{label}.png'))
        if extreme:
            scores={row['team_id']:row for row in payload['board']['standings']}
            assert scores[2]['score']==HUGE_SCORE and scores[5]['score']==str(int(HUGE_SCORE)+1)
            assert scores[2]['rank']+1==scores[5]['rank']
            result['adjacent_huge_scores_remain_distinct']=True
            # A large total changing by one is visible on its current page.
            controller['payload']=deepcopy(payload)
            team=next(row for row in controller['payload']['board']['standings'] if row['team_id']==55)
            updated_score='9'*299+'3'
            team['score']=updated_score
            pump(page,controller)
            inspect_visible_totals(page,mode,controller['payload'])
            cell=page.locator(f'.{"round" if mode=="round" else "rank"}-table tbody tr[data-team-id="55"] .{"round-total" if mode=="round" else "rank-score"}')
            assert re.sub(r'[\s,]','',cell.inner_text())==updated_score
            result['last_digit_update_visible']=True
            result['three_hundred_digit_total_readable']=True
        assert not errors,errors
        assert all(method=='GET' for method,_ in requests)
        assert all(url.endswith(('/api/projector', '/api/registration')) for _,url in requests if '/api/' in url)
        result.update(status='passed',page_errors=errors)
    except Exception as error:
        result.update(status='failed',error=str(error),traceback=traceback.format_exc())
        page.screenshot(path=str(OUT/f'projector-exact-failure-{label}.png'),full_page=True)
        raise
    finally:
        context.close()


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    report={'description':'Visible exact totals, rank-first projector and readable manual pages; no application database opened','cases':[]}
    server=ThreadingHTTPServer(('127.0.0.1',0),StaticHandler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with sync_playwright() as playwright:
            browser=launch_browser(playwright)
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                for mode in ('round','final'):
                    run_case(browser,url,{'width':1920,'height':1080},mode,False,3,report)
                for width,height in ((1920,1080),(3840,2160)):
                    for mode in ('round','final'):
                        run_case(browser,url,{'width':width,'height':height},mode,False,56,report)
                    for team_count in (56, 60):
                        run_case(browser,url,{'width':width,'height':height},'round',False,team_count,report,ten_digit_totals=True)
                for width,height in ((1280,720),(1920,1080),(3840,2160)):
                    for mode in ('round','final'):
                        run_case(browser,url,{'width':width,'height':height},mode,True,60,report)
                report['status']='passed'
            finally:browser.close()
    except Exception:
        report['status']='failed';raise
    finally:
        server.shutdown();server.server_close();thread.join(timeout=5)
        (OUT/'projector-rank-first-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'cases':len(report['cases']),'report':str(OUT/'projector-rank-first-report.json')}))


if __name__=='__main__':main()
