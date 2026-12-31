"""Offline paper-slip PDFs. Rendering never records or grades a submission."""

from base64 import b64encode
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Lock
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse, Response
import qrcode
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .database import get_meta, read
from .paper_codes import make_code


STATIC = Path(__file__).resolve().parent / "static"
BRANDING = STATIC / "branding"
FONTS = STATIC / "fonts"
MAX_SLIPS = 3000
RENDER_SLOT = BoundedSemaphore(1)
FONT_LOCK = Lock()
REGULAR, BOLD = "SlipNotoSans", "SlipNotoSansBold"
INK, MUTED, RULE = HexColor("#172c33"), HexColor("#465962"), HexColor("#87959b")
PAGE_WIDTH, PAGE_HEIGHT = A4
COLUMNS, ROWS = 2, 4
SLIPS_PER_PAGE = COLUMNS * ROWS
SLIP_WIDTH, SLIP_HEIGHT = PAGE_WIDTH / COLUMNS, PAGE_HEIGHT / ROWS


def prepare_fonts():
    with FONT_LOCK:
        for name, filename in ((REGULAR, "NotoSans-Regular.ttf"), (BOLD, "NotoSans-Bold.ttf")):
            if name not in pdfmetrics.getRegisteredFontNames():
                path = FONTS / filename
                if not path.is_file():
                    raise HTTPException(503, "The PDF fonts are unavailable. Please contact the organizer.")
                pdfmetrics.registerFont(TTFont(name, str(path)))


def printable_text(value, label):
    """Never silently replace an unsupported character with a missing glyph."""
    text = " ".join(str(value).split())
    coverage = pdfmetrics.getFont(REGULAR).face.charToGlyph
    unsupported = next((char for char in text if ord(char) not in coverage), None)
    if unsupported is not None:
        raise HTTPException(422, f"The PDF font cannot display a character in {label} (U+{ord(unsupported):04X}). Use a supported name before saving the PDF.")
    return text


def text_lines(text, font, size, width):
    lines, remaining = [], text
    while remaining:
        count = 0
        for index in range(1, len(remaining) + 1):
            if pdfmetrics.stringWidth(remaining[:index], font, size) > width:
                break
            count = index
        if count == len(remaining):
            lines.append(remaining)
            break
        count = max(1, count)
        space = remaining.rfind(" ", 0, count + 1)
        split = space if space > 0 else count
        lines.append(remaining[:split])
        remaining = remaining[split:].lstrip()
    return lines or [""]


def fitted_lines(text, font, width, size, max_lines=2, minimum=6.5):
    while size >= minimum:
        lines = text_lines(text, font, size, width)
        if len(lines) <= max_lines:
            return lines, size
        size = round(size - .25, 2)
    raise HTTPException(422, "The contest name is too wide for the paper slips. Shorten it before saving the PDF.")


def draw_text(canvas, text, x, baseline, size=8, font=REGULAR, color=INK):
    canvas.setFillColor(color)
    canvas.setFont(font, size)
    canvas.drawString(x, baseline, text)


def draw_wrapped(canvas, layout, x, baseline, font=REGULAR):
    lines, size = layout
    for index, line in enumerate(lines):
        draw_text(canvas, line, x, baseline - index * (size + 1.8), size, font)


def draw_label(canvas, text, x, baseline, color):
    canvas.saveState()
    label = canvas.beginText(x, baseline)
    label.setFont(BOLD, 8.5)
    label.setFillColor(color)
    label.setCharSpace(.4)
    label.textOut(text)
    canvas.drawText(label)
    canvas.restoreState()


def draw_logo(canvas, image, x, y, width, height):
    filename, original_width, original_height = image
    scale = min(width / original_width, height / original_height)
    fitted_width, fitted_height = original_width * scale, original_height * scale
    canvas.drawImage(filename, x + (width - fitted_width) / 2,
                     y + (height - fitted_height) / 2, fitted_width, fitted_height, mask="auto")


def draw_qr(canvas, code, x, y, size=60):
    """Vector modules keep optional codes sharp without retaining raster images."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=1, border=4)
    qr.add_data(code, optimize=0)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    unit = size / len(matrix)
    canvas.setFillColor(white)
    canvas.rect(x, y, size, size, fill=1, stroke=0)
    canvas.setFillColor(black)
    path = canvas.beginPath()
    for row, modules in enumerate(matrix):
        column = 0
        while column < len(modules):
            if not modules[column]:
                column += 1
                continue
            start = column
            while column < len(modules) and modules[column]:
                column += 1
            path.rect(x + start * unit, y + (len(matrix) - row - 1) * unit,
                      (column - start) * unit, unit)
    canvas.drawPath(path, fill=1, stroke=0)


def draw_slip(canvas, settings, contest_id, team, number, x, y, logos, contest_layout, include_codes, trial=False):
    width, height, padding = SLIP_WIDTH, SLIP_HEIGHT, 16
    canvas.saveState()
    canvas.translate(x, y)
    ink, muted, rule = HexColor("#14282b"), HexColor("#465956"), HexColor("#718581")
    draw_logo(canvas, logos[0], padding, height - 42, 27, 26)
    draw_logo(canvas, logos[1], width - 88, height - 42, 72, 26)

    # Ordinary titles share the compact masthead. Long names use the full
    # width below the logos; neither the name nor a writing field is clipped.
    title_lines, title_size = contest_layout
    title = " ".join(title_lines)
    inline_title = pdfmetrics.stringWidth(title, BOLD, 11.5) <= width - 149
    if inline_title:
        draw_text(canvas, title, 53, height - 32, 11.5, BOLD, ink)
        header_bottom = height - 50
    else:
        title_baseline = height - 54
        draw_wrapped(canvas, contest_layout, padding, title_baseline)
        header_bottom = title_baseline - (len(title_lines) - 1) * (title_size + 1.8) - 8
    canvas.setStrokeColor(ink)
    canvas.setLineWidth(.8)
    canvas.line(padding, header_bottom, width - padding, header_bottom)

    # Share one grid and one baseline across the identity row. Both identifiers
    # are prominent; only the slip-limit suffix is secondary.
    column_gap = 16
    column_width = (width - 2 * padding - 2 * column_gap) / 3
    slip_x = padding + column_width + column_gap
    question_x = slip_x + column_width + column_gap
    label_y = header_bottom - (18 if inline_title else 15)
    number_y = label_y - (32 if inline_title else 27)
    team_size = 30 if inline_title else 28
    team_text = str(team["id"])
    while pdfmetrics.stringWidth(team_text, BOLD, team_size) > column_width:
        team_size -= .5
    draw_label(canvas, "TEAM", padding, label_y, muted)
    draw_text(canvas, team_text, padding, number_y, team_size, BOLD, ink)
    draw_label(canvas, "SLIP", slip_x, label_y, muted)
    slip_size = 30 if inline_title else 28
    suffix = f"/ {settings['slip_limit']}"
    while (pdfmetrics.stringWidth(str(number), BOLD, slip_size) + 5 +
           pdfmetrics.stringWidth(suffix, REGULAR, 10)) > column_width:
        slip_size -= .5
    draw_text(canvas, str(number), slip_x, number_y, slip_size, BOLD, ink)
    suffix_x = slip_x + 5 + pdfmetrics.stringWidth(str(number), BOLD, slip_size)
    draw_text(canvas, suffix, suffix_x, number_y, 10, REGULAR, muted)

    draw_label(canvas, "QUESTION", question_x, label_y, muted)
    canvas.setStrokeColor(rule)
    canvas.setLineWidth(.65)
    canvas.line(question_x, number_y, width - padding, number_y)

    # Open writing lines keep the paper uncluttered. QR sheets reserve their
    # own column rather than putting a code inside the handwriting area.
    content_width = width - 2 * padding - (66 if include_codes else 0)
    half = (content_width - column_gap) / 2
    bounds_label_y = number_y - (32 if inline_title else 21)
    bounds_line_y = bounds_label_y - 32
    for offset, label in ((0, "MINIMUM"), (half + column_gap, "MAXIMUM")):
        draw_label(canvas, label, padding + offset, bounds_label_y, ink)
        canvas.setStrokeColor(rule)
        canvas.line(padding + offset, bounds_line_y, padding + offset + half, bounds_line_y)
    if include_codes:
        draw_qr(canvas, make_code(contest_id, team["id"], number), width - padding - 54,
                max(16, bounds_line_y - 12), size=54)
    footer = "TRIAL - discard after testing" if trial else "Use the question’s units. Submit slips in order."
    draw_text(canvas, footer, padding, 16, 7.5, BOLD if trial else REGULAR, muted)
    canvas.restoreState()


def draw_cut_lines(canvas):
    """Continuous internal rules align through the whole stack, without trim waste."""
    canvas.setStrokeColor(HexColor("#aab7bc"))
    canvas.setLineWidth(.35)
    canvas.line(SLIP_WIDTH, 0, SLIP_WIDTH, PAGE_HEIGHT)
    for row in range(1, ROWS):
        y = row * SLIP_HEIGHT
        canvas.line(0, y, PAGE_WIDTH, y)


def render_slips(settings, contest_id, teams, include_codes=False, trial=False):
    prepare_fonts()
    try:
        logos = []
        for name in ("estimathon.png", "apex-fund.png"):
            filename = str(BRANDING / name)
            width, height = ImageReader(filename).getSize()
            # ReportLab caches filenames by path. Passing ImageReader on every
            # slip would rehash millions of image pixels for every appearance.
            logos.append((filename, width, height))
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "The paper-sheet logos are unavailable. Please contact the organizer.") from exc
    contest_name = printable_text(settings["contest_name"], "the contest name")
    contest_layout = fitted_lines(contest_name, REGULAR, SLIP_WIDTH - 32, 7.5, max_lines=3, minimum=7)
    output = BytesIO()
    canvas = Canvas(output, pagesize=A4, pageCompression=1, invariant=1)
    canvas.setTitle("Estimathon trial sheet" if trial else "Estimathon paper slips")
    canvas.setAuthor("Apex Fund")
    canvas.setCreator("Estimathon Grader")
    # A team's slot remains fixed for one complete stack: cutting the pages
    # yields one bundle of slips 1..limit per team. Never fill empty slots with
    # another team's duplicate slips, including the last partial batch.
    teams = sorted(teams, key=lambda team: team["id"])
    for first in range(0, min(len(teams), SLIPS_PER_PAGE) if trial else len(teams), SLIPS_PER_PAGE):
        batch = teams[first:first + SLIPS_PER_PAGE]
        for number in range(1, 2 if trial else settings["slip_limit"] + 1):
            for position, team in enumerate(batch):
                x = position % COLUMNS * SLIP_WIDTH
                y = (ROWS - 1 - position // COLUMNS) * SLIP_HEIGHT
                draw_slip(canvas, settings, contest_id, team, number, x, y,
                          logos, contest_layout, include_codes, trial)
            draw_cut_lines(canvas)
            canvas.showPage()
    canvas.save()
    return output.getvalue()


def install_paper_pdf_routes(app, db_path, admin, ensure_current_contest):
    def generate(team_id, include_codes, x_contest_id, session, paired=False):
        with read(db_path) as conn:
            ensure_current_contest(conn, str(x_contest_id), session["token"])
            settings, contest_id = get_meta(conn, "settings"), get_meta(conn, "contest_id")
            if include_codes and not settings["numbered_slips"]:
                raise HTTPException(409, "Scanner QR codes require numbered-slip mode. Enable it in Contest rules or save without scanner codes.")
            if team_id is None:
                teams = [dict(row) for row in conn.execute("SELECT id FROM teams ORDER BY id")]
            else:
                teams = [dict(row) for row in conn.execute("SELECT id FROM teams WHERE id=?", (team_id,))]
            if not teams:
                raise HTTPException(422, "Choose a team on the current roster before saving paper sheets.")
            if len(teams) * settings["slip_limit"] > MAX_SLIPS:
                raise HTTPException(422, "This file would exceed 3,000 slips. Save one team's PDF at a time.")
        if not RENDER_SLOT.acquire(blocking=False):
            raise HTTPException(503, "Another PDF is being prepared. Please try again in a moment.", headers={"Retry-After": "2"})
        try:
            data = render_slips(settings, contest_id, teams, include_codes)
            trial = render_slips(settings, contest_id, teams, include_codes, trial=True) if paired else None
        finally:
            RENDER_SLOT.release()
        # Rendering can take a moment for a whole event. Recheck the snapshot
        # after that work, so a reset or ended session cannot return old sheets.
        with read(db_path) as conn:
            ensure_current_contest(conn, contest_id, session["token"])
            current_settings = get_meta(conn, "settings")
            current_teams = [dict(row) for row in conn.execute(
                "SELECT id FROM teams ORDER BY id" if team_id is None else "SELECT id FROM teams WHERE id=?",
                () if team_id is None else (team_id,))]
            if current_teams != teams or any(current_settings[key] != settings[key]
                                             for key in ("contest_name", "slip_limit", "numbered_slips")):
                raise HTTPException(409, "The paper-sheet setup changed while the PDF was prepared. Refresh and save it again.")
        scope = f"team-{team_id}" if team_id is not None else "all-teams"
        basename = f"estimathon-slips-{scope}{'-with-qr' if include_codes else ''}"
        return data, trial, basename, contest_id

    @app.get("/api/paper-slips.pdf")
    def paper_slips_pdf(team_id: int | None = Query(default=None, ge=1, le=1000000),
                        include_codes: bool = False, x_contest_id: UUID = Header(...), session=Depends(admin)):
        data, _, basename, contest_id = generate(team_id, include_codes, x_contest_id, session)
        return Response(data, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{basename}.pdf"', "Cache-Control": "no-store",
            "X-Contest-ID": contest_id,
        })

    @app.get("/api/paper-slips-package")
    def paper_slips_package(team_id: int | None = Query(default=None, ge=1, le=1000000),
                            include_codes: bool = False, x_contest_id: UUID = Header(...), session=Depends(admin)):
        data, trial, basename, contest_id = generate(team_id, include_codes, x_contest_id, session, paired=True)
        return JSONResponse({"contest_id": contest_id, "files": [
            {"kind": "trial", "filename": f"{basename}-trial.pdf", "content_base64": b64encode(trial).decode("ascii")},
            {"kind": "full", "filename": f"{basename}.pdf", "content_base64": b64encode(data).decode("ascii")},
        ]}, headers={"Cache-Control": "no-store", "X-Contest-ID": contest_id})
