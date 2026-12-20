"""Unit tests for Sub-Gate 5A document corner detection, perspective warp, and scan modes."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from windows.app.services.document_studio import (
    ScannerError,
    detect_document_corners,
    process_scan_bytes,
    warp_document_perspective,
)


def _synthetic_skewed_document() -> Image.Image:
    """Create a dark table scene containing a skewed white receipt rectangle with blue/red markers."""
    img = Image.new("RGB", (600, 500), (22, 24, 30))
    draw = ImageDraw.Draw(img)
    # Tilted bright page quadrilateral
    quad = [(120, 70), (490, 95), (520, 420), (85, 390)]
    draw.polygon(quad, fill=(242, 242, 240))
    # Dark text-like bars inside document
    draw.rectangle((190, 140, 410, 165), fill=(35, 35, 45))
    draw.rectangle((190, 210, 430, 232), fill=(40, 60, 160))
    return img


def test_detect_corners_and_warp_recovers_upright_document() -> None:
    scene = _synthetic_skewed_document()
    detected = detect_document_corners(scene)
    assert detected.method == "edge_quad"
    assert detected.confidence > 0.5
    assert len(detected.corners_norm) == 4

    warped = warp_document_perspective(scene, detected.corners_norm, mode="color")
    assert warped.width >= 340
    assert warped.height >= 280
    # Corners of the warped document should now be white/paper instead of dark table background
    tl_px = warped.getpixel((10, 10))
    br_px = warped.getpixel((warped.width - 10, warped.height - 10))
    assert tl_px[0] > 200 and tl_px[1] > 200 and tl_px[2] > 200
    assert br_px[0] > 200 and br_px[1] > 200 and br_px[2] > 200


def test_low_contrast_uses_honest_inset_fallback_and_modes_work() -> None:
    uniform = Image.new("RGB", (300, 200), (120, 120, 120))
    detected = detect_document_corners(uniform)
    assert detected.method == "fallback_inset"
    assert detected.confidence <= 0.3

    scene = _synthetic_skewed_document()
    buf = io.BytesIO()
    scene.save(buf, format="JPEG", quality=95)
    raw = buf.getvalue()

    for mode in ("color", "enhanced", "grayscale", "bw"):
        out_bytes, _, dims = process_scan_bytes(raw, mode=mode, rotation_deg=90)
        assert dims[0] > 0 and dims[1] > 0
        with Image.open(io.BytesIO(out_bytes)) as parsed:
            assert parsed.format == "JPEG"
            assert parsed.size == dims


def test_degenerate_corners_rejected_cleanly() -> None:
    scene = _synthetic_skewed_document()
    try:
        warp_document_perspective(
            scene,
            [(0.5, 0.5), (0.5, 0.5), (0.5, 0.5), (0.5, 0.5)],
            mode="color",
        )
        raise AssertionError("Expected degenerate_quad")
    except ScannerError as exc:
        assert exc.code == "degenerate_quad"
