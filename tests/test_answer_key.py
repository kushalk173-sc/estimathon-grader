from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import sqlite3

import pytest

from app.database import read, records
from conftest import state, submit


def key_state(contest):
    response = contest['client'].get('/api/answers', headers=contest['admin'])
    assert response.status_code == 200
    return response.json()


def values(count=3, first='100'):
    return [{'number': n, 'answer': first if n == 1 else str(n * 100)} for n in range(1, count + 1)]


def save(contest, answers=None, version=None, headers=None, request_key=None, contest_id=None):
    saved = key_state(contest)
    return contest['client'].put('/api/answers', headers={
        **(headers if headers is not None else contest['admin']),
        'X-Contest-ID': contest_id or saved['contest_id'],
        'Idempotency-Key': request_key or uuid4().hex,
    }, json={'answers': answers if answers is not None else values(), 'version': version or saved['version']})


def test_key_only_accessible_to_admin(contest):
    client = contest['client']
    for headers, status in [({}, 401), (contest['grader'], 403)]:
        assert client.get('/api/answers', headers=headers).status_code == status
        assert save(contest, headers=headers).status_code == status
    public = client.get('/api/registration').json()
    assert 'questions' not in public and 'answers' not in public


def test_empty_key_can_be_entered_without_replacing_real_teams(contest):
    old = state(contest)
    response = contest['client'].post('/api/reset', headers={**contest['admin'], 'X-Contest-ID': old['contest_id']}, json={'confirm': 'RESET CONTEST'})
    assert response.status_code == 200
    current = state(contest)
    for name in ['Real A', 'Real B', 'Real C']:
        r = contest['client'].post('/api/teams', headers={**contest['admin'], 'X-Contest-ID': current['contest_id'], 'Idempotency-Key': uuid4().hex}, json={'name': name})
        assert r.status_code == 201
    before = state(contest)
    assert save(contest, values(13)).status_code == 200
    after = state(contest)
    assert after['teams'] == before['teams']
    assert after['settings'] == before['settings']
    assert after['contest_id'] == before['contest_id']
    assert len(after['questions']) == 13
    assert submit(contest, '1 1 1 90 110').status_code == 201


def test_correction_regrades_and_preserves_records_titles_and_frozen_results(contest):
    assert submit(contest, '1 1 1 90 110').status_code == 201
    before = state(contest)
    assert contest['client'].post('/api/freeze', headers=contest['admin'], json={'frozen': True}).status_code == 200
    frozen = contest['client'].get('/api/scoreboard').json()
    with read(contest['app'].state.db_path) as conn:
        raw_slips = records(conn, 'slips')
    result = save(contest, values(first='5k'))
    assert result.status_code == 200 and result.json()['backed_up']
    after = state(contest)
    assert after['teams'] == before['teams']
    assert [q['text'] for q in after['questions']] == [q['text'] for q in before['questions']]
    assert after['questions'][0]['answer'] == '5000'
    assert after['slips'][0]['good'] is False
    assert after['standings'] != before['standings']
    assert contest['client'].get('/api/scoreboard').json() == frozen
    with read(contest['app'].state.db_path) as conn:
        assert records(conn, 'slips') == raw_slips
        assert conn.execute("SELECT COUNT(*) FROM events WHERE action='answer_key_updated'").fetchone()[0] == 1
    backups = list(Path(contest['app'].state.db_path).parent.glob('backups/*answer-key*.db'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert conn.execute('SELECT answer FROM questions WHERE number=1').fetchone()[0] == '100'


@pytest.mark.parametrize('answer', ['0', '-1', 'NaN', 'Infinity', '1e101', '1e-101', 'nonsense', '', ' '])
def test_bad_answers_never_change_data(contest, answer):
    before = state(contest)
    assert save(contest, values(first=answer)).status_code == 422
    assert state(contest) == before


@pytest.mark.parametrize('answer', [True, 100, 1.2, None, [], {}])
def test_answers_require_explicit_text(contest, answer):
    assert save(contest, values(first=answer)).status_code == 422


@pytest.mark.parametrize('answers', [values(2), values(4), [values()[0]] * 3, [], [{'number': True, 'answer': '100'}]])
def test_complete_unique_question_coverage(contest, answers):
    before = state(contest)
    assert save(contest, answers).status_code == 422
    assert state(contest) == before


def test_replay_has_one_effect_and_stale_editor_is_rejected(contest):
    saved = key_state(contest)
    request_key = uuid4().hex
    first = save(contest, values(first='50'), saved['version'], request_key=request_key)
    assert first.status_code == 200
    after = state(contest)
    replay = save(contest, values(first='50'), saved['version'], request_key=request_key)
    assert replay.json() == first.json()
    assert state(contest) == after
    assert save(contest, values(first='80'), saved['version']).status_code == 409
    assert save(contest, values(first='80'), saved['version'], request_key=request_key).status_code == 409
    assert state(contest) == after


def test_competing_editors_do_not_overwrite_each_other(contest):
    version = key_state(contest)['version']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda first: save(contest, values(first=first), version), ['50', '60']))
    assert sorted(r.status_code for r in results) == [200, 409]


@pytest.mark.parametrize('failure', [OSError('disk full'), sqlite3.DatabaseError('backup unavailable')])
def test_backup_failure_preserves_key_and_grades(contest, monkeypatch, failure):
    before = state(contest)
    def fail(*args):
        raise failure
    monkeypatch.setattr('app.answer_key.snapshot_before_change', fail)
    assert save(contest, values(first='80')).status_code == 503
    assert state(contest) == before


def test_audit_failure_rolls_back_every_change(contest, monkeypatch):
    before = state(contest)
    def fail(*args, **kwargs):
        raise RuntimeError('audit failed')
    monkeypatch.setattr('app.answer_key.event', fail)
    with pytest.raises(RuntimeError, match='audit failed'):
        save(contest, values(first='80'))
    assert state(contest) == before


def test_stale_contest_cannot_receive_old_answer_key(contest):
    old = key_state(contest)
    r = contest['client'].post('/api/reset', headers={**contest['admin'], 'X-Contest-ID': old['contest_id']}, json={'confirm': 'RESET CONTEST'})
    assert r.status_code == 200
    assert save(contest, version=old['version'], contest_id=old['contest_id']).status_code == 409
    assert not state(contest)['questions']


def test_required_mutation_headers_and_no_op(contest):
    saved = key_state(contest)
    for headers in [contest['admin'], {**contest['admin'], 'X-Contest-ID': saved['contest_id']}, {**contest['admin'], 'Idempotency-Key': uuid4().hex}]:
        assert contest['client'].put('/api/answers', headers=headers, json={'answers': values(), 'version': saved['version']}).status_code == 422
    before = state(contest)
    r = save(contest)
    assert r.status_code == 200 and not r.json()['changed']
    assert state(contest) == before
