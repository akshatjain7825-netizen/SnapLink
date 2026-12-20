"""Integration tests for Milestone 3 durable resumable uploads (/api/v2/uploads/sessions*)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def _build_env(
    tmp_path: Path,
    *,
    hmac_key: bytes = b"r" * 32,
    auto_approve: bool = True,
    max_file_bytes: int = 50 * 1024 * 1024,
):
    db_path = tmp_path / "snaplink.db"
    store = DeviceStore(db_path=db_path, hmac_key=hmac_key)
    reg = TransferRegistry(db_path=db_path)
    pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: auto_approve)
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
        max_file_bytes=max_file_bytes,
    )
    app = create_app(coordinator=coord, pairing_coordinator=pairing, require_auth=True, is_https=False)
    return app, coord, reg, store, pairing


def _pair_client(tmp_path: Path, name: str = "Pixel 9", **kwargs):
    app, coord, reg, store, pairing = _build_env(tmp_path, **kwargs)
    client = TestClient(app)
    info, _, _ = pairing.issue_pairing_session("http://testserver")
    resp = client.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": info.token, "device_name": name},
    )
    assert resp.status_code == 200
    return client, coord, reg, store, pairing, resp.json()["device_id"]


def test_resumable_interrupt_and_resume_across_receiver_restart(tmp_path: Path) -> None:
    hmac_key = b"k" * 32
    client1, coord1, _reg1, _store1, _pairing1, _dev_id = _pair_client(tmp_path, hmac_key=hmac_key)

    payload = (os.urandom(300 * 1024) + b"-SNAPLINK-M3-") * 2
    total_size = len(payload)
    full_sha = hashlib.sha256(payload).hexdigest()
    chunk_size = 130 * 1024

    try:
        cap = client1.get("/api/v2/capabilities").json()
        assert cap["features"]["resumable_uploads"] is True

        init_resp = client1.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-restart-1",
                "filename": "archive.bin",
                "mime_type": "application/octet-stream",
                "total_size": total_size,
                "sha256": full_sha,
                "kind": "file",
                "chunk_size": chunk_size,
            },
        )
        assert init_resp.status_code == 200
        init_data = init_resp.json()
        assert init_data["already_completed"] is False
        sess = init_data["session"]
        session_id = sess["session_id"]

        # Upload only the first 2 chunks, then simulate receiver crash/restart
        c0 = payload[0:chunk_size]
        r0 = client1.put(
            f"/api/v2/uploads/sessions/{session_id}/chunks",
            headers={
                "X-SnapLink-Protocol": "2.0",
                "X-Chunk-Offset": "0",
                "X-Chunk-Sha256": hashlib.sha256(c0).hexdigest(),
            },
            content=c0,
        )
        assert r0.status_code == 200
        assert r0.json()["acknowledged_offset"] == chunk_size

        c1 = payload[chunk_size : 2 * chunk_size]
        r1 = client1.put(
            f"/api/v2/uploads/sessions/{session_id}/chunks",
            headers={
                "X-SnapLink-Protocol": "2.0",
                "X-Chunk-Offset": str(chunk_size),
                "X-Chunk-Sha256": hashlib.sha256(c1).hexdigest(),
            },
            content=c1,
        )
        assert r1.status_code == 200
        assert r1.json()["acknowledged_offset"] == 2 * chunk_size

        # Save paired device cookie before recreating receiver app
        saved_cookies = dict(client1.cookies)
    finally:
        client1.close()

    # Simulated receiver restart with fresh FastAPI app, TransferRegistry, and ResumableUploadService
    app2, coord2, _reg2, _store2, _pairing2 = _build_env(tmp_path, hmac_key=hmac_key)
    client2 = TestClient(app2)
    client2.cookies.update(saved_cookies)
    try:
        # Query session status after restart
        status_resp = client2.get(f"/api/v2/uploads/sessions/{session_id}")
        assert status_resp.status_code == 200
        assert status_resp.json()["session"]["acknowledged_offset"] == 2 * chunk_size

        # Calling POST /sessions with same transfer_id also returns the active checkpoint
        resume_resp = client2.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-restart-1",
                "filename": "archive.bin",
                "mime_type": "application/octet-stream",
                "total_size": total_size,
                "sha256": full_sha,
                "kind": "file",
                "chunk_size": chunk_size,
            },
        )
        assert resume_resp.status_code == 200
        assert resume_resp.json()["session"]["session_id"] == session_id
        assert resume_resp.json()["session"]["acknowledged_offset"] == 2 * chunk_size

        # Upload remaining chunks until complete
        offset = resume_resp.json()["session"]["acknowledged_offset"]
        while offset < total_size:
            piece = payload[offset : min(total_size, offset + chunk_size)]
            put_r = client2.put(
                f"/api/v2/uploads/sessions/{session_id}/chunks",
                headers={
                    "X-SnapLink-Protocol": "2.0",
                    "X-Chunk-Offset": str(offset),
                    "X-Chunk-Sha256": hashlib.sha256(piece).hexdigest(),
                },
                content=piece,
            )
            assert put_r.status_code == 200
            offset = put_r.json()["acknowledged_offset"]

        assert offset == total_size

        # Finalize and duplicate-finalize check
        fin1 = client2.post(
            f"/api/v2/uploads/sessions/{session_id}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        )
        assert fin1.status_code == 200
        b1 = fin1.json()
        assert b1["status"] == "success"
        assert b1["deduplicated"] is False
        assert b1["sha256"] == full_sha
        saved_path = Path(b1["saved_path"])
        assert saved_path.read_bytes() == payload

        fin2 = client2.post(
            f"/api/v2/uploads/sessions/{session_id}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        )
        assert fin2.status_code == 200
        assert fin2.json()["deduplicated"] is True

        # Re-initializing with same transfer_id after completion returns already_completed=True
        reinit = client2.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-restart-1",
                "filename": "archive.bin",
                "mime_type": "application/octet-stream",
                "total_size": total_size,
                "sha256": full_sha,
                "kind": "file",
            },
        )
        assert reinit.status_code == 200
        assert reinit.json()["already_completed"] is True

        # Verify only 1 committed file exists in destination (no duplicates, no leftover .part)
        saved_files = [p for p in (tmp_path / "received").rglob("*") if p.is_file()]
        assert len(saved_files) == 1
        assert saved_files[0] == saved_path
    finally:
        client2.close()


def test_resumable_chunk_idempotency_conflict_and_corrupt_validation(tmp_path: Path) -> None:
    client, coord, _reg, _store, _pairing, _dev = _pair_client(tmp_path)
    try:
        payload = b"0123456789ABCDEF" * 1024  # 16 KiB
        bad_final_sha = "f" * 64

        init_r = client.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-err-1",
                "filename": "video.mp4",
                "total_size": len(payload),
                "sha256": bad_final_sha,
                "kind": "file",
            },
        )
        assert init_r.status_code == 200
        sid = init_r.json()["session"]["session_id"]

        # Wrong offset ahead of acknowledged_offset -> 409 with expected_offset=0
        r_ooo = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "4096"},
            content=payload[4096:8192],
        )
        assert r_ooo.status_code == 409
        assert r_ooo.json()["expected_offset"] == 0

        # Bad chunk sha256 -> 400
        c0 = payload[:8192]
        r_bad_chunk_hash = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={
                "X-SnapLink-Protocol": "2.0",
                "X-Chunk-Offset": "0",
                "X-Chunk-Sha256": "0" * 64,
            },
            content=c0,
        )
        assert r_bad_chunk_hash.status_code == 400
        assert r_bad_chunk_hash.json()["error_code"] == "chunk_checksum_mismatch"

        # Valid chunk 0
        r_ok = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=c0,
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["deduplicated"] is False

        # Identical replay of chunk 0 -> 200 deduplicated=True
        r_replay = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=c0,
        )
        assert r_replay.status_code == 200
        assert r_replay.json()["deduplicated"] is True

        # Conflicting bytes at offset 0 -> 409 chunk_conflict
        r_conflict = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=b"X" * len(c0),
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error_code"] == "chunk_conflict"
        assert r_conflict.json()["expected_offset"] == 8192

        # Finalize prematurely -> 409 incomplete_upload
        r_premature = client.post(
            f"/api/v2/uploads/sessions/{sid}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        )
        assert r_premature.status_code == 409
        assert r_premature.json()["error_code"] == "incomplete_upload"

        # Upload remaining chunk, then finalize against intentionally mismatched full SHA -> 400 & staging cleaned
        r_c1 = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "8192"},
            content=payload[8192:],
        )
        assert r_c1.status_code == 200

        r_fin = client.post(
            f"/api/v2/uploads/sessions/{sid}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        )
        assert r_fin.status_code == 400
        assert r_fin.json()["error_code"] == "checksum_mismatch"
        staging_files = list((tmp_path / "received" / ".snaplink_staging").glob("*.part"))
        assert staging_files == []
    finally:
        client.close()


def test_resumable_ownership_revocation_cancel_expiry_and_batch(tmp_path: Path) -> None:
    app, coord, reg, store, pairing = _build_env(tmp_path)
    phone1 = TestClient(app)
    phone2 = TestClient(app)
    try:
        info1, _, _ = pairing.issue_pairing_session("http://testserver")
        assert phone1.post(
            "/api/v1/pair/complete",
            headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
            json={"token": info1.token, "device_name": "Phone One"},
        ).status_code == 200

        info2, _, _ = pairing.issue_pairing_session("http://testserver")
        p2_resp = phone2.post(
            "/api/v1/pair/complete",
            headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
            json={"token": info2.token, "device_name": "Phone Two"},
        )
        assert p2_resp.status_code == 200
        dev2_id = p2_resp.json()["device_id"]

        # Create batch on phone1 and attach a resumable file upload
        assert phone1.post(
            "/api/v2/batches",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"batch_id": "batch-res-1", "mode": "files", "total_items": 1},
        ).status_code == 200

        data = b"BatchFileChunkData-" * 500
        init_b = phone1.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-batch-item-1",
                "filename": "deck.pptx",
                "total_size": len(data),
                "kind": "file",
                "batch_id": "batch-res-1",
            },
        )
        assert init_b.status_code == 200
        sid_batch = init_b.json()["session"]["session_id"]

        # Wrong owner (phone2) cannot read, upload chunk to, finalize, or cancel phone1's session -> 404
        assert phone2.get(f"/api/v2/uploads/sessions/{sid_batch}").status_code == 404
        assert phone2.put(
            f"/api/v2/uploads/sessions/{sid_batch}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=data,
        ).status_code == 404
        assert phone2.post(
            f"/api/v2/uploads/sessions/{sid_batch}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        ).status_code == 404
        assert phone2.delete(
            f"/api/v2/uploads/sessions/{sid_batch}",
            headers={"X-SnapLink-Protocol": "2.0"},
        ).status_code == 404

        # Phone2 creates its own session, then phone2 is revoked -> 401 on subsequent chunk/finalize
        init_p2 = phone2.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"transfer_id": "res-p2-1", "filename": "secret.bin", "total_size": 100, "kind": "file"},
        )
        assert init_p2.status_code == 200
        sid_p2 = init_p2.json()["session"]["session_id"]
        assert store.revoke_device(dev2_id) is True
        rev_put = phone2.put(
            f"/api/v2/uploads/sessions/{sid_p2}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=b"a" * 50,
        )
        assert rev_put.status_code == 401

        # Complete phone1's batched resumable upload and check batch counter incremented
        assert phone1.put(
            f"/api/v2/uploads/sessions/{sid_batch}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=data,
        ).status_code == 200
        assert phone1.post(
            f"/api/v2/uploads/sessions/{sid_batch}/finalize",
            headers={"X-SnapLink-Protocol": "2.0"},
        ).status_code == 200
        batch_state = phone1.get("/api/v2/batches/batch-res-1").json()["batch"]
        assert batch_state["completed_items"] == 1

        # Explicit cancel cleans staging .part file
        init_cancel = phone1.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"transfer_id": "res-cancel-1", "filename": "temp.zip", "total_size": 500, "kind": "file"},
        )
        sid_cancel = init_cancel.json()["session"]["session_id"]
        cancel_part = Path(reg.get_upload_session(sid_cancel).staging_path)
        assert cancel_part.exists()
        del_r = phone1.delete(
            f"/api/v2/uploads/sessions/{sid_cancel}",
            headers={"X-SnapLink-Protocol": "2.0"},
        )
        assert del_r.status_code == 200
        assert del_r.json()["session"]["status"] == "canceled"
        assert not cancel_part.exists()

        # Expired session returns 410 and prunes staging .part
        init_exp = phone1.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"transfer_id": "res-exp-1", "filename": "old.zip", "total_size": 500, "kind": "file"},
        )
        sid_exp = init_exp.json()["session"]["session_id"]
        exp_part = Path(reg.get_upload_session(sid_exp).staging_path)
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with sqlite3.connect(tmp_path / "snaplink.db") as conn:
            conn.execute("UPDATE upload_sessions SET expires_at = ? WHERE session_id = ?", (past, sid_exp))
            conn.commit()

        exp_get = phone1.get(f"/api/v2/uploads/sessions/{sid_exp}")
        assert exp_get.status_code == 410
        assert exp_get.json()["error_code"] == "session_expired"
        assert not exp_part.exists()
    finally:
        phone1.close()
        phone2.close()


def test_resumable_quota_low_disk_and_chunk_limit(tmp_path: Path, monkeypatch) -> None:
    from windows.app.services.resumable_service import ResumableUploadError, ResumableUploadService
    from windows.app.storage.files import StorageError
    from shared.protocol.constants import MAX_RESUMABLE_CHUNK_BYTES

    client, coord, _reg, _store, _pairing, dev_id = _pair_client(tmp_path)
    try:
        init_r = client.post(
            "/api/v2/uploads/sessions",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={
                "transfer_id": "res-bigchunk-1",
                "filename": "big.bin",
                "total_size": MAX_RESUMABLE_CHUNK_BYTES + 1024,
                "kind": "file",
            },
        )
        assert init_r.status_code == 200
        sid = init_r.json()["session"]["session_id"]

        too_big_resp = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={"X-SnapLink-Protocol": "2.0", "X-Chunk-Offset": "0"},
            content=b"Z" * (MAX_RESUMABLE_CHUNK_BYTES + 1),
        )
        assert too_big_resp.status_code == 413
        assert too_big_resp.json()["error_code"] == "chunk_too_large"

        # Staging quota enforcement
        tight_svc = ResumableUploadService(coord, max_staging_bytes=1024)
        try:
            tight_svc.create_or_resume_session(
                device_id=dev_id,
                transfer_id="quota-fail-1",
                filename="large.bin",
                mime_type="application/octet-stream",
                total_size=2048,
                expected_sha256=None,
                kind="file",
            )
            raise AssertionError("Expected staging_quota_exceeded")
        except ResumableUploadError as exc:
            assert exc.status_code == 507
            assert exc.code == "staging_quota_exceeded"

        # Low-disk enforcement
        def _fake_low_disk(_path, _needed):
            raise StorageError("insufficient_disk_space", "Not enough free disk space.")

        monkeypatch.setattr(coord.storage_service, "check_free_space", _fake_low_disk)
        ok_quota_svc = ResumableUploadService(coord, max_staging_bytes=10 * 1024 * 1024)
        try:
            ok_quota_svc.create_or_resume_session(
                device_id=dev_id,
                transfer_id="disk-fail-1",
                filename="large.bin",
                mime_type="application/octet-stream",
                total_size=2048,
                expected_sha256=None,
                kind="file",
            )
            raise AssertionError("Expected insufficient_disk_space")
        except ResumableUploadError as exc:
            assert exc.status_code == 507
            assert exc.code == "insufficient_disk_space"
    finally:
        client.close()

