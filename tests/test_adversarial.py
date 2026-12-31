"""Deterministic independent-oracle checks and bounded hostile workbook cases."""

from decimal import Decimal
from fractions import Fraction
from io import BytesIO
import json
import math
import random
import re
import warnings
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from app import workbooks
from app.database import DEFAULT_SETTINGS
from app.scoring import interval, numeric_text, parse_number, standings
from app.workbooks import integer, parse_workbook, validate_settings
from conftest import import_workbook, state, submit, workbook_bytes


def alter_archive(data, member, transform):
    output = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == member:
                content = transform(content.decode("utf-8")).encode("utf-8")
            target.writestr(entry.filename, content)
    return output.getvalue()


def modify_book(mutator):
    book = load_workbook(BytesIO(workbook_bytes()))
    mutator(book)
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def generated_number(rng):
    length = rng.randint(1, 95)
    digits = str(rng.randint(1, 9)) + "".join(str(rng.randrange(10)) for _ in range(length - 1))
    exponent = rng.randint(-100, 99) - length + 1
    suffix = rng.choice(("", "k", "M", "b", "t", "T"))
    shift = {"": 0, "k": 3, "M": 6, "b": 9, "t": 12, "T": 12}[suffix]
    text = digits + f"e{exponent - shift}" + suffix
    if len(text) > 100:
        return generated_number(rng)
    return text, Fraction(int(digits)) * Fraction(10) ** exponent


def test_twenty_thousand_numeric_forms_match_fraction_oracle_and_roundtrip():
    rng = random.Random(731904)
    for _ in range(20000):
        text, reference = generated_number(rng)
        assert Fraction(parse_number(text)) == reference
        canonical = numeric_text(text)
        assert len(canonical) <= 100
        assert Fraction(parse_number(canonical)) == reference
        assert numeric_text(canonical) == canonical


def test_five_thousand_intervals_match_fraction_oracle_for_both_rules():
    rng = random.Random(511702)
    for _ in range(5000):
        left, left_value = generated_number(rng)
        right, right_value = generated_number(rng)
        truth, truth_value = generated_number(rng)
        if left_value > right_value:
            left, right, left_value, right_value = right, left, right_value, left_value
        quotient = right_value / left_value
        for rule, expected in (("floor", math.floor(quotient)), ("ceil_minus_one", math.ceil(quotient) - 1)):
            good, ratio = interval(left, right, truth, rule)
            assert good == (left_value <= truth_value <= right_value)
            assert ratio == expected


@pytest.mark.parametrize("low,high,expected_floor,expected_legacy", [
    ("5", "50", 10, 9), ("5", "51", 10, 10), ("50", "50", 1, 0),
    ("0.1", "0.2999999999999999999999999999999", 2, 2), ("1e-100", "1e100", 10**200, 10**200 - 1),
])
def test_ratio_rules_exact_boundaries(low, high, expected_floor, expected_legacy):
    assert interval(low, high, low, "floor") == (True, expected_floor)
    assert interval(low, high, low, "ceil_minus_one") == (True, expected_legacy)


def test_five_hundred_random_contests_match_independent_ranking_oracle():
    rng = random.Random(99081)
    for _ in range(500):
        question_count, team_count = rng.randint(1, 13), rng.randint(1, 10)
        teams = [{"id": number, "name": f"Team {number}"} for number in range(1, team_count + 1)]
        questions = [{"number": number, "answer": str(rng.randint(1, 500)), "text": ""} for number in range(1, question_count + 1)]
        settings = dict(DEFAULT_SETTINGS, question_count=question_count, base_score=rng.randint(1, 20), miss_multiplier=rng.randint(1, 4), ratio_rule=rng.choice(("floor", "ceil_minus_one")))
        slips = []
        for team in teams:
            for number in range(1, rng.randint(0, 18) + 1):
                question = rng.randint(1, question_count)
                low = rng.randint(1, 300)
                high = rng.randint(low, 600)
                slips.append({"id": len(slips) + 1, "team_id": team["id"], "question": question, "slip_number": number, "low": str(low), "high": str(high)})
        rng.shuffle(slips)
        # Model corrections/deletions by changing or removing random current slips.
        if slips and rng.random() < .5:
            slips.pop(rng.randrange(len(slips)))
        if slips and rng.random() < .5:
            slips[rng.randrange(len(slips))]["high"] = "999"
        expected = []
        for team in teams:
            team_slips = [slip for slip in slips if slip["team_id"] == team["id"]]
            good_count, subtotal = 0, settings["base_score"]
            for question in questions:
                candidates = [slip for slip in team_slips if slip["question"] == question["number"]]
                if not candidates:
                    continue
                counting = sorted(candidates, key=lambda slip: slip["slip_number"])[-1]
                low, high, answer = Fraction(counting["low"]), Fraction(counting["high"]), Fraction(question["answer"])
                if low <= answer <= high:
                    good_count += 1
                    subtotal += math.floor(high / low) if settings["ratio_rule"] == "floor" else math.ceil(high / low) - 1
            expected.append({"team_id": team["id"], "score": subtotal * settings["miss_multiplier"] ** (question_count - good_count), "good_count": good_count, "slips_used": len(team_slips)})
        expected.sort(key=lambda row: (row["score"], row["team_id"]))
        actual, _ = standings(teams, questions, slips, settings)
        for index, (reference, result) in enumerate(zip(expected, actual)):
            assert result["team_id"] == reference["team_id"]
            assert int(result["score"]) == reference["score"]
            assert result["good_count"] == reference["good_count"]
            assert result["slips_used"] == reference["slips_used"]
            assert result["rank"] == next(i + 1 for i, row in enumerate(expected) if row["score"] == reference["score"])


@pytest.mark.parametrize("invalid", [True, False, None, [], {}, "", " ", "1_000", "1,00", "1,,000", "1000,000", "1,000.0,0", "NaN", "sNaN", "INF", "Infinity", "-1", "0", "-0", "1e-101", "1e101", "1e9999999999999999999999999999999", "1e-9999999999999999999999999999999", "１２３", "١٢٣", "1e٢", "1K", "1\x00", "9" * 101])
def test_invalid_numeric_inputs_reject_predictably(invalid):
    with pytest.raises(ValueError):
        parse_number(invalid)


def test_boolean_never_becomes_valid_through_numeric_cache_equality():
    assert parse_number(1.0) == Decimal(1)
    with pytest.raises(ValueError):
        parse_number(True)
    assert interval(1.0, 2.0, 1.0) == (True, 2)
    with pytest.raises(ValueError):
        interval(True, 2.0, 1.0)


@pytest.mark.parametrize("value", [True, False, "1_000", "١٢", "１２", "1.1", "1e2", None, [], "9" * 10000])
def test_identifiers_reject_boolean_unicode_or_noninteger_spellings(value):
    with pytest.raises(ValueError):
        integer(value, "Team")


@pytest.mark.parametrize("value", [None, True, 123, {}, [], "name\ud800", "name\ufffe", "name\uffff", "name\x00"])
def test_contest_name_must_be_text(value):
    with pytest.raises(ValueError):
        validate_settings({"contest_name": value})


@pytest.mark.parametrize("name", ["name\ud800", "name\ufffe", "name\uffff", "name\x00"])
def test_invalid_contest_name_returns_422_without_poisoning_saved_state(contest, name):
    before = state(contest)
    response = contest["client"].put(
        "/api/settings", headers={**contest["admin"], "Content-Type": "application/json"},
        content=json.dumps({"contest_name": name}).encode("ascii"),
    )
    assert response.status_code == 422, response.text
    assert state(contest) == before


def test_export_sanitizes_xml_invalid_text_and_keeps_literal_formulas_inert():
    book = Workbook()
    book.remove(book.active)
    workbooks.add_sheet(book, "Safe", ["Text"], [["bad\x00\ud800\ufffe\uffff"], ["=SUM(1,1)"]])
    workbooks.add_sheet(book, "Literal", ["Text"], [["bad\x00\ud800\ufffe\uffff"], ["=SUM(1,1)"]], literal_text=True)
    loaded = load_workbook(BytesIO(workbooks.bytes_for(book)), data_only=False)
    assert loaded["Safe"]["A2"].value == "bad" + "\ufffd" * 4
    assert loaded["Literal"]["A2"].value == "bad" + "\ufffd" * 4
    assert loaded["Literal"]["A3"].value == "=SUM(1,1)"
    assert loaded["Literal"]["A3"].data_type == "s"
    assert all(cell.data_type != "f" for sheet in loaded for row in sheet for cell in row)


@pytest.mark.parametrize("value", ["round", "ceil", None, True, 1])
def test_ratio_rule_is_explicit_and_validated(value):
    with pytest.raises(ValueError):
        validate_settings({"ratio_rule": value})


def test_legacy_ratio_setting_roundtrips_workbook_and_changes_scores(contest):
    response = import_workbook(contest["client"], contest["admin"], settings={"ratio_rule": "ceil_minus_one"})
    assert response.status_code == 200, response.text
    saved = submit(contest, "1 1 1 100 100")
    assert saved.status_code == 201, saved.text
    assert saved.json()["slip"]["ratio"] == "0"
    assert saved.json()["standing"]["score"] == "40"
    assert state(contest)["standings"][0]["question_results"][0]["ratio"] == "0"


@pytest.mark.parametrize("change", [
    lambda xml: re.sub(r'<dimension ref="[^"]+"', '<dimension ref="A1:XFD1048576"', xml),
    lambda xml: xml.replace('r="2"', 'r="1048576"').replace('r="A2"', 'r="A1048576"').replace('r="B2"', 'r="B1048576"'),
    lambda xml: xml.replace('r="B2"', 'r="XFD2"'),
])
def test_oversized_declared_or_hidden_actual_dimensions_never_iterate_rows(change, monkeypatch):
    data = alter_archive(workbook_bytes(), "xl/worksheets/sheet1.xml", change)
    def forbidden_iteration(*args, **kwargs):
        raise AssertionError("Unbounded worksheet iteration must never occur")
    monkeypatch.setattr(ReadOnlyWorksheet, "iter_rows", forbidden_iteration)
    with pytest.raises(ValueError, match="fit within|ascending"):
        parse_workbook(data)


def test_missing_and_understated_dimensions_use_bounded_actual_coordinates():
    original = workbook_bytes()
    for change in (lambda xml: re.sub(r'<dimension[^>]*/>', "", xml), lambda xml: re.sub(r'<dimension ref="[^"]+"', '<dimension ref="A1:A1"', xml)):
        data = alter_archive(original, "xl/worksheets/sheet1.xml", change)
        _, teams, _ = parse_workbook(data)
        assert len(teams) == 2
        assert teams[1] == {"id": 2, "name": "Order of Magnitude"}


@pytest.mark.parametrize("change", [
    lambda xml: xml[:-15],
    lambda xml: xml.replace('<v>1</v>', '<v>not-a-number</v>', 1),
    lambda xml: xml.replace('r="A2" t="n"', 'r="A2" t="s"').replace('<v>1</v>', '<v>999999</v>', 1),
    lambda xml: xml.replace('r="A2"', 'r="B2"'),
    lambda xml: xml.replace('r="A2"', 'r="A3"'),
    lambda xml: xml.replace('r="A2"', 'r="A99999999999999999999999"'),
    lambda xml: xml.replace('</worksheet>', '<extra>' * 65 + '</extra>' * 65 + '</worksheet>'),
    lambda xml: '<!DOCTYPE worksheet [<!ENTITY test "test">]>' + xml,
])
def test_malformed_xml_and_coordinates_return_validation_errors(change):
    data = alter_archive(workbook_bytes(), "xl/worksheets/sheet1.xml", change)
    with pytest.raises(ValueError):
        parse_workbook(data)


def test_utf16_entity_declaration_is_rejected_before_xml_expansion():
    data = workbook_bytes()
    output = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                content = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE worksheet [<!ENTITY test "test">]>' + content.decode()).encode("utf-16")
            target.writestr(entry.filename, content)
    with pytest.raises(ValueError, match="DTD"):
        parse_workbook(output.getvalue())


@pytest.mark.parametrize("data", [b"", b"not a zip", b"PK\x03\x04", b"<?xml version='1.0'?><workbook/>"])
def test_non_workbooks_fail_as_value_errors(data):
    with pytest.raises(ValueError):
        parse_workbook(data)


@pytest.mark.parametrize("limit", ["MAX_UPLOAD_BYTES", "MAX_UNPACKED_BYTES", "MAX_XML_ELEMENTS"])
def test_upload_and_xml_budgets_are_enforced_before_large_allocation(limit, monkeypatch):
    monkeypatch.setattr(workbooks, limit, 16)
    with pytest.raises(ValueError):
        parse_workbook(workbook_bytes())


def test_duplicate_archive_members_are_rejected():
    output = BytesIO(workbook_bytes())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with ZipFile(output, "a", ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml", "<duplicate/>")
    with pytest.raises(ValueError, match="repeated"):
        parse_workbook(output.getvalue())


@pytest.mark.parametrize("mutator,error", [
    (lambda book: book["Teams"].append([3, "Third", ""]), None),
    (lambda book: book.create_sheet("Roster"), "matching sheets"),
    (lambda book: book.create_sheet("Answer Key"), "matching sheets"),
    (lambda book: book.create_sheet("Te ams"), "ambiguous sheet"),
    (lambda book: book["Teams"].cell(1, 3, "Team ID"), "multiple Team Number"),
    (lambda book: book["Answers"].cell(1, 4, "True Answer"), "multiple Answer"),
    (lambda book: book["Teams"].cell(1, 1, "Unrecognized"), "needs a Team Number"),
    (lambda book: book["Teams"].append(["=1+2", '="Hidden team"']), "formula has no saved value"),
    (lambda book: book["Answers"].cell(2, 2, "#DIV/0!"), "Excel error"),
    (lambda book: book["Settings"].append(["ratio_rule", "floor"]), None),
    (lambda book: book["Settings"].append(["question_count", 3]), "Repeated setting"),
])
def test_sheet_header_and_formula_edge_cases(mutator, error):
    data = modify_book(mutator)
    if error:
        with pytest.raises(ValueError, match=error):
            parse_workbook(data)
    else:
        parse_workbook(data)


def test_cached_formula_value_is_read_without_executing_the_formula():
    data = modify_book(lambda book: book["Answers"].cell(2, 2, "=50+50"))
    data = alter_archive(data, "xl/worksheets/sheet2.xml", lambda xml: re.sub(r"<f>50\+50</f><v(?:\s*/>|></v>)", "<f>50+50</f><v>100</v>", xml))
    _, _, answers = parse_workbook(data)
    assert answers[0]["answer"] == "100"


def test_two_thousand_team_quota_accepts_boundary_and_rejects_overflow():
    data = workbook_bytes(teams=[(number, f"Team {number}") for number in range(1, 2001)])
    assert len(parse_workbook(data)[1]) == 2000
    data = workbook_bytes(teams=[(number, f"Team {number}") for number in range(1, 2002)])
    with pytest.raises(ValueError, match="fit within"):
        parse_workbook(data)


def test_frozen_export_can_be_reimported_as_setup_without_releasing_formulas(contest):
    names = [(1, "=Formula-shaped name"), (2, "'An actual apostrophe")]
    data = workbook_bytes(teams=names)
    # A literal string in XLSX can begin '=' without being a formula.
    book = load_workbook(BytesIO(data))
    book["Teams"]["B2"].data_type = "s"
    stream = BytesIO()
    book.save(stream)
    response = contest["client"].post("/api/import", headers=contest["admin"], files={"file": ("setup.xlsx", stream.getvalue())})
    assert response.status_code == 200, response.text
    assert contest["client"].post("/api/freeze", headers=contest["admin"], json={"frozen": True}).status_code == 200
    exported = contest["client"].get("/api/export", headers=contest["admin"])
    assert exported.status_code == 200
    settings, teams, answers = parse_workbook(exported.content)
    assert settings["frozen"] is False
    assert [(team["id"], team["name"]) for team in teams] == names
    assert len(answers) == 3
    book = load_workbook(BytesIO(exported.content), data_only=False)
    assert all(cell.data_type != "f" for sheet in book for row in sheet for cell in row)
    assert book["Export Info"]["B2"].value is True


def test_malformed_upload_response_is_422_and_existing_contest_is_unchanged(contest):
    before = state(contest)
    data = alter_archive(workbook_bytes(), "xl/worksheets/sheet1.xml", lambda xml: xml[:-15])
    response = contest["client"].post("/api/import", headers=contest["admin"], files={"file": ("malformed.xlsx", data)})
    assert response.status_code == 422, response.text
    assert state(contest) == before
