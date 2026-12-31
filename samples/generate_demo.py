"""Regenerate the clearly synthetic, 60-team workbook shipped with the app."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


def main():
    workbook = Workbook()
    teams = workbook.active
    teams.title = "Teams"
    teams.append(["Team Number", "Team Name"])
    for number in range(1, 61):
        teams.append([number, f"Practice Team {number:02d}"])
    answers = workbook.create_sheet("Answers")
    answers.append(["Question", "Answer", "Text"])
    for number in range(1, 14):
        answers.append([number, number * 100, f"Synthetic practice question {number} (answer {number * 100})"])
    settings = workbook.create_sheet("Settings")
    settings.append(["Key", "Value"])
    for row in [
        ("contest_name", "Apex Practice Estimathon"), ("question_count", 13), ("slip_limit", 18),
        ("base_score", 10), ("miss_multiplier", 2), ("numbered_slips", True),
    ]:
        settings.append(row)
    for sheet in workbook:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.column_dimensions["A"].width = 24
        sheet.column_dimensions["B"].width = 36
        sheet.column_dimensions["C"].width = 64
        for cell in sheet[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="172F33")
            cell.alignment = Alignment(vertical="center")
        sheet.row_dimensions[1].height = 25
    destination = Path(__file__).with_name("demo-contest.xlsx")
    workbook.save(destination)
    print(destination)


if __name__ == "__main__":
    main()
