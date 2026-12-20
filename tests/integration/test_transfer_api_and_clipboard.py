"""Integration tests for binary upload API and real Windows CF_DIB clipboard behaviour."""

from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageGrab

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.network.server import create_app
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService


def _make_jpeg_bytes(size: tuple[int, int] = (80, 60), color: tuple[int, int, int] = (99, 102, 241)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _make_exif_rotated_jpeg_bytes() -> bytes:
    """Create a 40x20 image tagged with EXIF Orientation=6 (90 deg CW -> 20x40 upright)."""
    img = Image.new("RGB", (40, 20), (34, 197, 94))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: Rotate 90 CW
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95, exif=exif.tobytes())
    return buf.getvalue()


def test_upload_endpoint_preserves_original_bytes_and_validates(tmp_path: Path) -> None:
    clipboard_calls: list[bytes] = []
    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=clipboard_calls.append),
        max_upload_bytes=1024 * 1024,
    )
    client = TestClient(create_app(coordinator=coordinator))
    raw = _make_jpeg_bytes()
    sha = hashlib.sha256(raw).hexdigest()

    resp = client.post(
        "/api/v1/transfers",
        data={
            "protocol_version": PROTOCOL_VERSION,
            "transfer_id": "api-tx-1",
            "filename": "../../phone/IMG_001.jpg",
            "mime_type": "image/jpeg",
            "file_size": str(len(raw)),
            "sha256": sha,
            "edited": "false",
        },
        files={"file": ("IMG_001.jpg", raw, "image/jpeg")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "success"
    assert body["image_validation_status"] == "ok"
    assert body["file_save_status"] == "ok"
    assert body["clipboard_status"] == "ok"
    assert body["image_dimensions"] == {"width": 80, "height": 60}
    assert body["sha256"] == sha

    saved_file = tmp_path / body["saved_filename"]
    assert saved_file.is_file()
    # Original bytes preserved identically
    assert saved_file.read_bytes() == raw
    assert len(clipboard_calls) == 1


def test_upload_endpoint_rejects_oversized_and_corrupt_payloads(tmp_path: Path) -> None:
    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=lambda _b: None),
        max_upload_bytes=100,
    )
    client = TestClient(create_app(coordinator=coordinator))

    big_resp = client.post(
        "/api/v1/transfers",
        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "too-big"},
        files={"file": ("big.bin", b"x" * 200, "image/jpeg")},
    )
    assert big_resp.status_code == 413
    assert big_resp.json()["error_code"] == "payload_too_large"

    bad_resp = client.post(
        "/api/v1/transfers",
        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "bad-img"},
        files={"file": ("bad.jpg", b"not-an-image", "image/jpeg")},
    )
    assert bad_resp.status_code == 400
    assert bad_resp.json()["error_code"] == "corrupt_image"
    assert list(tmp_path.iterdir()) == []


def test_upload_endpoint_partial_success_207_and_retry_200(tmp_path: Path) -> None:
    state = {"fail": True}

    def writer(_dib: bytes) -> None:
        if state["fail"]:
            raise ClipboardError("clipboard_busy", "Simulated clipboard lock")

    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=writer),
    )
    client = TestClient(create_app(coordinator=coordinator))
    raw = _make_jpeg_bytes()

    r1 = client.post(
        "/api/v1/transfers",
        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "partial-1"},
        files={"file": ("shot.jpg", raw, "image/jpeg")},
    )
    assert r1.status_code == 207
    b1 = r1.json()
    assert b1["status"] == "partial_success"
    assert b1["file_save_status"] == "ok"
    assert b1["clipboard_status"] == "failed"

    state["fail"] = False
    r2 = client.post(
        "/api/v1/transfers",
        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "partial-1"},
        files={"file": ("shot.jpg", raw, "image/jpeg")},
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["status"] == "success"
    assert b2["deduplicated"] is True
    assert b2["saved_filename"] == b1["saved_filename"]
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.windows_clipboard
@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows clipboard test requires win32")
def test_real_windows_clipboard_cf_dib_round_trip(tmp_path: Path) -> None:
    import win32clipboard
    import win32con

    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(),  # Real pywin32 clipboard writer
    )
    client = TestClient(create_app(coordinator=coordinator))

    exif_jpeg = _make_exif_rotated_jpeg_bytes()
    resp = client.post(
        "/api/v1/transfers",
        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "real-win-clip-1"},
        files={"file": ("portrait.jpg", exif_jpeg, "image/jpeg")},
    )
    assert resp.status_code == 200
    assert resp.json()["clipboard_status"] == "ok"

    # Verify CF_DIB is present on the real Windows clipboard
    win32clipboard.OpenClipboard()
    try:
        has_dib = bool(win32clipboard.IsClipboardFormatAvailable(win32con.CF_DIB))
    finally:
        win32clipboard.CloseClipboard()
    assert has_dib is True

    # Read back the live clipboard image and verify upright EXIF-transposed dimensions (20x40)
    clip_img = ImageGrab.grabclipboard()
    assert isinstance(clip_img, Image.Image)
    assert clip_img.size == (20, 40)
    r, g, b = clip_img.getpixel((10, 10))[:3]
    assert abs(r - 34) <= 6 and abs(g - 197) <= 6 and abs(b - 94) <= 6


@pytest.mark.windows_clipboard
@pytest.mark.skipif(sys.platform != "win32", reason="Real Windows clipboard test requires win32")
def test_real_windows_clipboard_unicode_text_and_file_drop(tmp_path: Path) -> None:
    import win32clipboard
    import win32con

    service = ClipboardService()

    sample_text = "SnapLink Unicode 🚀\nSecond line — café"
    service.copy_unicode_text(sample_text)
    win32clipboard.OpenClipboard()
    try:
        assert bool(win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT)) is True
        actual_text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
    assert actual_text == sample_text

    sample_file = tmp_path / "document.pdf"
    sample_file.write_bytes(b"%PDF-1.4\n%test\n")
    service.copy_file_drop([sample_file])
    win32clipboard.OpenClipboard()
    try:
        assert bool(win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP)) is True
        dropped = win32clipboard.GetClipboardData(win32con.CF_HDROP)
    finally:
        win32clipboard.CloseClipboard()
    assert tuple(Path(p).resolve() for p in dropped) == (sample_file.resolve(),)
