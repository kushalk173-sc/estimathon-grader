"""Public self-registration uses disposable contests and no real event data."""
from concurrent.futures import ThreadPoolExecutor
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app import main, registration
from app.database import get_meta, read, transaction
from conftest import import_workbook, state, submit


URL = '/api/registration'


def status(contest):
    response = contest['client'].get(URL)
    assert response.status_code == 200
    return response.json()


def headers(contest, *, key=None, contest_id=None):
    return {'X-Contest-ID': contest_id or status(contest)['contest_id'], 'Idempotency-Key': key or uuid4().hex}


def configure(contest, opened, *, request_headers=None, version=None):
    current = status(contest)
    return contest['client'].post(URL + '/settings',
        headers=request_headers or {**contest['admin'], **headers(contest)},
        json={'open': opened, 'version': current['version'] if version is None else version})


def open_signup(contest):
    response = configure(contest, True)
    assert response.status_code == 200, response.text
    return response.json()


def register(contest, name, *, request_headers=None):
    return contest['client'].post(URL,
        headers={**(request_headers if request_headers is not None else headers(contest)), 'Content-Type': 'application/json'},
        content=json.dumps({'name': name}))


def snapshots(contest, tables=('teams', 'questions', 'slips', 'paper_queue', 'sessions', 'events', 'metadata', 'idempotency')):
    with read(contest['app'].state.db_path) as conn:
        return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                for table in tables}


def test_public_status_is_minimal_read_only_and_defaults_closed(contest):
    before = snapshots(contest)
    info = status(contest)
    assert set(info) == {'contest_id', 'contest_name', 'open', 'version', 'team_count', 'capacity', 'remaining'}
    assert info == {'contest_id': state(contest)['contest_id'], 'contest_name': 'Test Estimathon',
                    'open': False, 'version': 0, 'team_count': 2, 'capacity': 56, 'remaining': 54}
    assert snapshots(contest) == before
    response = register(contest, 'Closed team')
    assert response.status_code == 403 and response.headers['X-Registration-Error'] == 'closed'
    assert snapshots(contest) == before
    assert contest['client'].get(URL).headers['cache-control'] == 'no-store'
    assert contest['client'].get('/api/state').status_code == 401


@pytest.mark.parametrize('who,code', [(None, 401), ('grader', 403), ('other', 403)])
def test_only_organizers_control_open_registration(contest, who, code):
    before = snapshots(contest)
    auth = {} if who is None else contest[who]
    response = configure(contest, True, request_headers={**auth, **headers(contest)})
    assert response.status_code == code
    assert snapshots(contest) == before


def test_settings_version_and_replay_are_transactional(contest):
    request_headers = {**contest['admin'], **headers(contest)}
    opened = configure(contest, True, request_headers=request_headers, version=0)
    assert opened.status_code == 200 and opened.json()['version'] == 1
    closed = configure(contest, False)
    assert closed.status_code == 200 and closed.json()['version'] == 2
    before = snapshots(contest)
    replay = configure(contest, True, request_headers=request_headers, version=0)
    assert replay.json() == opened.json() and snapshots(contest) == before
    stale = configure(contest, True, version=1)
    assert stale.status_code == 409 and stale.headers['X-Registration-Error'] == 'version'
    assert status(contest)['open'] is False and snapshots(contest) == before


@pytest.mark.parametrize('body', [
    {}, {'open': True}, {'open': 'true', 'version': 0}, {'open': 1, 'version': 0},
    {'open': True, 'version': True}, {'open': True, 'version': -1},
    {'open': True, 'version': 0, 'capacity': 60},
])
def test_settings_validate_strictly(contest, body):
    before = snapshots(contest)
    response = contest['client'].post(URL + '/settings', headers={**contest['admin'], **headers(contest)}, json=body)
    assert response.status_code == 422 and snapshots(contest) == before


def test_unauthenticated_registration_assigns_number_and_preserves_everything_else(contest):
    assert submit(contest, '1 1 1 50 150').status_code == 201
    contest['client'].post('/api/freeze', headers=contest['admin'], json={'frozen': True})
    open_signup(contest)
    original = state(contest)
    protected = snapshots(contest, ('questions', 'slips', 'paper_queue', 'sessions'))
    public_board = contest['client'].get('/api/scoreboard').json()
    response = register(contest, '  Quantum π  ')
    assert response.status_code == 201 and response.json() == {
        'team': {'id': 3, 'name': 'Quantum π'}, 'contest_id': original['contest_id']}
    assert snapshots(contest, tuple(protected)) == protected
    after = state(contest)
    assert after['teams'] == original['teams'] + [response.json()['team']]
    assert after['questions'] == original['questions'] and after['slips'] == original['slips']
    assert after['settings'] == original['settings']
    assert contest['client'].get('/api/scoreboard').json() == public_board
    with read(contest['app'].state.db_path) as conn:
        record = conn.execute("SELECT * FROM events WHERE action='team_self_registered'").fetchone()
        assert record['actor'] == 'Team registration'
        assert json.loads(record['after_json']) == response.json()['team']
    assert response.headers['cache-control'] == 'no-store'


def test_registration_works_without_answer_key_and_reuses_gaps(contest):
    response = contest['client'].post('/api/reset', headers=contest['admin'], json={'confirm': 'RESET CONTEST'})
    assert response.status_code == 200
    open_signup(contest)
    assert register(contest, 'First').json()['team']['id'] == 1
    assert not state(contest)['questions']
    result = import_workbook(contest['client'], contest['admin'], teams=[(1, 'One'), (3, 'Three'), (1000000, 'Imported')])
    assert result.status_code == 200
    open_signup(contest)
    assert register(contest, 'Gap').json()['team']['id'] == 2
    assert [team['id'] for team in state(contest)['teams']] == [1, 2, 3, 1000000]


@pytest.mark.parametrize('name', ['', '   ', 12, True, None, ['X'], {'name': 'X'}, 'X' * 101,
                                  'X\n', 'X\x00', 'X\x85', 'X\ud800', 'X\ufffe', 'X\uffff'])
def test_invalid_public_names_have_no_side_effects(contest, name):
    open_signup(contest)
    before = snapshots(contest)
    assert register(contest, name).status_code == 422
    assert snapshots(contest) == before


def test_cannot_choose_team_number_or_send_extra_fields(contest):
    open_signup(contest)
    before = snapshots(contest)
    response = contest['client'].post(URL, headers=headers(contest), json={'name': 'X', 'id': 56})
    assert response.status_code == 422 and snapshots(contest) == before


@pytest.mark.parametrize('header,value', [('X-Contest-ID', None), ('Idempotency-Key', None),
                                       ('X-Contest-ID', 'bad'), ('Idempotency-Key', 'short')])
def test_public_requests_require_valid_contest_and_request_keys(contest, header, value):
    open_signup(contest)
    request_headers = headers(contest)
    if value is None:
        request_headers.pop(header)
    else:
        request_headers[header] = value
    before = snapshots(contest)
    assert register(contest, 'Invalid context', request_headers=request_headers).status_code == 422
    assert snapshots(contest) == before


def test_admin_control_requires_both_headers(contest):
    for missing in ('X-Contest-ID', 'Idempotency-Key'):
        request_headers = {**contest['admin'], **headers(contest)}
        request_headers.pop(missing)
        before = snapshots(contest)
        assert configure(contest, True, request_headers=request_headers).status_code == 422
        assert snapshots(contest) == before


@pytest.mark.parametrize('name', ['pi-rates', ' PI-RATES ', 'Ｐｉ－Ｒａｔｅｓ'])
def test_public_duplicate_names_do_not_disclose_existing_team_number(contest, name):
    open_signup(contest)
    before = snapshots(contest)
    response = register(contest, name)
    assert response.status_code == 409 and response.headers['X-Registration-Error'] == 'duplicate'
    assert set(response.json()) == {'detail'} and 'team' not in response.json()
    assert snapshots(contest) == before


def test_duplicate_normalization_collapses_spaces_and_unicode(contest):
    open_signup(contest)
    assert register(contest, 'Café   Crew').status_code == 201
    response = register(contest, 'CAFE\u0301 CREW')
    assert response.status_code == 409 and response.headers['X-Registration-Error'] == 'duplicate'
    assert len(state(contest)['teams']) == 3
    # Organizer registration remains available for deliberately matching names.
    admin = contest['client'].post('/api/teams', headers={**contest['admin'], **headers(contest)}, json={'name': 'Café   Crew'})
    assert admin.status_code == 201 and len(state(contest)['teams']) == 4


def test_literal_names_are_preserved(contest):
    open_signup(contest)
    name = '<img src=x onerror="alert(1)"> 測量者'
    assert register(contest, name).json()['team']['name'] == name


def test_lost_reply_replays_after_close_and_restart(contest):
    open_signup(contest)
    request_headers = headers(contest)
    saved = register(contest, 'Retry', request_headers=request_headers)
    assert saved.status_code == 201
    assert configure(contest, False).status_code == 200
    before = snapshots(contest)
    replay = register(contest, '  Retry  ', request_headers=request_headers)
    assert replay.status_code == 201 and replay.json() == saved.json()
    restarted = main.create_app(contest['app'].state.db_path)
    with TestClient(restarted) as client:
        replay = client.post(URL, headers=request_headers, json={'name': 'Retry'})
    assert replay.status_code == 201 and replay.json() == saved.json()
    assert snapshots(contest) == before


def test_same_key_changed_payload_is_conflict_not_second_team(contest):
    open_signup(contest)
    request_headers = headers(contest)
    assert register(contest, 'Original', request_headers=request_headers).status_code == 201
    before = snapshots(contest)
    response = register(contest, 'Changed', request_headers=request_headers)
    assert response.status_code == 409 and response.headers['X-Registration-Error'] == 'key_conflict'
    assert snapshots(contest) == before


def test_public_keys_do_not_collide_with_authenticated_requests(contest):
    open_signup(contest)
    request_headers = headers(contest)
    assert register(contest, 'Public', request_headers=request_headers).status_code == 201
    response = contest['client'].post('/api/teams', headers={**contest['admin'], **request_headers}, json={'name': 'Organizer'})
    assert response.status_code == 201 and response.json()['team']['id'] == 4


def test_concurrent_retries_create_one_team_and_one_audit_record(contest):
    open_signup(contest)
    request_headers = headers(contest)
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: register(contest, 'One team', request_headers=request_headers), range(8)))
    assert all(response.status_code == 201 for response in responses)
    assert all(response.json() == responses[0].json() for response in responses)
    assert len(state(contest)['teams']) == 3
    with read(contest['app'].state.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE action='team_self_registered'").fetchone()[0] == 1


def test_public_and_organizer_registrations_allocate_unique_numbers(contest):
    open_signup(contest)
    contest_id = status(contest)['contest_id']
    def add(index):
        request_headers = headers(contest, contest_id=contest_id)
        if index % 2:
            return contest['client'].post('/api/teams', headers={**contest['admin'], **request_headers}, json={'name': f'Admin {index}'})
        return register(contest, f'Public {index}', request_headers=request_headers)
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(add, range(20)))
    assert all(response.status_code == 201 for response in responses)
    assert sorted(response.json()['team']['id'] for response in responses) == list(range(3, 23))


def test_last_place_race_and_replay_at_capacity(contest):
    result = import_workbook(contest['client'], contest['admin'], teams=[(i, f'Team {i}') for i in range(1, 56)])
    assert result.status_code == 200
    open_signup(contest)
    requests = [(f'Last {i}', headers(contest)) for i in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda value: register(contest, value[0], request_headers=value[1]), requests))
    assert [response.status_code for response in responses].count(201) == 1
    assert all(response.status_code in (201, 409) for response in responses)
    successful = next(i for i, response in enumerate(responses) if response.status_code == 201)
    assert responses[successful].json()['team']['id'] == 56
    assert status(contest)['remaining'] == 0 and len(state(contest)['teams']) == 56
    before = snapshots(contest)
    replay = register(contest, requests[successful][0], request_headers=requests[successful][1])
    assert replay.status_code == 201 and replay.json() == responses[successful].json()
    assert snapshots(contest) == before


def test_duplicate_race_registers_once(contest):
    open_signup(contest)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda name: register(contest, name), ['Shared Name', 'shared name']))
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert len(state(contest)['teams']) == 3


@pytest.mark.parametrize('replace', ['reset', 'import'])
def test_replacement_closes_registration_and_blocks_old_requests(contest, replace):
    open_signup(contest)
    request_headers = headers(contest)
    assert register(contest, 'Old team', request_headers=request_headers).status_code == 201
    if replace == 'reset':
        assert contest['client'].post('/api/reset', headers=contest['admin'], json={'confirm': 'RESET CONTEST'}).status_code == 200
    else:
        assert import_workbook(contest['client'], contest['admin']).status_code == 200
    info = status(contest)
    assert not info['open'] and info['version'] == 0 and info['contest_id'] != request_headers['X-Contest-ID']
    before = snapshots(contest)
    stale = register(contest, 'Old team', request_headers=request_headers)
    assert stale.status_code == 409 and stale.headers['X-Registration-Error'] == 'stale'
    assert snapshots(contest) == before
    open_signup(contest)
    reused = {**request_headers, 'X-Contest-ID': status(contest)['contest_id']}
    assert register(contest, 'Old team', request_headers=reused).status_code == 409
    if replace == 'reset':
        assert register(contest, 'New team').json()['team']['id'] == 1


def test_settings_from_old_contest_or_revoked_session_are_rejected(contest):
    request_headers = {**contest['admin'], **headers(contest)}
    assert contest['client'].post('/api/reset', headers=contest['admin'], json={'confirm': 'RESET CONTEST'}).status_code == 200
    assert configure(contest, True, request_headers=request_headers, version=0).status_code == 409
    with transaction(contest['app'].state.db_path) as conn:
        conn.execute('DELETE FROM sessions WHERE token=?', (contest['admin']['Authorization'][7:],))
    assert configure(contest, True).status_code == 401
    assert not status(contest)['open']


def test_cross_origin_registration_rejected_without_mutation(contest):
    open_signup(contest)
    before = snapshots(contest)
    response = register(contest, 'Foreign', request_headers={**headers(contest), 'Origin': 'https://elsewhere.invalid'})
    assert response.status_code == 403 and response.headers['X-Registration-Error'] == 'origin'
    assert snapshots(contest) == before
    assert register(contest, 'Direct page', request_headers={**headers(contest), 'Origin': 'http://testserver'}).status_code == 201


def test_busy_limit_is_bounded_and_does_not_block_committed_retries(contest):
    open_signup(contest)
    limiter = contest['app'].state.registration_throttle
    limiter.limit = 1
    request_headers = headers(contest)
    saved = register(contest, 'Saved', request_headers=request_headers)
    assert saved.status_code == 201
    before = snapshots(contest)
    for _ in range(3):
        response = register(contest, 'Another')
        assert response.status_code == 429 and response.headers['retry-after'] == '60'
    assert len(limiter.attempts) == 1 and snapshots(contest) == before
    assert register(contest, 'Saved', request_headers=request_headers).json() == saved.json()
    limiter.attempts[0] -= 61
    assert register(contest, 'After window').status_code == 201


def test_failed_audit_rolls_back_team_and_replay_record(contest, monkeypatch):
    open_signup(contest)
    before = snapshots(contest)
    def broken_event(*args, **kwargs):
        raise RuntimeError('forced audit failure')
    monkeypatch.setattr(registration, 'event', broken_event)
    with pytest.raises(RuntimeError, match='forced audit failure'):
        register(contest, 'Rollback')
    assert snapshots(contest) == before


def test_standalone_page_has_no_staff_script(contest):
    response = contest['client'].get('/register')
    assert response.status_code == 200 and 'register.js' in response.text
    assert '/static/app.js' not in response.text
