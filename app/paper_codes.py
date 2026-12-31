"""Offline, versioned paper identifiers and printable QR barcodes.

These codes identify paper; they do not authenticate a person. The full contest
UUID prevents a prior event's slips being mistaken for the current event, and
the checksum detects accidental scanner/text corruption. The API must still
check the current contest, roster, numbered mode, and submission limit.
"""

import base64
from functools import lru_cache
import io
import re
import uuid
import zlib

import qrcode


CODE_PATTERN = re.compile(r"EG1:([0-9A-F]{32}):([1-9][0-9]{0,6}):([1-9][0-9]{0,2}):([0-9A-F]{8})", re.ASCII)


def _identifiers(team_id, slip_number):
    if type(team_id) is not int or not 1 <= team_id <= 1_000_000:
        raise ValueError("Team number must be an integer from 1 to 1,000,000.")
    if type(slip_number) is not int or not 1 <= slip_number <= 500:
        raise ValueError("Slip number must be an integer from 1 to 500.")


def _checksum(body):
    return f"{zlib.crc32(body.encode('ascii')):08X}"


def make_code(contest_id, team_id, slip_number):
    """Return the canonical uppercase identifier; no credentials are encoded."""
    _identifiers(team_id, slip_number)
    try:
        contest = uuid.UUID(str(contest_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("The contest identifier is not valid.") from None
    body = f"EG1:{contest.hex.upper()}:{team_id}:{slip_number}"
    return f"{body}:{_checksum(body)}"


def parse_code(code):
    """Decode an identifier, allowing scanner line endings and Caps Lock."""
    if not isinstance(code, str) or len(code) > 100:
        raise ValueError("Scan one printed slip code, or enter its team and slip numbers manually.")
    # Only ASCII whitespace can be scanner framing. Do not normalize Unicode
    # lookalikes or let an uppercase expansion turn non-ASCII text into a code.
    if not code.isascii():
        raise ValueError("The slip code contains unexpected characters. Scan it again.")
    normalized = code.strip(" \t\r\n").upper()
    match = CODE_PATTERN.fullmatch(normalized)
    if not match:
        raise ValueError("This is not an Estimathon paper-slip code. Use the code printed on the slip.")
    contest_hex, team_text, slip_text, check = match.groups()
    body = normalized.rsplit(":", 1)[0]
    if _checksum(body) != check:
        raise ValueError("The slip code is incomplete or damaged. Scan it again or enter the numbers manually.")
    team_id, slip_number = int(team_text), int(slip_text)
    _identifiers(team_id, slip_number)
    return {"contest_id": str(uuid.UUID(hex=contest_hex)), "team_id": team_id, "slip_number": slip_number}


@lru_cache(maxsize=2048)
def qr_data_uri(code):
    """Create a crisp PNG with a four-module quiet zone and Q error correction.

    The barcode is generated offline. A bounded cache makes repeat printing
    cheap without retaining an unbounded history of contests in memory.
    """
    decoded = parse_code(code)
    canonical = make_code(**decoded)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=6, border=4)
    qr.add_data(canonical, optimize=0)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
