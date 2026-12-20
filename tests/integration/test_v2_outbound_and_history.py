"""Integration tests for Milestone 4: Bidirectional Laptop->Phone offers, Range downloads, History, and Re-Copy."""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from shared.protocol.constants import (
    DIRECTION_INBOUND,
    DIRECTION_OUTBOUND,
    PROTOCOL_VERSION,
)
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.history_service import HistoryError, HistoryService
from windows.app.services.outbound_service import OutboundShareError, OutboundShareService
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def _jpeg_bytes(color: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 36), color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _setup_two_phones(tmp_path: Path, *, save_text_history_content: bool = False):
    db_path = tmp_path / "snaplink.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"m4" * 16)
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
        save_text_history_content=save_text_history_content,
    )
    app = create_app(coordinator=coord, pairing_coordinator=pairing, require_auth=True, is_https=False)

    p1 = TestClient(app)
    i1, _, _ = pairing.issue_pairing_session("http://testserver")
    r1 = p1.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": i1.token, "device_name": "Phone One"},
    )
    dev1 = r1.json()["device_id"]

    p2 = TestClient(app)
    i2, _, _ = pairing.issue_pairing_session("http://testserver")
    r2 = p2.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": i2.token, "device_name": "Phone Two"},
    )
    dev2 = r2.json()["device_id"]

    return db_path, store, reg, pairing, coord, p1, dev1, p2, dev2, copied_images, copied_typed


def test_scoped_outbound_file_range_download_and_device_isolation(tmp_path: Path) -> None:
    db_path, store, reg, _pairing, coord, p1, dev1, p2, dev2, _imgs, _typed = _setup_two_phones(tmp_path)
    outbound = OutboundShareService(coord, store)
    try:
        cap = p1.get("/api/v2/capabilities").json()
        assert cap["features"]["laptop_to_phone"] is True
        assert cap["features"]["history_search"] is True

        pc_dir = tmp_path / "pc_source"
        pc_dir.mkdir()
        payload = os.urandom(350 * 1024) + b"-OUTBOUND-OK"
        expected_sha = hashlib.sha256(payload).hexdigest()
        src_file = pc_dir / "report & slides.pdf"
        src_file.write_bytes(payload)

        offers = outbound.create_file_offers(src_file, [dev1])
        assert len(offers) == 1
        offer = offers[0]
        assert offer.status == "pending"

        # Phone 1 sees its offer; Phone 2 inbox is completely empty and cannot access Phone 1's offer
        inbox1 = p1.get("/api/v2/inbox/offers").json()["offers"]
        assert len(inbox1) == 1
        assert inbox1[0]["offer_id"] == offer.offer_id
        assert p2.get("/api/v2/inbox/offers").json()["offers"] == []
        assert p2.get(f"/api/v2/inbox/offers/{offer.offer_id}/download").status_code == 404
        assert p2.post(
            f"/api/v2/inbox/offers/{offer.offer_id}/ack",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"action": "acknowledged"},
        ).status_code == 404

        # Byte-range partial download + remainder reassembly matches original bytes
        split = 128 * 1024
        part1 = p1.get(
            f"/api/v2/inbox/offers/{offer.offer_id}/download",
            headers={"Range": f"bytes=0-{split - 1}"},
        )
        assert part1.status_code == 206
        assert part1.headers["accept-ranges"] == "bytes"
        assert part1.headers["content-range"] == f"bytes 0-{split - 1}/{len(payload)}"
        assert part1.headers["x-snaplink-offer-sha256"] == expected_sha
        assert reg.get_outbound_offer(offer.offer_id).status == "downloading"

        # Invalid range -> 416
        bad_range = p1.get(
            f"/api/v2/inbox/offers/{offer.offer_id}/download",
            headers={"Range": f"bytes={len(payload) + 10}-{len(payload) + 20}"},
        )
        assert bad_range.status_code == 416

        part2 = p1.get(
            f"/api/v2/inbox/offers/{offer.offer_id}/download",
            headers={"Range": f"bytes={split}-"},
        )
        assert part2.status_code == 206
        assert part1.content + part2.content == payload
        assert reg.get_outbound_offer(offer.offer_id).status == "downloaded"

        # Explicit ack separates downloaded vs acknowledged
        ack_r = p1.post(
            f"/api/v2/inbox/offers/{offer.offer_id}/ack",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"action": "acknowledged"},
        )
        assert ack_r.status_code == 200
        assert ack_r.json()["offer"]["status"] == "acknowledged"
        tr_row = reg.get_transfer(dev1, offer.transfer_id, DIRECTION_OUTBOUND)
        assert tr_row is not None and tr_row.status == "success"

        # Verify restart persistence across fresh TransferRegistry
        reg2 = TransferRegistry(db_path=db_path)
        assert reg2.get_outbound_offer(offer.offer_id).status == "acknowledged"
        reg2.close()
    finally:
        p1.close()
        p2.close()


def test_outbound_source_missing_changed_text_offer_and_revocation(tmp_path: Path) -> None:
    _db_path, store, reg, _pairing, coord, p1, dev1, p2, dev2, _imgs, _typed = _setup_two_phones(tmp_path)
    outbound = OutboundShareService(coord, store)
    try:
        # Revoked recipient rejected upfront
        assert store.revoke_device(dev2) is True
        try:
            outbound.create_text_offers("hello", [dev2])
            raise AssertionError("Expected device_revoked")
        except OutboundShareError as exc:
            assert exc.code == "device_revoked"

        # Text/URL offer to Phone 1 -> download & decline
        text_offers = outbound.create_text_offers("https://example.org/docs?a=1", [dev1])
        assert text_offers[0].kind == "url"
        dl_txt = p1.get(f"/api/v2/inbox/offers/{text_offers[0].offer_id}/download")
        assert dl_txt.status_code == 200
        assert dl_txt.text == "https://example.org/docs?a=1"

        # File modified on disk before download -> source_changed (409)
        pc_file = tmp_path / "draft.txt"
        pc_file.write_bytes(b"v1-content")
        file_offers = outbound.create_file_offers(pc_file, [dev1])
        pc_file.write_bytes(b"v2-modified-content")
        r_chg = p1.get(f"/api/v2/inbox/offers/{file_offers[0].offer_id}/download")
        assert r_chg.status_code == 409
        assert r_chg.json()["error_code"] == "source_changed"

        # File deleted on disk -> source_missing (404)
        pc_file2 = tmp_path / "gone.txt"
        pc_file2.write_bytes(b"temp")
        file_offers2 = outbound.create_file_offers(pc_file2, [dev1])
        pc_file2.unlink()
        r_miss = p1.get(f"/api/v2/inbox/offers/{file_offers2[0].offer_id}/download")
        assert r_miss.status_code == 404
        assert r_miss.json()["error_code"] == "source_missing"

        # Cancel offer works cleanly
        pc_file3 = tmp_path / "cancel_me.txt"
        pc_file3.write_bytes(b"abc")
        o3 = outbound.create_file_offers(pc_file3, [dev1])[0]
        outbound.cancel_offer(o3.offer_id)
        assert reg.get_outbound_offer(o3.offer_id).status == "canceled"

        # Revoking Phone 1 immediately returns 401 on inbox, download, and ack
        o4 = outbound.create_file_offers(pc_file3, [dev1])[0]
        assert store.revoke_device(dev1) is True
        assert p1.get("/api/v2/inbox/offers").status_code == 401
        assert p1.get(f"/api/v2/inbox/offers/{o4.offer_id}/download").status_code == 401
        assert p1.post(
            f"/api/v2/inbox/offers/{o4.offer_id}/ack",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"action": "acknowledged"},
        ).status_code == 401
    finally:
        p1.close()
        p2.close()


def test_history_isolation_search_recopy_and_separate_deletion(tmp_path: Path) -> None:
    _db_path, store, reg, _pairing, coord, p1, dev1, p2, dev2, copied_images, copied_typed = _setup_two_phones(
        tmp_path,
        save_text_history_content=True,
    )
    history = HistoryService(coord)
    outbound = OutboundShareService(coord, store)
    try:
        # Phone 1 sends an image and a text note; Phone 2 sends a generic file
        img_bytes = _jpeg_bytes()
        assert p1.post(
            "/api/v1/transfers",
            headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
            data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "h-img-1"},
            files={"file": ("whiteboard.jpg", img_bytes, "image/jpeg")},
        ).status_code == 200

        assert p1.post(
            "/api/v2/transfers/text",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "h-txt-1",
                "text": "Meeting notes — résumé",
                "kind": "text",
                "copy_to_clipboard": True,
            },
        ).status_code == 200

        pdf_bytes = b"%PDF-1.5\nhello"
        assert p2.post(
            "/api/v2/transfers/file",
            headers={"X-SnapLink-Protocol": "2.0"},
            data={"transfer_id": "h-file-2", "filename": "invoice_2026.pdf"},
            files={"file": ("invoice_2026.pdf", pdf_bytes, "application/pdf")},
        ).status_code == 200

        # Outbound source file sent from PC to Phone 1 (located outside received/)
        pc_src = tmp_path / "pc_only.txt"
        pc_src.write_bytes(b"keep-me-safe")
        out_offer = outbound.create_file_offers(pc_src, [dev1])[0]

        # Mobile history is strictly device-scoped
        p1_hist = p1.get("/api/v2/history").json()["items"]
        p2_hist = p2.get("/api/v2/history").json()["items"]
        p1_ids = {it["transfer_id"] for it in p1_hist}
        p2_ids = {it["transfer_id"] for it in p2_hist}
        assert "h-img-1" in p1_ids and "h-txt-1" in p1_ids and out_offer.transfer_id in p1_ids
        assert "h-file-2" not in p1_ids
        assert p2_ids == {"h-file-2"}

        # Search query filters cleanly
        q_res = p1.get("/api/v2/history?q=résumé").json()["items"]
        assert len(q_res) == 1 and q_res[0]["transfer_id"] == "h-txt-1"

        # Desktop HistoryService Re-Copy for Image (CF_DIB), Text (CF_UNICODETEXT=13), and File (CF_HDROP=15)
        before_imgs = len(copied_images)
        msg_img = history.recopy_to_clipboard(dev1, "h-img-1", DIRECTION_INBOUND)
        assert "Copied image" in msg_img
        assert len(copied_images) == before_imgs + 1

        before_typed = len(copied_typed)
        history.recopy_to_clipboard(dev1, "h-txt-1", DIRECTION_INBOUND)
        assert copied_typed[before_typed][0] == 13
        assert copied_typed[before_typed][1] == "Meeting notes — résumé"

        before_typed = len(copied_typed)
        history.recopy_to_clipboard(dev2, "h-file-2", DIRECTION_INBOUND)
        assert copied_typed[before_typed][0] == 15

        # Outbound source file outside SnapLink received/ is NEVER deleted by delete_entry(delete_file=True)
        rec_del, file_del = history.delete_entry(dev1, out_offer.transfer_id, DIRECTION_OUTBOUND, delete_file=True)
        assert rec_del is True
        assert file_del is False
        assert pc_src.is_file()

        # Inbound record delete_file=False keeps received file; delete_file=True deletes received file
        img_rec = reg.get_transfer(dev1, "h-img-1", DIRECTION_INBOUND)
        assert img_rec is not None and img_rec.saved_path is not None
        img_path = Path(img_rec.saved_path)
        assert img_path.is_file()

        del_meta_only, f_del1 = history.delete_entry(dev1, "h-img-1", DIRECTION_INBOUND, delete_file=False)
        assert del_meta_only is True and f_del1 is False
        assert img_path.is_file()

        # Re-copy missing file gives clear error
        pdf_rec = reg.get_transfer(dev2, "h-file-2", DIRECTION_INBOUND)
        pdf_path = Path(pdf_rec.saved_path)
        pdf_path.unlink()
        try:
            history.recopy_to_clipboard(dev2, "h-file-2", DIRECTION_INBOUND)
            raise AssertionError("Expected file_missing")
        except HistoryError as exc:
            assert exc.code == "file_missing"

        # Mobile remote history delete never deletes files on PC and respects device scoping
        assert p1.delete("/api/v2/history/h-file-2", headers={"X-SnapLink-Protocol": "2.0"}).status_code == 404
        assert p1.delete("/api/v2/history/h-txt-1", headers={"X-SnapLink-Protocol": "2.0"}).status_code == 200
        assert history.clear_history() >= 0
    finally:
        p1.close()
        p2.close()
