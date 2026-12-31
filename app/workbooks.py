"""Offline Excel setup, templates and final results."""

import io
import re
import zipfile
from itertools import zip_longest
from xml.etree import ElementTree
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from .database import DEFAULT_SETTINGS
from .scoring import numeric_text

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNPACKED_BYTES = 30 * 1024 * 1024
MAX_XML_ELEMENTS = 250000
MAX_COLUMNS = 32
SHEET_ROW_LIMITS = {"Teams": 2001, "Answers": 101, "Settings": 16}
SPREADSHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
INVALID_XML_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def integer(value, label, minimum=1, maximum=1000000):
    text = str(value).strip()
    if len(text) > 32 or not re.fullmatch(r"\+?[0-9]+", text):
        raise ValueError(f"{label} must be a whole number.")
    try:
        n = int(text)
    except (ValueError, TypeError):
        raise ValueError(f"{label} must be a whole number.") from None
    if not minimum <= n <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return n


def validate_settings(values, current=None):
    result = dict(current or DEFAULT_SETTINGS)
    unknown = set(values) - set(DEFAULT_SETTINGS)
    if unknown:
        raise ValueError(f"Unknown setting: {sorted(unknown)[0]}.")
    for key, value in values.items():
        if key == "contest_name":
            if not isinstance(value, str):
                raise ValueError("Contest name must be text.")
            value = str(value).strip()
            if not value or len(value) > 100 or INVALID_XML_TEXT.search(value):
                raise ValueError("Contest name must have 1 to 100 characters.")
            result[key] = value
        elif key in ("frozen", "numbered_slips"):
            if isinstance(value, bool):
                result[key] = value
            elif str(value).strip().lower() in ("true", "yes", "1", "false", "no", "0"):
                result[key] = str(value).strip().lower() in ("true", "yes", "1")
            else:
                raise ValueError(f"{key} must be true or false.")
        elif key == "ratio_rule":
            if value not in ("floor", "ceil_minus_one"):
                raise ValueError("ratio_rule must be floor or ceil_minus_one.")
            result[key] = value
        else:
            cap = {"question_count": 100, "slip_limit": 500, "base_score": 1000000, "miss_multiplier": 10}[key]
            result[key] = integer(value, key, maximum=cap)
    return result


def safe_text(value):
    if isinstance(value, str):
        value = INVALID_XML_TEXT.sub("\ufffd", value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def add_sheet(book, name, headers, rows, *, literal_text=False):
    sheet = book.create_sheet(name)
    sheet.append(headers)
    for row in rows:
        values = [INVALID_XML_TEXT.sub("\ufffd", value) if isinstance(value, str) else value for value in row] if literal_text else [safe_text(value) for value in row]
        sheet.append(values)
        if literal_text:
            # Explicit string cell types preserve setup text, even an initial '=',
            # without turning user data into an Excel formula.
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="193C36")
        cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 26
    for col in sheet.columns:
        width = min(45, max(14, max(len(str(cell.value or "")) for cell in col) + 2))
        sheet.column_dimensions[col[0].column_letter].width = width
    return sheet


def bytes_for(book):
    target = io.BytesIO()
    book.save(target)
    return target.getvalue()


def template():
    book = Workbook()
    book.remove(book.active)
    add_sheet(book, "Teams", ["Team Number", "Team Name"], [[1, "Pi-Rates"], [2, "Order of Magnitude"]])
    add_sheet(book, "Answers", ["Question", "Answer", "Text"],
              [[i, 10 ** ((i % 6) + 1), f"Replace this practice answer for question {i}"] for i in range(1, 14)])
    add_sheet(book, "Settings", ["Key", "Value"], [[k, v] for k, v in DEFAULT_SETTINGS.items() if k != "frozen"])
    add_sheet(book, "Instructions", ["Setup instructions"], [
        ["Replace all practice teams and answers before a real contest."],
        ["Team Number and Question must be unique positive whole numbers."],
        ["Include an answer for every question from 1 through question_count."],
        ["Answers can use 5k, 1.2m, 3b, 3.5t, 3e9 or ordinary numbers. Use values, not Excel formulas."],
        ["numbered_slips=true requires team slip question minimum maximum."],
        ["Import replaces setup only when no slips have been entered."]])
    return bytes_for(book)


def inspect_archive(data):
    """Bound XML complexity and inspect actual coordinates before openpyxl iterates.

    A tiny zip can declare a million-row sheet or conceal a distant cell behind
    an undersized dimension. Neither may control allocation in the importer.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Workbook must be smaller than 5 MB.")
    stats = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 512 or len({entry.filename for entry in entries}) != len(entries):
            raise ValueError("Workbook contains too many or repeated archive entries.")
        if sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES:
            raise ValueError("The workbook is too large when unpacked.")
        element_count = 0
        for entry in entries:
            if entry.flag_bits & 1:
                raise ValueError("Password-protected workbooks are not supported.")
            if not entry.filename.lower().endswith((".xml", ".rels")):
                continue
            content = archive.read(entry)
            # Removing nulls also recognizes declaration keywords in UTF-16/32.
            if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", content.replace(b"\x00", b""), re.I):
                raise ValueError("Workbook XML must not contain DTD or entity declarations.")
            row_number = column_number = max_row = max_column = 0
            actual_rows = cells = 0
            coordinates = set()
            stack = []
            for event_type, element in ElementTree.iterparse(io.BytesIO(content), events=("start", "end")):
                if event_type == "start":
                    stack.append(element)
                    element_count += 1
                    if len(stack) > 64 or element_count > MAX_XML_ELEMENTS:
                        raise ValueError("Workbook XML is too complex. Copy the setup into a fresh template.")
                    if element.tag == SPREADSHEET_NS + "row":
                        new_row = integer(element.get("r", row_number + 1), "Worksheet row", maximum=1048576)
                        if new_row <= row_number:
                            raise ValueError("Worksheet rows must be unique and in ascending order.")
                        row_number, column_number = new_row, 0
                        max_row = max(max_row, row_number)
                        actual_rows += 1
                    elif element.tag == SPREADSHEET_NS + "c":
                        coordinate = element.get("r")
                        if coordinate:
                            match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", coordinate)
                            if not match:
                                raise ValueError("Worksheet contains an invalid cell coordinate.")
                            column_number = 0
                            for letter in match[1]:
                                column_number = column_number * 26 + ord(letter) - 64
                            cell_row = int(match[2])
                            if cell_row != row_number:
                                raise ValueError("Worksheet cell and row numbers do not agree.")
                        else:
                            column_number += 1
                            cell_row = row_number
                        position = (cell_row, column_number)
                        if position in coordinates:
                            raise ValueError("Worksheet contains a repeated cell coordinate.")
                        coordinates.add(position)
                        max_row, max_column = max(max_row, cell_row), max(max_column, column_number)
                        cells += 1
                else:
                    stack.pop()
                    if stack:
                        stack[-1].remove(element)
                    element.clear()
            stats[entry.filename] = {"max_row": max_row, "max_column": max_column, "rows": actual_rows, "cells": cells}
    return stats


def parse_workbook(data):
    book = formulas = None
    try:
        archive_stats = inspect_archive(data)
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        formulas = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        if len(book.sheetnames) > 32:
            raise ValueError("Workbook may contain at most 32 sheets.")
        lookup = {normalized(name): name for name in book.sheetnames}
        if len(lookup) != len(book.sheetnames):
            raise ValueError("Workbook contains ambiguous sheet names.")

        def rows_for(candidates, required, optional=()):
            names = [lookup[normalized(n)] for n in candidates if normalized(n) in lookup]
            if not names:
                raise ValueError(f"Workbook needs a {candidates[0]} sheet.")
            if len(names) != 1:
                raise ValueError(f"Keep exactly one {candidates[0]} sheet; multiple matching sheets are ambiguous.")
            name = names[0]
            sheet = book[name]
            row_limit = SHEET_ROW_LIMITS[candidates[0]]
            actual = archive_stats.get(sheet._worksheet_path, {})
            if max(sheet.max_row or 0, actual.get("max_row", 0)) > row_limit or max(sheet.max_column or 0, actual.get("max_column", 0)) > MAX_COLUMNS:
                raise ValueError(f"The {name} sheet must fit within {row_limit} rows and {MAX_COLUMNS} columns. Remove unused formatted rows and columns.")
            if actual.get("cells", 0) > row_limit * MAX_COLUMNS:
                raise ValueError(f"The {name} sheet contains too many cells.")
            # Explicit caps protect iteration even when XML dimensions are missing.
            count = max(sheet.max_row or 0, actual.get("max_row", 0), 1)
            width = max(sheet.max_column or 0, actual.get("max_column", 0), 1)
            data_rows = sheet.iter_rows(max_row=count, max_col=width, values_only=False)
            formula_rows = formulas[name].iter_rows(max_row=count, max_col=width, values_only=False)
            raw = []
            for row_number, pair in enumerate(zip_longest(data_rows, formula_rows), 1):
                row, formula_row = pair
                if row is None or formula_row is None:
                    raise ValueError(f"The {name} sheet has inconsistent rows.")
                for cell, formula_cell in zip(row, formula_row):
                    if formula_cell.data_type == "f" and cell.value is None:
                        raise ValueError(f"{name} row {row_number}: formula has no saved value. Paste its calculated value instead.")
                    if cell.data_type == "e":
                        raise ValueError(f"{name} row {row_number}: fix the Excel error before importing.")
                raw.append(tuple(cell.value for cell in row))
            if not raw or not any(value is not None for value in raw[0]):
                raise ValueError(f"The {name} sheet is empty.")
            headers = [normalized(v) for v in raw[0]]
            indexes = {}
            for key, aliases in list(required.items()) + list(optional):
                matches = [i for i, header in enumerate(headers) if header in [normalized(a) for a in aliases]]
                if len(matches) > 1:
                    raise ValueError(f"The {name} sheet has multiple {aliases[0]} columns.")
                index = matches[0] if matches else None
                if index is None and key in required:
                    raise ValueError(f"The {name} sheet needs a {aliases[0]} column.")
                indexes[key] = index
            result = []
            for row_number, row in enumerate(raw[1:], 2):
                if not any(value is not None for value in row):
                    continue
                item = {key: row[index] if index is not None and index < len(row) else None for key, index in indexes.items()}
                result.append(item)
            return result

        teams = rows_for(["Teams", "Roster"], {"id": ["Team Number", "Team ID", "Team", "Number", "ID"], "name": ["Team Name", "Name"]})
        questions = rows_for(["Answers", "Answer Key", "Questions"], {"number": ["Question", "Question Number", "Q", "Number"], "answer": ["Answer", "True Answer", "Value"]}, [("text", ["Text", "Question Text", "Description"])])
        if not teams or len(teams) > 2000:
            raise ValueError("Include between 1 and 2,000 teams.")
        values = {}
        if "settings" in lookup:
            settings_rows = rows_for(["Settings"], {"key": ["Key", "Setting"], "value": ["Value"]})
            aliases = {normalized(key): key for key in DEFAULT_SETTINGS}
            for item in settings_rows:
                key = aliases.get(normalized(item["key"]))
                if not key or key == "frozen":
                    raise ValueError(f"Unsupported workbook setting: {item['key']}.")
                if key in values:
                    raise ValueError(f"Repeated setting: {key}.")
                values[key] = item["value"]
        else:
            values["question_count"] = len(questions)
        settings = validate_settings(values)
        seen = set()
        for team in teams:
            team["id"] = integer(team["id"], "Team number")
            team["name"] = str(team["name"] or "").strip()
            if not team["name"] or len(team["name"]) > 100:
                raise ValueError("Every team needs a name of 1 to 100 characters.")
            if team["id"] in seen:
                raise ValueError(f"Repeated team number: {team['id']}.")
            seen.add(team["id"])
        seen = set()
        for question in questions:
            question["number"] = integer(question["number"], "Question number", maximum=settings["question_count"])
            question["answer"] = numeric_text(question["answer"])
            question["text"] = str(question["text"] or "")[:2000]
            if question["number"] in seen:
                raise ValueError(f"Repeated question number: {question['number']}.")
            seen.add(question["number"])
        if seen != set(range(1, settings["question_count"] + 1)):
            raise ValueError("Include exactly one answer for every question from 1 through question_count.")
        return settings, teams, questions
    except ValueError:
        raise
    except Exception:
        # XML, zip, type and relationship errors are invalid uploads, not server failures.
        raise ValueError("Choose a valid .xlsx workbook. Copy the setup into the template if this file cannot be read.") from None
    finally:
        if book is not None:
            book.close()
        if formulas is not None:
            formulas.close()


def export_workbook(state, audit, events, all_slips, intake=None):
    book = Workbook()
    book.remove(book.active)
    add_sheet(book, "Standings", ["Rank", "Team Number", "Team Name", "Good Answers", "Slips Used", "Score"],
              [[r[k] for k in ("rank", "team_id", "team_name", "good_count", "slips_used", "score")] for r in state["standings"]])
    add_sheet(book, "Slips", ["ID", "Team", "Slip", "Question", "Minimum", "Maximum", "Grader", "Created UTC", "Updated UTC", "Version", "Deleted", "Invalid interval reason"],
              [[r[k] for k in ("id", "team_id", "slip_number", "question", "low", "high", "grader", "created_at", "updated_at", "version", "deleted")] + [r.get("invalid_reason", "")] for r in all_slips])
    add_sheet(book, "Audit", ["Team", "Team Name", "Question", "Counting Slip", "Minimum", "Maximum", "Good", "Ratio"],
              [[team["id"], team["name"], cell["question"], cell.get("slip_number"), cell.get("low"), cell.get("high"), cell.get("good"), cell.get("ratio")]
               for team in audit["teams"] for cell in team["cells"]])
    add_sheet(book, "Answers", ["Question", "Answer", "Text"], [[q["number"], q["answer"], q["text"]] for q in state["questions"]], literal_text=True)
    add_sheet(book, "Teams", ["Team Number", "Team Name"], [[team["id"], team["name"]] for team in state["teams"]], literal_text=True)
    add_sheet(book, "Settings", ["Key", "Value"], [(key, value) for key, value in state["settings"].items() if key != "frozen"], literal_text=True)
    add_sheet(book, "Export Info", ["Key", "Value"], [["Board frozen at export", state["settings"]["frozen"]],
              ["Reimport", "Teams, Answers and Settings can be reused as setup. Reimport does not restore slips, intake, claims, or change history."],
              ["Intake timestamps", "Blank Received UTC means there was no separately recorded paper receipt (direct entry or legacy record)."]])
    if intake is not None:
        add_sheet(book, "Intake", ["ID", "Team", "Slip", "Status", "Source", "Received UTC", "Received by", "Claimed by", "Updated UTC", "Version", "Reason", "Graded Slip ID"],
                  [[item.get(key) for key in ("id", "team_id", "slip_number", "status", "source", "received_at", "received_by", "claimed_by", "updated_at", "version", "reason", "graded_slip_id")] for item in intake])
    add_sheet(book, "Change History", ["ID", "Action", "Slip ID", "Actor", "UTC", "Before", "After"],
              [[event[k] for k in ("id", "action", "slip_id", "actor", "created_at", "before_json", "after_json")] for event in events])
    return bytes_for(book)
