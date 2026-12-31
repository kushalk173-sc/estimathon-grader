"""Exact trillion shorthand through numeric parsing and saved contest operations."""
from decimal import Decimal, localcontext
from fractions import Fraction
from uuid import uuid4

import pytest

from app.scoring import interval, numeric_text, parse_number
from conftest import import_workbook, state, submit


@pytest.mark.parametrize('source,expected', [
    ('3.5T', '3500000000000'), ('3.5t', '3500000000000'),
    ('.5t', '500000000000'), ('+2T', '2000000000000'),
    ('1,200T', '1200000000000000'), ('2e3t', '2000000000000000'),
    ('2E-3T', '2000000000'), (' 3.5T ', '3500000000000'),
    ('1e88T', '1e100'), ('1e-112t', '1e-100'),
])
def test_trillion_values_are_exact_and_roundtrip(source, expected):
    assert parse_number(source) == Decimal(expected)
    assert parse_number(numeric_text(source)) == Decimal(expected)


def test_trillion_preserves_digits_beyond_decimal_context_precision():
    with localcontext() as context:
        context.prec = 4
        source = '1.000000000000000000000000000001T'
        assert Fraction(parse_number(source)) == Fraction(10**30 + 1, 10**18)
        assert numeric_text(source) == '1000000000000.000000000000000001'
        assert interval('0.1T', '0.29999999999999999999999999999999999T', '0.2T') == (True, 2)


@pytest.mark.parametrize('source', [
    '0T', '-1t', '1e89T', '1e-113T',
    '1.00000000000000000000000000000001e88T',
    '0.99999999999999999999999999999999e-112T',
    '3.5 T', '3 5T', '1TT', '1TB', 'T', 'NaNT', 'InfinityT', '1Q',
])
def test_bad_trillion_values_do_not_relax_numeric_validation(source):
    with pytest.raises(ValueError):
        parse_number(source)


def test_trillion_workbook_grades_corrections_and_equivalent_duplicates(contest):
    response = import_workbook(contest['client'], contest['admin'], answers=[
        (1, '3.5T', 'Trillion estimate'), (2, '.5t', ''), (3, '2e3T', '')])
    assert response.status_code == 200, response.text
    assert [row['answer'] for row in state(contest)['questions']] == [
        '3500000000000', '500000000000', '2000000000000000']

    response = submit(contest, '1 1 1 3.5T 4t')
    assert response.status_code == 201, response.text
    saved = response.json()['slip']
    assert (saved['low'], saved['high'], saved['good'], saved['ratio']) == (
        '3500000000000', '4000000000000', True, '1')
    assert response.json()['standing']['score'] == '44'

    before = state(contest)
    duplicate = submit(contest, '1 2 1 3500B 4e12')
    assert duplicate.status_code == 409, duplicate.text
    assert state(contest) == before

    values = {key: saved[key] for key in ('team_id', 'slip_number', 'question', 'version')}
    values.update(low='3t', high='3.75T')
    response = contest['client'].put(f"/api/slips/{saved['id']}", headers=contest['grader'], json=values)
    assert response.status_code == 200, response.text
    changed = response.json()['slip']
    assert (changed['low'], changed['high'], changed['good']) == ('3000000000000', '3750000000000', True)


def test_trillion_answer_key_update_regrades_and_rejects_overflow_atomically(contest):
    assert submit(contest, '1 1 1 3T 4t').status_code == 201
    before = state(contest)
    key = contest['client'].get('/api/answers', headers=contest['admin']).json()
    headers = {**contest['admin'], 'X-Contest-ID': key['contest_id'], 'Idempotency-Key': uuid4().hex}
    answers = [{'number': 1, 'answer': '3.5t'}, {'number': 2, 'answer': '200'}, {'number': 3, 'answer': '300'}]
    response = contest['client'].put('/api/answers', headers=headers, json={'answers': answers, 'version': key['version']})
    assert response.status_code == 200, response.text
    after = state(contest)
    assert after['teams'] == before['teams']
    assert len(after['slips']) == 1
    assert after['questions'][0]['answer'] == '3500000000000'
    assert after['slips'][0]['good'] is True
    assert after['standings'][0]['score'] == '44'

    key = contest['client'].get('/api/answers', headers=contest['admin']).json()
    answers[0]['answer'] = '1e89T'
    headers['Idempotency-Key'] = uuid4().hex
    response = contest['client'].put('/api/answers', headers=headers, json={'answers': answers, 'version': key['version']})
    assert response.status_code == 422, response.text
    assert state(contest) == after
