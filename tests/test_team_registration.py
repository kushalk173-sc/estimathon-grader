"""Name-only team registration against isolated contest databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from app import main
from app.database import get_meta, read, transaction
from conftest import import_workbook, login, state, submit


URL = '/api/teams'
TABLES = ('teams', 'questions', 'slips', 'paper_queue', 'sessions', 'events',
          'metadata', 'idempotency', 'sqlite_sequence')


def headers(contest, key=None, who='admin'):
    return {**contest[who], 'X-Contest-ID': state(contest)['contest_id'],
            'Idempotency-Key': key or uuid4().hex}


def register(contest, name, request_headers=None):
    # JSON escapes allow validation of malformed Unicode without failing in the client.
    return contest['client'].post(URL, headers={**(request_headers or headers(contest)),
                                               'Content-Type': 'application/json'},
                                  content=json.dumps({'name': name}))


def snapshot(contest):
    with read(contest['app'].state.db_path) as conn:
        return {table: [tuple(row) for row in conn.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                for table in TABLES}


def import_roster(contest, ids):
    result = import_workbook(contest['client'], contest['admin'],
                             teams=[(number, f'Existing team {number}') for number in ids])
    assert result.status_code == 200, result.text


def test_empty_contest_registers_from_one_without_an_answer_key(contest):
    reset = contest['client'].post('/api/reset', headers=contest['admin'],
                                    json={'confirm': 'RESET CONTEST'})
    assert reset.status_code == 200
    before = state(contest)
    assert not before['teams'] and not before['questions']
    for number, name in ((1, 'Alpha'), (2, 'Beta'), (3, 'Gamma')):
        response = register(contest, name)
        assert response.status_code == 201, response.text
        assert response.json() == {'team': {'id': number, 'name': name}}
        assert response.headers['cache-control'] == 'no-store'
    after = state(contest)
    assert after['settings'] == before['settings'] and after['contest_id'] == before['contest_id']
    assert not after['questions'] and not after['slips']


def test_gaps_are_filled_without_changing_imported_identifiers(contest):
    import_roster(contest, [1, 3, 56, 1000000])
    before = state(contest)['teams']
    assert register(contest, 'Gap two').json()['team']['id'] == 2
    assert register(contest, 'Gap four').json()['team']['id'] == 4
    after = {row['id']: row for row in state(contest)['teams']}
    assert all(after[row['id']] == row for row in before)


@pytest.mark.parametrize('body', [
    {}, {'name': ''}, {'name': '   '}, {'name': 'x' * 101},
    {'name': None}, {'name': 12}, {'name': True}, {'name': ['A']}, {'name': {'name': 'A'}},
    {'name': 'Valid', 'id': 7}, {'name': 'Valid', 'extra': True},
    {'name': 'A\x00B'}, {'name': '\nA'}, {'name': 'A\t'}, {'name': 'A\x7f'},
    {'name': 'A\x85'}, {'name': 'A\ud800'}, {'name': 'A\ufffe'}, {'name': 'A\uffff'},
])
def test_invalid_names_and_extra_fields_leave_database_unchanged(contest, body):
    request_headers = {**headers(contest), 'Content-Type': 'application/json'}
    before = snapshot(contest)
    response = contest['client'].post(URL, headers=request_headers, content=json.dumps(body))
    assert response.status_code == 422, response.text
    assert snapshot(contest) == before


def test_names_are_trimmed_and_preserved_as_literal_unicode(contest):
    name = '  Équipe π — 測量者 <script>alert(1)</script>  '
    response = register(contest, name)
    assert response.status_code == 201
    assert response.json()['team']['name'] == name.strip()
    assert state(contest)['teams'][-1] == response.json()['team']
    assert register(contest, '  ' + 'W' * 100 + '  ').status_code == 201


def test_formula_like_name_remains_literal_in_export(contest):
    name = '=1+1'
    result = register(contest, name)
    assert result.status_code == 201
    exported = contest['client'].get('/api/export', headers=contest['admin'])
    workbook = load_workbook(BytesIO(exported.content), data_only=False)
    values = list(workbook['Teams'].iter_rows(min_row=2))
    row = next(row for row in values if row[0].value == result.json()['team']['id'])
    assert row[1].value == name and row[1].data_type == 's'
    assert all(cell.data_type != 'f' for sheet in workbook for row in sheet for cell in row)


@pytest.mark.parametrize('who,expected', [(None, 401), ('grader', 403), ('other', 403)])
def test_registration_is_organizer_only(contest, who, expected):
    request_headers = headers(contest)
    if who is None:
        request_headers.pop('Authorization')
    else:
        request_headers.update(contest[who])
    before = snapshot(contest)
    assert register(contest, 'Forbidden', request_headers).status_code == expected
    assert snapshot(contest) == before


@pytest.mark.parametrize('header,value,expected', [
    ('X-Contest-ID', None, 422), ('X-Contest-ID', '', 422), ('X-Contest-ID', 'bad', 422),
    ('X-Contest-ID', str(uuid4()), 409), ('Idempotency-Key', None, 422),
    ('Idempotency-Key', '', 422), ('Idempotency-Key', 'short', 422),
    ('Idempotency-Key', 'bad key with spaces', 422), ('Idempotency-Key', 'a' * 129, 422),
])
def test_current_contest_and_valid_request_key_are_required(contest, header, value, expected):
    request_headers = headers(contest)
    if value is None:
        request_headers.pop(header)
    else:
        request_headers[header] = value
    before = snapshot(contest)
    assert register(contest, 'Invalid context', request_headers).status_code == expected
    assert snapshot(contest) == before


def test_retries_return_original_team_once_including_after_restart(contest):
    request_headers = headers(contest)
    first = register(contest, '  Replayed  ', request_headers)
    assert first.status_code == 201
    before = snapshot(contest)
    replay = register(contest, 'Replayed', request_headers)
    assert replay.status_code == 201 and replay.json() == first.json()
    assert snapshot(contest) == before
    reopened = main.create_app(contest['app'].state.db_path)
    with TestClient(reopened) as client:
        response = client.post(URL, headers=request_headers, json={'name': 'Replayed'})
        assert response.status_code == 201 and response.json() == first.json()
    assert snapshot(contest) == before
    assert register(contest, 'Different', request_headers).status_code == 409
    assert snapshot(contest) == before


def test_same_name_can_be_registered_by_distinct_requests(contest):
    first, second = register(contest, 'Same name'), register(contest, 'Same name')
    assert first.status_code == second.status_code == 201
    assert first.json()['team'] == {'id': 3, 'name': 'Same name'}
    assert second.json()['team'] == {'id': 4, 'name': 'Same name'}


def test_concurrent_retries_allocate_one_number_and_one_audit_event(contest):
    request_headers = headers(contest)
    before = state(contest)
    with ThreadPoolExecutor(max_workers=6) as workers:
        responses = list(workers.map(lambda _: register(contest, 'One operation', request_headers), range(6)))
    assert all(response.status_code == 201 for response in responses)
    assert all(response.json() == responses[0].json() for response in responses)
    after = state(contest)
    assert len(after['teams']) == len(before['teams']) + 1
    assert after['revision'] == before['revision'] + 1
    with read(contest['app'].state.db_path) as conn:
        audit = conn.execute("SELECT * FROM events WHERE action='team_added'").fetchall()
        assert len(audit) == 1
        assert json.loads(audit[0]['after_json']) == responses[0].json()['team']
        assert conn.execute('SELECT COUNT(*) FROM idempotency').fetchone()[0] == 1


def test_simultaneous_organizers_receive_unique_team_numbers(contest):
    organizer_two = login(contest['client'], 'Second organizer', contest['app'].state.admin_code)
    generation = state(contest)['contest_id']
    requests = [({**(contest['admin'] if i % 2 else organizer_two),
                  'X-Contest-ID': generation, 'Idempotency-Key': uuid4().hex}, f'Concurrent {i}')
                for i in range(12)]
    with ThreadPoolExecutor(max_workers=6) as workers:
        responses = list(workers.map(lambda entry: register(contest, entry[1], entry[0]), requests))
    assert all(response.status_code == 201 for response in responses)
    assert sorted(response.json()['team']['id'] for response in responses) == list(range(3, 15))
    assert len({response.json()['team']['name'] for response in responses}) == 12


def test_last_place_is_atomic_and_replay_still_works_at_capacity(contest):
    import_roster(contest, range(1, 56))
    generation = state(contest)['contest_id']
    requests = [({**contest['admin'], 'X-Contest-ID': generation, 'Idempotency-Key': uuid4().hex},
                 f'Last place {i}') for i in range(4)]
    with ThreadPoolExecutor(max_workers=4) as workers:
        responses = list(workers.map(lambda entry: register(contest, entry[1], entry[0]), requests))
    assert sorted(response.status_code for response in responses) == [201, 409, 409, 409]
    winning = next(i for i, response in enumerate(responses) if response.status_code == 201)
    assert responses[winning].json()['team']['id'] == 56
    before = snapshot(contest)
    replay = register(contest, requests[winning][1], requests[winning][0])
    assert replay.status_code == 201 and replay.json() == responses[winning].json()
    assert snapshot(contest) == before
    assert register(contest, 'Over the limit').status_code == 409
    assert snapshot(contest) == before
    assert len(state(contest)['teams']) == 56


def test_imported_large_rosters_remain_supported_but_cannot_register_more(contest):
    import_roster(contest, range(1, 61))
    before = snapshot(contest)
    response = register(contest, 'No further signup')
    assert response.status_code == 409 and '56' in response.json()['detail']
    assert snapshot(contest) == before


def test_registration_during_grading_preserves_scores_and_frozen_snapshots(contest):
    assert submit(contest, '1 1 1 99 101').status_code == 201
    assert contest['client'].post('/api/freeze', headers=contest['admin'], json={'frozen': True}).status_code == 200
    before = state(contest)
    rows_before = snapshot(contest)
    frozen = contest['client'].get('/api/scoreboard').json()
    with read(contest['app'].state.db_path) as conn:
        protected = {key: get_meta(conn, key) for key in
                     ('settings', 'contest_id', 'frozen_board', 'frozen_results', 'admin_code', 'grader_code')}
    response = register(contest, 'Late arrival')
    assert response.status_code == 201
    after = state(contest)
    rows_after = snapshot(contest)
    for table in ('questions', 'slips', 'paper_queue', 'sessions'):
        assert rows_after[table] == rows_before[table]
    assert rows_after['events'][:-1] == rows_before['events']
    with read(contest['app'].state.db_path) as conn:
        assert {key: get_meta(conn, key) for key in protected} == protected
    assert after['teams'][:-1] == before['teams']
    assert after['slips'] == before['slips']
    scores = {row['team_id']: row['score'] for row in after['standings']}
    assert all(scores[row['team_id']] == row['score'] for row in before['standings'])
    assert contest['client'].get('/api/scoreboard').json()['standings'] == frozen['standings']
    assert contest['client'].post('/api/freeze', headers=contest['admin'], json={'frozen': False}).status_code == 200
    assert response.json()['team']['id'] in {row['team_id'] for row in contest['client'].get('/api/scoreboard').json()['standings']}


def test_old_registration_retries_cannot_repopulate_a_reset_contest(contest):
    request_headers = headers(contest)
    assert register(contest, 'Old round', request_headers).status_code == 201
    assert contest['client'].post('/api/reset', headers=contest['admin'], json={'confirm': 'RESET CONTEST'}).status_code == 200
    before = snapshot(contest)
    assert register(contest, 'Old round', request_headers).status_code == 409
    new_key_old_round = {**request_headers, 'Idempotency-Key': uuid4().hex}
    assert register(contest, 'Stale new operation', new_key_old_round).status_code == 409
    assert snapshot(contest) == before
    assert register(contest, 'New round').json()['team']['id'] == 1


def test_session_revoked_between_authentication_and_write_is_rejected(contest, monkeypatch):
    request_headers = headers(contest)
    token = request_headers['Authorization'].removeprefix('Bearer ')
    original = main.transaction
    after_revocation = []

    @contextmanager
    def revoke_then_enter(path):
        with transaction(path) as conn:
            conn.execute('DELETE FROM sessions WHERE token=?', (token,))
        after_revocation.append(snapshot(contest))
        with original(path) as conn:
            yield conn

    monkeypatch.setattr(main, 'transaction', revoke_then_enter)
    assert register(contest, 'Revoked organizer', request_headers).status_code == 401
    assert snapshot(contest) == after_revocation[0]


def test_failed_audit_write_rolls_back_team_number_and_retry_record(contest, monkeypatch):
    request_headers = headers(contest)
    before = snapshot(contest)

    def fail_audit(*args, **kwargs):
        raise sqlite3.OperationalError('simulated full disk after team insert')

    with monkeypatch.context() as patch:
        patch.setattr(main, 'event', fail_audit)
        assert register(contest, 'Retry after failure', request_headers).status_code == 503
    assert snapshot(contest) == before
    response = register(contest, 'Retry after failure', request_headers)
    assert response.status_code == 201
    assert response.json()['team']['id'] == 3
