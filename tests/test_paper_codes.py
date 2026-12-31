"""Independent decoding and adversarial input checks for optional paper codes."""

import base64
import io
import random
import uuid

from PIL import Image, ImageFilter
import pytest
import zxingcpp

from app.paper_codes import make_code, parse_code, qr_data_uri


CONTEST = "96352f1f-7744-47d6-91c2-d346fc8ff152"


@pytest.mark.parametrize("team,slip", [(1, 1), (60, 18), (1_000_000, 500)])
def test_identifier_roundtrip_and_scanner_framing(team, slip):
    code = make_code(CONTEST, team, slip)
    expected = {"contest_id": CONTEST, "team_id": team, "slip_number": slip}
    assert parse_code(code) == expected
    assert parse_code("\t" + code.lower() + "\r\n") == expected
    assert ":" in code and "http" not in code.lower()


@pytest.mark.parametrize("team,slip", [(True, 1), (1, False), (0, 1), (-1, 1), (1_000_001, 1),
                                        (1, 0), (1, 501), ("1", 1), (1, 1.0)])
def test_invalid_identifier_numbers(team, slip):
    with pytest.raises(ValueError):
        make_code(CONTEST, team, slip)


@pytest.mark.parametrize("contest", [None, "", "not-a-uuid", [], 123])
def test_invalid_contest_identifier(contest):
    with pytest.raises(ValueError):
        make_code(contest, 1, 1)


def test_every_single_character_corruption_is_rejected():
    code = make_code(CONTEST, 654321, 418)
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ:"
    for position, char in enumerate(code):
        for replacement in alphabet:
            if replacement == char:
                continue
            corrupted = code[:position] + replacement + code[position + 1:]
            with pytest.raises(ValueError):
                parse_code(corrupted)


def test_truncation_concatenated_scans_unicode_and_embedded_controls():
    code = make_code(CONTEST, 12, 8)
    bad = [code[:i] for i in range(len(code))]
    bad += [code + code, code + "\n" + code, code.replace(":", "\t", 1), code + "\x00",
            code.replace("1", "１", 1), "\u00a0" + code, code + "\ud800", code + "\n12 9 1 10 20",
            None, 123, {}, "x" * 100_000, "https://localhost:8000"]
    for candidate in bad:
        with pytest.raises(ValueError):
            parse_code(candidate)


def test_10000_random_identities_have_exact_roundtrips():
    rng = random.Random(107)
    for _ in range(10_000):
        contest = str(uuid.UUID(int=rng.getrandbits(128)))
        team, slip = rng.randint(1, 1_000_000), rng.randint(1, 500)
        assert parse_code(make_code(contest, team, slip)) == {
            "contest_id": contest, "team_id": team, "slip_number": slip,
        }


def barcode_image(code):
    uri = qr_data_uri(code)
    assert uri.startswith("data:image/png;base64,")
    return Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("L")


def decoded_text(image):
    result = zxingcpp.read_barcodes(image)
    assert len(result) == 1
    assert result[0].format == zxingcpp.BarcodeFormat.QRCode
    return result[0].text


def test_all_1080_slips_decode_with_independent_reader():
    for team in range(1, 61):
        for slip in range(1, 19):
            code = make_code(CONTEST, team, slip)
            image = barcode_image(code)
            assert decoded_text(image) == code
            # Four-module white quiet zone on all sides, at six pixels/module.
            assert image.crop((0, 0, image.width, 24)).getextrema() == (255, 255)
            assert image.crop((0, 0, 24, image.height)).getextrema() == (255, 255)
            assert image.crop((0, image.height - 24, image.width, image.height)).getextrema() == (255, 255)
            assert image.crop((image.width - 24, 0, image.width, image.height)).getextrema() == (255, 255)


@pytest.mark.parametrize("team,slip", [(1, 1), (60, 18), (1_000_000, 500)])
def test_codes_decode_rotated_resized_and_lightly_blurred(team, slip):
    code = make_code(CONTEST, team, slip)
    image = barcode_image(code)
    for degrees in (0, 90, 180, 270):
        rotated = image.rotate(degrees, expand=True)
        assert decoded_text(rotated) == code
        for divisor in (2, 3):
            resized = rotated.resize((rotated.width // divisor, rotated.height // divisor), Image.Resampling.LANCZOS)
            assert decoded_text(resized) == code
        assert decoded_text(rotated.filter(ImageFilter.GaussianBlur(.6))) == code


def test_barcode_generator_rejects_unvalidated_text():
    with pytest.raises(ValueError):
        qr_data_uri("javascript:alert(1)")
