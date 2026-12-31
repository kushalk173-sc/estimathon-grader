"""Direct sheet downloads preserve paper identities without touching the contest."""

from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import base64
import re
from threading import Event
from uuid import uuid4

from pypdf import PdfReader
import pymupdf
import pytest

from app import paper_pdf
from app.database import get_meta, read, set_meta, transaction
from app.paper_codes import make_code
from conftest import import_workbook, state, submit


def headers(contest, who="admin"):
    return {**contest[who], "X-Contest-ID": state(contest)["contest_id"]}


def download(contest, query="", who="admin"):
    return contest["client"].get("/api/paper-slips.pdf" + query, headers=headers(contest, who))


def package(contest, query="", who="admin"):
    return contest["client"].get("/api/paper-slips-package" + query, headers=headers(contest, who))


def package_files(response):
    assert response.status_code == 200, response.text[:300]
    body = response.json()
    assert [file["kind"] for file in body["files"]] == ["trial", "full"]
    assert len({file["filename"] for file in body["files"]}) == 2
    assert all(file["filename"].endswith(".pdf") for file in body["files"])
    result = {file["kind"]: base64.b64decode(file["content_base64"], validate=True) for file in body["files"]}
    assert all(data.startswith(b"%PDF-") for data in result.values())
    return result


def assert_cut_stack(data, team_ids, slip_limit, trial=False):
    """Virtually cut every page at A4 halves/quarters, then inspect each pile."""
    width, height = 210 / 25.4 * 72, 297 / 25.4 * 72
    groups = [team_ids[offset:offset + 8] for offset in range(0, len(team_ids), 8)]
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert len(document) == (1 if trial else len(groups) * slip_limit)
        for group_index, group in enumerate(groups[:1] if trial else groups):
            piles = [[] for _ in range(8)]
            for slip_number in range(1, (1 if trial else slip_limit) + 1):
                page = document[group_index * slip_limit + slip_number - 1]
                assert page.rect.width == pytest.approx(width, abs=.001)
                assert page.rect.height == pytest.approx(height, abs=.001)
                for slot in range(8):
                    left, top = slot % 2 * width / 2, slot // 2 * height / 4
                    cell = pymupdf.Rect(left + .1, top + .1, left + width / 2 - .1, top + height / 4 - .1)
                    text = page.get_text(clip=cell)
                    teams = re.findall(r"\bTEAM\s+(\d+)\b", text)
                    slips = re.findall(r"\bSLIP\s+(\d+)\b", text)
                    if slot < len(group):
                        assert teams == [str(group[slot])], (group_index, slip_number, slot, text)
                        assert slips == [str(slip_number)], (group_index, slip_number, slot, text)
                        assert all(label in text for label in ("QUESTION", "MINIMUM", "MAXIMUM"))
                        if trial:
                            assert "TRIAL" in text
                        else:
                            assert "TRIAL" not in text
                        piles[slot].append((group[slot], slip_number))
                    else:
                        assert not teams and not slips and not text.strip(), text
            for slot, team in enumerate(group):
                assert piles[slot] == [(team, number) for number in range(1, (1 if trial else slip_limit) + 1)]


def assert_edge_to_edge_cut_grid(data):
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[0]
        width, height = page.rect.width, page.rect.height
        lines = [item for path in page.get_drawings() for item in path["items"] if item[0] == "l"]
        points = [(round(item[1].x, 2), round(item[1].y, 2), round(item[2].x, 2), round(item[2].y, 2)) for item in lines]
        def has_line(x1, y1, x2, y2):
            return any(all(abs(actual - expected) < .02 for actual, expected in zip(line, (x1, y1, x2, y2))) or
                       all(abs(actual - expected) < .02 for actual, expected in zip(line, (x2, y2, x1, y1))) for line in points)
        assert has_line(width / 2, 0, width / 2, height)
        for row in range(1, 4):
            assert has_line(0, height * row / 4, width, height * row / 4)


def reader(response):
    assert response.status_code == 200, response.text[:300] if response.status_code != 200 else ""
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    return PdfReader(BytesIO(response.content))


def set_settings(contest, **changes):
    with transaction(contest["app"].state.db_path) as conn:
        settings = get_meta(conn, "settings")
        settings.update(changes)
        set_meta(conn, "settings", settings)


def test_single_team_pdf_keeps_one_fixed_slot_per_sheet_with_both_real_logos(contest):
    set_settings(contest, slip_limit=18)
    before = state(contest)
    response = download(contest, "?team_id=1")
    pdf = reader(response)
    assert len(pdf.pages) == 18
    assert response.headers["content-disposition"] == 'attachment; filename="estimathon-slips-team-1.pdf"'
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-contest-id"] == before["contest_id"]
    for page in pdf.pages:
        assert float(page.mediabox.width) == pytest.approx(595.2756, abs=.001)
        assert float(page.mediabox.height) == pytest.approx(841.8898, abs=.001)
        text = page.extract_text()
        assert text.count("TEAM") == 1 and text.count("SLIP") == 1
        assert re.findall(r"TEAM\s+(\d+)\s+SLIP", text) == ["1"]
        assert text.count("MINIMUM") == 1 and text.count("MAXIMUM") == 1
        assert "Order of Magnitude" not in text
        assert "Pi-Rates" not in text
        assert "Print paper slips" not in text and "Save as PDF" not in text
        images = list(page.images)
        assert {(image.image.width, image.image.height) for image in images} == {(1121, 1200), (614, 313)}
        logo_draws = [operands for operands, op in page.get_contents().operations if op == b"Do"]
        assert len(logo_draws) == 2
    assert_cut_stack(response.content, [1], 18)
    assert_edge_to_edge_cut_grid(response.content)
    assert state(contest) == before


def test_partial_batch_leaves_unused_slots_blank(contest):
    response = download(contest)
    pdf = reader(response)
    assert len(pdf.pages) == 4
    first, second = [page.extract_text() for page in pdf.pages[:2]]
    assert first.count("TEAM") == second.count("TEAM") == 2
    assert re.findall(r"TEAM\s+(\d+)\s+SLIP", first) == ["1", "2"]
    assert re.findall(r"TEAM\s+(\d+)\s+SLIP", second) == ["1", "2"]
    assert "Pi-Rates" not in first and "Order of Magnitude" not in second
    assert_cut_stack(response.content, [1, 2], 4)


@pytest.mark.parametrize("slip_limit", [1, 5, 18])
def test_noncontiguous_roster_cut_stacks_use_sorted_fixed_slots(contest, slip_limit):
    team_ids = [3, 7, 12, 41, 52, 80, 91, 105, 300, 902, 1000000]
    imported = import_workbook(contest["client"], contest["admin"],
                               teams=[(number, f"Private team {number}") for number in reversed(team_ids)],
                               settings={"slip_limit": slip_limit})
    assert imported.status_code == 200
    response = package(contest)
    files = package_files(response)
    assert_cut_stack(files["full"], team_ids, slip_limit)
    assert_cut_stack(files["trial"], team_ids, slip_limit, trial=True)
    assert_edge_to_edge_cut_grid(files["full"])
    assert_edge_to_edge_cut_grid(files["trial"])


def test_package_contains_one_page_trial_and_complete_pdf_without_mutations(contest):
    before = state(contest)
    response = package(contest)
    files = package_files(response)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-contest-id"] == before["contest_id"]
    assert response.json()["contest_id"] == before["contest_id"]
    assert_cut_stack(files["trial"], [1, 2], 4, trial=True)
    assert_cut_stack(files["full"], [1, 2], 4)
    # The test page must leave the real writing fields and logos in the same positions.
    with pymupdf.open(stream=files["trial"], filetype="pdf") as trial, pymupdf.open(stream=files["full"], filetype="pdf") as full:
        for label in ("TEAM", "SLIP", "QUESTION", "MINIMUM", "MAXIMUM"):
            assert [word[:4] for word in trial[0].get_text("words") if word[4] == label] == [
                word[:4] for word in full[0].get_text("words") if word[4] == label]
        assert [info["bbox"] for info in trial[0].get_image_info()] == [info["bbox"] for info in full[0].get_image_info()]
    combined = "\n".join(page.extract_text() for content in files.values() for page in PdfReader(BytesIO(content)).pages)
    assert "Pi-Rates" not in combined and "Order of Magnitude" not in combined
    assert state(contest) == before


def test_optional_codes_use_same_contest_team_and_slip_identity(contest, monkeypatch):
    seen = []
    original = paper_pdf.draw_qr

    def capture(canvas, code, *args, **kwargs):
        seen.append(code)
        return original(canvas, code, *args, **kwargs)

    monkeypatch.setattr(paper_pdf, "draw_qr", capture)
    before = state(contest)
    reader(download(contest, "?team_id=1&include_codes=true"))
    assert seen == [make_code(before["contest_id"], 1, n) for n in range(1, 5)]
    seen.clear()
    reader(download(contest, "?team_id=1"))
    assert seen == []
    assert state(contest) == before
    with read(contest["app"].state.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM paper_queue").fetchone()[0] == 0


@pytest.mark.parametrize("fetch,path", [(download, "/api/paper-slips.pdf"), (package, "/api/paper-slips-package")])
def test_only_organizers_can_download_sheets(contest, fetch, path):
    assert fetch(contest, who="grader").status_code == 403
    assert contest["client"].get(path).status_code == 401


@pytest.mark.parametrize("query", ["?team_id=0", "?team_id=-1", "?team_id=1000001", "?team_id=abc", "?team_id=1.5", "?team_id=999", "?include_codes=unknown"])
@pytest.mark.parametrize("fetch", [download, package])
def test_invalid_requests_do_not_change_the_contest(contest, query, fetch):
    before = state(contest)
    assert fetch(contest, query).status_code == 422
    assert state(contest) == before


@pytest.mark.parametrize("path", ["/api/paper-slips.pdf", "/api/paper-slips-package"])
def test_contest_guard_is_required_and_rejects_stale_sheets(contest, path):
    client = contest["client"]
    assert client.get(path, headers=contest["admin"]).status_code == 422
    bad = {**contest["admin"], "X-Contest-ID": "invalid"}
    assert client.get(path, headers=bad).status_code == 422
    stale = {**contest["admin"], "X-Contest-ID": str(uuid4())}
    assert client.get(path, headers=stale).status_code == 409


@pytest.mark.parametrize("fetch", [download, package])
def test_receive_order_mode_allows_manual_sheets_but_not_codes(contest, fetch):
    set_settings(contest, numbered_slips=False)
    assert fetch(contest, "?team_id=1").status_code == 200
    assert fetch(contest, "?team_id=1&include_codes=true").status_code == 409


@pytest.mark.parametrize("fetch", [download, package])
def test_missing_logo_fails_explicitly_and_releases_render_slot(contest, monkeypatch, tmp_path, fetch):
    with monkeypatch.context() as patch:
        patch.setattr(paper_pdf, "BRANDING", tmp_path)
        response = fetch(contest)
        assert response.status_code == 503
        assert "logos" in response.json()["detail"]
    assert fetch(contest).status_code == 200


@pytest.mark.parametrize("fetch", [download, package])
def test_busy_renderer_returns_retryable_error_without_writes(contest, fetch):
    before = state(contest)
    assert paper_pdf.RENDER_SLOT.acquire(blocking=False)
    try:
        response = fetch(contest)
        assert response.status_code == 503
        assert response.headers["retry-after"] == "2"
    finally:
        paper_pdf.RENDER_SLOT.release()
    assert state(contest) == before
    assert fetch(contest).status_code == 200


def test_contest_text_is_literal_unicode_and_team_names_are_omitted(contest):
    response = import_workbook(contest["client"], contest["admin"], teams=[(1, "測量者")],
                               settings={"contest_name": "Apex π — Δ Команда <script>"})
    assert response.status_code == 200
    text = reader(download(contest)).pages[0].extract_text()
    assert "Apex π — Δ Команда <script>" in text
    assert "測量者" not in text
    set_settings(contest, contest_name="測量者")
    response = download(contest)
    assert response.status_code == 422
    assert "U+6E2C" in response.json()["detail"]


def test_maximum_width_contest_name_and_ids_are_not_truncated(contest):
    with transaction(contest["app"].state.db_path) as conn:
        conn.execute("DELETE FROM teams")
        conn.execute("INSERT INTO teams(id,name) VALUES(?,?)", (1000000, "W" * 100))
    set_settings(contest, contest_name="W" * 100, slip_limit=500)
    pdf = reader(download(contest, "?team_id=1000000"))
    assert len(pdf.pages) == 500
    final_text = pdf.pages[-1].extract_text()
    assert final_text.count("1000000") == 1
    assert sum(len(line) for line in final_text.splitlines() if set(line) == {"W"}) == 100
    assert "500" in final_text


@pytest.mark.parametrize("fetch", [download, package])
def test_all_team_pdf_limit_checked_before_rendering(contest, monkeypatch, fetch):
    set_settings(contest, slip_limit=500)
    with transaction(contest["app"].state.db_path) as conn:
        conn.executemany("INSERT INTO teams VALUES (?,?)", [(n, f"Team {n}") for n in range(3, 8)])
    monkeypatch.setattr(paper_pdf, "render_slips", lambda *args, **kwargs: pytest.fail("Oversized document reached renderer"))
    response = fetch(contest)
    assert response.status_code == 422 and "3,000" in response.json()["detail"]


@pytest.mark.parametrize("change,expected", [("contest", 409), ("session", 401), ("setup", 409), ("roster", 409)])
@pytest.mark.parametrize("fetch", [download, package])
def test_render_races_never_return_stale_sheets(contest, monkeypatch, change, expected, fetch):
    original = paper_pdf.render_slips

    changed = False

    def render_then_change(*args, **kwargs):
        nonlocal changed
        data = original(*args, **kwargs)
        if changed:
            return data
        changed = True
        with transaction(contest["app"].state.db_path) as conn:
            if change == "contest":
                set_meta(conn, "contest_id", str(uuid4()))
            elif change == "session":
                token = contest["admin"]["Authorization"].removeprefix("Bearer ")
                conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            elif change == "setup":
                settings = get_meta(conn, "settings")
                set_meta(conn, "settings", {**settings, "contest_name": "New name"})
            else:
                conn.execute("INSERT INTO teams(id,name) VALUES(3,'New team')")
        return data

    monkeypatch.setattr(paper_pdf, "render_slips", render_then_change)
    assert fetch(contest).status_code == expected


def test_full_sixty_team_event_has_144_cut_stack_pages_and_no_private_data(contest):
    imported = import_workbook(contest["client"], contest["admin"],
                               teams=[(n, f"Practice Team {n:02d}") for n in range(1, 61)],
                               settings={"slip_limit": 18})
    assert imported.status_code == 200
    before = state(contest)
    response = download(contest)
    pdf = reader(response)
    assert len(pdf.pages) == 144
    assert len(response.content) < 2_000_000
    assert re.findall(r"TEAM\s+(\d+)\s+SLIP", pdf.pages[0].extract_text()) == [str(n) for n in range(1, 9)]
    assert re.findall(r"TEAM\s+(\d+)\s+SLIP", pdf.pages[-1].extract_text()) == [str(n) for n in range(57, 61)]
    assert_cut_stack(response.content, list(range(1, 61)), 18)
    assert "Practice Team" not in pdf.pages[0].extract_text()
    assert not any(key in response.content for key in (b"Authorization", contest["app"].state.admin_code.encode(), contest["app"].state.grader_code.encode()))
    assert state(contest) == before


def test_fifty_six_teams_fill_every_slot_across_126_pages(contest):
    imported = import_workbook(contest["client"], contest["admin"],
                               teams=[(number, f"Private team {number}") for number in range(1, 57)],
                               settings={"slip_limit": 18})
    assert imported.status_code == 200
    before = state(contest)
    files = package_files(package(contest))
    pdf = PdfReader(BytesIO(files["full"]))
    assert len(pdf.pages) == 126
    assert sum(len(re.findall(r"\bTEAM\s+\d+\b", page.extract_text())) for page in pdf.pages) == 1008
    assert all(len(re.findall(r"\bTEAM\s+\d+\b", page.extract_text())) == 8 for page in pdf.pages)
    assert_cut_stack(files["full"], list(range(1, 57)), 18)
    assert_cut_stack(files["trial"], list(range(1, 57)), 18, trial=True)
    assert state(contest) == before


@pytest.mark.parametrize("fetch", [download, package])
def test_grading_can_continue_while_pdf_renders(contest, monkeypatch, fetch):
    started, release = Event(), Event()
    original = paper_pdf.render_slips

    def paused_render(*args, **kwargs):
        started.set()
        assert release.wait(15), "The concurrent grading request did not complete."
        return original(*args, **kwargs)

    monkeypatch.setattr(paper_pdf, "render_slips", paused_render)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(fetch, contest, "?team_id=1")
        try:
            assert started.wait(10)
            assert submit(contest, "1 1 1 50 150").status_code == 201
        finally:
            release.set()
        assert future.result(timeout=10).status_code == 200
    assert len(state(contest)["slips"]) == 1
