"""Integration tests for Sub-Gate 5B: Offline OCR, server scan preview, and Multi-page PDF creator."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtPdf import QPdfDocument

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def _setup_client(tmp_path: Path):
    db_path = tmp_path / "snaplink.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"5b" * 16)
    reg = TransferRegistry(db_path=db_path)
    pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
    copied_typed: list[tuple[int, object]] = []
    clipboard = ClipboardService(
        writer=lambda _b: None,
        typed_writer=lambda fmt, val: copied_typed.append((fmt, val)),
    )
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=clipboard,
        transfer_registry=reg,
        smart_folder_mode="by_type",
    )
    app = create_app(coordinator=coord, pairing_coordinator=pairing, require_auth=True, is_https=False)
    client = TestClient(app)

    info, _, _ = pairing.issue_pairing_session("http://testserver")
    resp = client.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": info.token, "device_name": "Studio Phone"},
    )
    assert resp.status_code == 200
    return client, reg, copied_typed


def _render_printed_text_png(lines: list[str]) -> bytes:
    img = Image.new("RGB", (900, 320), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 48)
    except OSError:
        font = ImageFont.load_default(size=42)
    y = 45
    for line in lines:
        draw.text((40, y), line, fill=(10, 10, 10), font=font)
        y += 85
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _page_jpeg(size: tuple[int, int], color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def test_offline_ocr_recognizes_printed_text_and_reports_missing_language(tmp_path: Path) -> None:
    client, _reg, _typed = _setup_client(tmp_path)
    try:
        status_r = client.get("/api/v2/studio/ocr/status")
        assert status_r.status_code == 200
        caps = status_r.json()
        assert caps["available"] is True
        assert len(caps["languages"]) >= 1

        png_bytes = _render_printed_text_png(["SNAPLINK RECEIPT 2026", "TOTAL AMOUNT 450"])
        ocr_r = client.post(
            "/api/v2/studio/ocr",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"language": "en"},
            files={"file": ("doc.png", png_bytes, "image/png")},
        )
        assert ocr_r.status_code == 200
        body = ocr_r.json()
        recognized_upper = body["text"].upper()
        assert "SNAPLINK" in recognized_upper
        assert "450" in recognized_upper
        assert body["accuracy_note"]

        # Unavailable language pack returns clear 422 setup guidance without silent cloud calls
        missing_lang = client.post(
            "/api/v2/studio/ocr",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"language": "zz-UNSUPPORTED"},
            files={"file": ("doc.png", png_bytes, "image/png")},
        )
        assert missing_lang.status_code == 422
        assert missing_lang.json()["error_code"] == "language_unavailable"
        assert "Tesseract" in missing_lang.json()["error_message"]
    finally:
        client.close()


def test_multipage_pdf_creation_order_rotation_qtpdf_verify_and_idempotency(tmp_path: Path) -> None:
    client, _reg, copied_typed = _setup_client(tmp_path)
    try:
        p1 = _page_jpeg((200, 100), (220, 40, 40))   # 200x100 rotated 90 -> portrait 100x200
        p2 = _page_jpeg((160, 240), (40, 180, 70))   # stays 160x240
        p3 = _page_jpeg((300, 200), (50, 90, 210))   # stays 300x200

        r1 = client.post(
            "/api/v2/studio/pdf",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={
                "transfer_id": "pdf-1",
                "filename": "lecture_handout.pdf",
                "page_size": "fit",
                "rotations_json": json.dumps([90, 0, 180]),
                "copy_file_ref": "true",
            },
            files=[
                ("files", ("p1.jpg", p1, "image/jpeg")),
                ("files", ("p2.jpg", p2, "image/jpeg")),
                ("files", ("p3.jpg", p3, "image/jpeg")),
            ],
        )
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["status"] == "success"
        assert b1["kind"] == "pdf"
        assert b1["clipboard_status"] == "ok"
        assert len(copied_typed) == 1
        saved_pdf = Path(b1["saved_path"])
        assert saved_pdf.is_file()
        assert saved_pdf.parent.name == "Documents"

        # Inspect real PDF page count and oriented page sizes using PySide6.QtPdf
        doc = QPdfDocument()
        load_err = doc.load(str(saved_pdf))
        assert load_err == QPdfDocument.Error.None_
        assert doc.pageCount() == 3
        s0 = doc.pagePointSize(0)
        s1 = doc.pagePointSize(1)
        s2 = doc.pagePointSize(2)
        assert s0.height() > s0.width()  # Page 1 was rotated 90 deg from 200x100 -> 100x200
        assert s1.height() > s1.width()
        assert s2.width() > s2.height()
        doc.close()

        # Idempotent retry produces deduplicated=True and zero extra files
        r2 = client.post(
            "/api/v2/studio/pdf",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={
                "transfer_id": "pdf-1",
                "filename": "lecture_handout.pdf",
                "page_size": "fit",
                "rotations_json": json.dumps([90, 0, 180]),
            },
            files=[
                ("files", ("p1.jpg", p1, "image/jpeg")),
                ("files", ("p2.jpg", p2, "image/jpeg")),
                ("files", ("p3.jpg", p3, "image/jpeg")),
            ],
        )
        assert r2.status_code == 200
        assert r2.json()["deduplicated"] is True
    finally:
        client.close()


def test_studio_scan_and_barcode_endpoints(tmp_path: Path) -> None:
    import qrcode

    client, _reg, _typed = _setup_client(tmp_path)
    try:
        cap = client.get("/api/v2/capabilities").json()
        assert cap["features"]["document_studio"] is True

        # Server-assisted perspective scan endpoint
        scene = Image.new("RGB", (500, 400), (20, 22, 28))
        draw = ImageDraw.Draw(scene)
        draw.polygon([(90, 50), (410, 75), (435, 345), (70, 320)], fill=(240, 240, 240))
        buf = io.BytesIO()
        scene.save(buf, format="JPEG", quality=92)
        scan_r = client.post(
            "/api/v2/studio/scan",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"mode": "bw", "rotation_deg": "0"},
            files={"file": ("doc.jpg", buf.getvalue(), "image/jpeg")},
        )
        assert scan_r.status_code == 200
        assert scan_r.headers["content-type"].startswith("image/jpeg")
        assert scan_r.headers["x-snaplink-scan-method"] in {"edge_quad", "fallback_inset"}

        # QR decode endpoint returns inert payload without auto-opening
        qr = qrcode.QRCode(box_size=8, border=4)
        qr.add_data("https://snaplink.local/test-qr")
        qr.make(fit=True)
        qimg = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        qbuf = io.BytesIO()
        qimg.save(qbuf, format="PNG")
        bc_r = client.post(
            "/api/v2/studio/barcode",
            headers={"X-SnapLink-Protocol": "2.0"},
            files={"file": ("qr.png", qbuf.getvalue(), "image/png")},
        )
        assert bc_r.status_code == 200
        bc_data = bc_r.json()
        assert bc_data["found"] is True
        assert bc_data["results"][0]["format"] == "qr_code"
        assert bc_data["results"][0]["raw_value"] == "https://snaplink.local/test-qr"
    finally:
        client.close()
