"""Unit & decoder tests for offline QR Code, Code 128, and EAN-13 decoding."""

from __future__ import annotations

import io

import qrcode
from PIL import Image, ImageDraw

from windows.app.services.barcode_service import (
    _CODE128_PATTERNS,
    _CODE128_STOP,
    _EAN_G,
    _EAN_L,
    _EAN_PARITY,
    decode_barcodes_from_bytes,
)


def _render_qr_bytes(payload: str, *, box_size: int = 10, rotate_deg: int = 0) -> bytes:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box_size, border=4)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    if rotate_deg:
        img = img.rotate(rotate_deg, expand=True, fillcolor=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_code128b_bytes(text: str) -> bytes:
    codes = [104] + [ord(ch) - 32 for ch in text]
    checksum = codes[0] + sum(i * val for i, val in enumerate(codes[1:], start=1))
    codes.append(checksum % 103)

    bars: list[tuple[int, int]] = []
    for c in codes:
        pat = _CODE128_PATTERNS[c]
        for idx, ch in enumerate(pat):
            bars.append((1 if idx % 2 == 0 else 0, int(ch)))
    for idx, ch in enumerate(_CODE128_STOP):
        bars.append((1 if idx % 2 == 0 else 0, int(ch)))

    mod_w = 4
    quiet = 24
    total_w = quiet * 2 + sum(w for _, w in bars) * mod_w
    img = Image.new("RGB", (total_w, 120), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    x = quiet
    for is_bar, mw in bars:
        pw = mw * mod_w
        if is_bar:
            draw.rectangle((x, 15, x + pw - 1, 105), fill=(0, 0, 0))
        x += pw
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_ean13_bytes(code12: str) -> tuple[bytes, str]:
    digits12 = [int(c) for c in code12]
    check = (10 - ((sum(digits12[0:12:2]) + 3 * sum(digits12[1:12:2])) % 10)) % 10
    full = code12 + str(check)
    rev_par = {v: k for k, v in _EAN_PARITY.items()}
    parity = rev_par[full[0]]

    bits = "101"
    for idx, ch in enumerate(full[1:7]):
        pat = next(k for k, v in (_EAN_L if parity[idx] == "L" else _EAN_G).items() if v == ch)
        # In L/G patterns: space-bar-space-bar
        for p_idx, cnt in enumerate(pat):
            bits += ("0" if p_idx % 2 == 0 else "1") * int(cnt)
    bits += "01010"
    for ch in full[7:]:
        pat = next(k for k, v in _EAN_L.items() if v == ch)
        # In R patterns: bar-space-bar-space
        for p_idx, cnt in enumerate(pat):
            bits += ("1" if p_idx % 2 == 0 else "0") * int(cnt)
    bits += "101"

    mod_w = 4
    quiet = 24
    img = Image.new("RGB", (quiet * 2 + len(bits) * mod_w, 120), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    x = quiet
    for b in bits:
        if b == "1":
            draw.rectangle((x, 15, x + mod_w - 1, 105), fill=(0, 0, 0))
        x += mod_w
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), full


def test_qr_decoder_handles_byte_alphanumeric_and_rotated_qr() -> None:
    for payload in (
        "https://snaplink.local/pair?demo=1",
        "HELLO SNAPLINK 2026",
        "123456789012345",
    ):
        for angle in (0, 90, 180):
            raw = _render_qr_bytes(payload, rotate_deg=angle)
            res = decode_barcodes_from_bytes(raw)
            assert len(res) >= 1, f"Failed to decode QR payload={payload!r} angle={angle}"
            assert res[0].format == "qr_code"
            assert res[0].raw_value == payload


def test_code128_and_ean13_decoders() -> None:
    c128_raw = _render_code128b_bytes("SNAPLINK-42")
    res_128 = decode_barcodes_from_bytes(c128_raw)
    assert any(r.format == "code_128" and r.raw_value == "SNAPLINK-42" for r in res_128)

    ean_raw, expected_ean = _render_ean13_bytes("400638133393")
    res_ean = decode_barcodes_from_bytes(ean_raw)
    assert any(r.format == "ean_13" and r.raw_value == expected_ean for r in res_ean)
