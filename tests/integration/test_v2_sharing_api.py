"""Integration tests for Milestone 2 v2 sharing: Gallery, Files, Text/Links, Batches, and Smart Folders."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (50, 40), color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _setup_paired_client(tmp_path: Path, **coord_kwargs):
    db_path = tmp_path / "snaplink.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"v" * 32)
    reg = TransferRegistry(db_path=db_path)
    pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
    copied_images: list[bytes] = []
    copied_typed: list[tuple[int, object]] = []
    clipboard = ClipboardService(
        writer=copied_images.append,
        typed_writer=lambda fmt, val: copied_typed.append((fmt, val)),
    )
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=clipboard,
        transfer_registry=reg,
        **coord_kwargs,
    )
    app = create_app(coordinator=coord, pairing_coordinator=pairing, require_auth=True, is_https=False)
    client = TestClient(app)

    info, _, _ = pairing.issue_pairing_session("http://testserver")
    pair_resp = client.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": info.token, "device_name": "Pixel 9"},
    )
    assert pair_resp.status_code == 200
    return client, coord, reg, store, copied_images, copied_typed


def test_streamed_file_upload_smart_folders_and_suspicious_policies(tmp_path: Path) -> None:
    client, coord, reg, store, _imgs, _typed = _setup_paired_client(
        tmp_path,
        smart_folder_mode="by_type",
        suspicious_file_policy="warn",
        max_file_bytes=2048,
    )
    try:
        pdf_bytes = b"%PDF-1.7\n" + (b"A" * 512)
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        r_pdf = client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "file-1", "filename": "lecture_notes.pdf", "file_size": str(len(pdf_bytes)), "sha256": sha},
            files={"file": ("lecture_notes.pdf", pdf_bytes, "application/pdf")},
        )
        assert r_pdf.status_code == 200
        b_pdf = r_pdf.json()
        assert b_pdf["status"] == "success"
        assert b_pdf["clipboard_status"] == "skipped"
        assert b_pdf["sha256"] == sha
        saved_pdf = Path(b_pdf["saved_path"])
        assert saved_pdf.parent.name == "Documents"
        assert saved_pdf.read_bytes() == pdf_bytes

        # Oversized file rejected 413
        r_big = client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "file-big"},
            files={"file": ("big.bin", b"x" * 3000, "application/octet-stream")},
        )
        assert r_big.status_code == 413

        # Suspicious script under warn policy saves with warning_code
        r_ps1 = client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "file-ps1"},
            files={"file": ("setup.ps1", b"Write-Host 'hi'", "text/plain")},
        )
        assert r_ps1.status_code == 200
        assert r_ps1.json()["warning_code"] == "executable_or_script"

        # Under deny policy, suspicious extension is blocked 403
        coord.suspicious_file_policy = "deny"
        r_bat = client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "file-bat"},
            files={"file": ("run.bat", b"@echo off", "text/plain")},
        )
        assert r_bat.status_code == 403
        assert r_bat.json()["error_code"] == "suspicious_file_blocked"
    finally:
        reg.close()
        store.close()


def test_text_and_link_sharing_metadata_privacy_and_clipboard(tmp_path: Path) -> None:
    import win32con

    client, coord, reg, store, _imgs, copied_typed = _setup_paired_client(
        tmp_path,
        save_text_history_content=False,
    )
    try:
        r_text = client.post(
            "/api/v2/transfers/text",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "txt-1",
                "text": "Hello Unicode 🚀\nLine two",
                "kind": "text",
                "copy_to_clipboard": True,
                "save_to_file": True,
            },
        )
        assert r_text.status_code == 200
        assert r_text.json()["clipboard_status"] == "ok"
        assert r_text.json()["file_save_status"] == "ok"
        assert copied_typed[-1] == (win32con.CF_UNICODETEXT, "Hello Unicode 🚀\nLine two")

        # Metadata-only default: text_content is NULL in SQLite
        rec = reg.list_recent_transfers(10)[0]
        assert rec.text_preview_optin is False
        assert rec.text_content is None

        # Opt-in stores text content
        coord.save_text_history_content = True
        r_url = client.post(
            "/api/v2/transfers/text",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "url-1",
                "text": "https://example.org/docs?q=1",
                "kind": "url",
                "copy_to_clipboard": True,
            },
        )
        assert r_url.status_code == 200
        rec2 = reg.list_recent_transfers(10)[0]
        assert rec2.text_preview_optin is True
        assert rec2.text_content == "https://example.org/docs?q=1"
    finally:
        reg.close()
        store.close()


def test_single_gallery_photo_succeeds_with_v1_and_v2_protocol_headers(tmp_path: Path) -> None:
    client, _coord, reg, store, copied_images, _typed = _setup_paired_client(tmp_path)
    try:
        raw = _jpeg_bytes((40, 120, 240))
        r1 = client.post(
            "/api/v1/transfers",
            headers={"X-SnapLink-Protocol": "1.0"},
            data={"protocol_version": "1.0", "transfer_id": "single-gal-v1"},
            files={"file": ("1000108861.jpg", raw, "image/jpeg")},
        )
        assert r1.status_code == 200
        assert r1.json()["clipboard_status"] == "ok"

        r2 = client.post(
            "/api/v1/transfers",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"protocol_version": "1.0", "transfer_id": "single-gal-v2"},
            files={"file": ("1000108861.jpg", raw, "image/jpeg")},
        )
        assert r2.status_code == 200
        assert len(copied_images) == 2
    finally:
        reg.close()
        store.close()


def test_gallery_batch_clipboard_last_image_and_failure_isolation(tmp_path: Path) -> None:
    client, _coord, reg, store, copied_images, _typed = _setup_paired_client(
        tmp_path,
        smart_folder_mode="by_device_date",
    )
    try:
        # 1) Gallery batch with 2 images and clipboard_policy="last_image"
        b_init = client.post(
            "/api/v2/batches",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"batch_id": "gal-batch-1", "mode": "gallery", "total_items": 2, "clipboard_policy": "last_image"},
        )
        assert b_init.status_code == 200

        for idx, color in enumerate([(10, 20, 30), (200, 100, 50)], start=1):
            r = client.post(
                "/api/v2/transfers/image",
                headers={"X-SnapLink-Protocol": "2.0"},
                data={"transfer_id": f"gal-item-{idx}", "batch_id": "gal-batch-1", "skip_clipboard": "true"},
                files={"file": (f"g{idx}.jpg", _jpeg_bytes(color), "image/jpeg")},
            )
            assert r.status_code == 200
            assert r.json()["clipboard_status"] == "skipped"
            assert Path(r.json()["saved_path"]).parent.parent.name == "Pixel 9"

        # No intermediate clipboard clobbering during batch
        assert len(copied_images) == 0

        b_done = client.post("/api/v2/batches/gal-batch-1/complete", headers={"X-SnapLink-Protocol": "2.0"})
        assert b_done.status_code == 200
        assert b_done.json()["clipboard_status"] == "ok"
        assert len(copied_images) == 1

        # 2) File batch failure isolation: 2 good files + 1 bad checksum
        assert client.post(
            "/api/v2/batches",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"batch_id": "file-batch-1", "mode": "files", "total_items": 3},
        ).status_code == 200

        assert client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "fb-1", "batch_id": "file-batch-1"},
            files={"file": ("one.txt", b"first", "text/plain")},
        ).status_code == 200

        bad = client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "fb-2", "batch_id": "file-batch-1", "sha256": "0" * 64},
            files={"file": ("bad.txt", b"second", "text/plain")},
        )
        assert bad.status_code == 400

        assert client.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "fb-3", "batch_id": "file-batch-1"},
            files={"file": ("three.txt", b"third", "text/plain")},
        ).status_code == 200

        status_resp = client.get("/api/v2/batches/file-batch-1").json()
        assert status_resp["batch"]["completed_items"] == 2
        assert status_resp["batch"]["failed_items"] == 1
        assert status_resp["batch"]["status"] == "partial_failure"
    finally:
        reg.close()
        store.close()
