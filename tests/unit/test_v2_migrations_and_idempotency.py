"""Unit tests for SQLite v1->v2 migration preservation and persistent device-scoped idempotency."""

from __future__ import annotations

import hashlib
import hmac
import io
import sqlite3
from pathlib import Path

from PIL import Image

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.security.device_store import DeviceStore
from windows.app.services.transfer_coordinator import TransferCoordinator, TransferMetadata
from windows.app.storage.files import StorageService
from windows.app.storage.migrations import LATEST_SCHEMA_VERSION, get_schema_version
from windows.app.storage.transfer_registry import TransferRegistry


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buf, format="PNG")
    return buf.getvalue()


def test_v1_sqlite_database_migrates_to_v2_preserving_devices(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    hmac_key = b"m" * 32
    raw_secret = "legacy-v1-secret-token"
    token_hash = hmac.new(hmac_key, raw_secret.encode("utf-8"), hashlib.sha256).hexdigest()

    # Create a genuine v1.0 unversioned database with an existing paired device
    raw_conn = sqlite3.connect(str(db_path))
    with raw_conn:
        raw_conn.execute(
            """
            CREATE TABLE devices (
                device_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                paired_at TEXT NOT NULL,
                last_seen_at TEXT,
                last_seen_ip TEXT,
                revoked_at TEXT
            )
            """
        )
        raw_conn.execute(
            """
            INSERT INTO devices (device_id, name, token_hash, paired_at, last_seen_at, last_seen_ip, revoked_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL)
            """,
            ("dev123", "Legacy Pixel", token_hash, "2026-12-19T10:00:00+00:00", None, None),
        )
    raw_conn.close()

    store = DeviceStore(db_path=db_path, hmac_key=hmac_key)
    registry = TransferRegistry(db_path=db_path)
    try:
        assert get_schema_version(store._conn) == LATEST_SCHEMA_VERSION
        verified = store.verify_credential(f"dev123.{raw_secret}", client_ip="10.0.0.9")
        assert verified is not None
        assert verified.name == "Legacy Pixel"
        assert store.active_device_count() == 1
    finally:
        registry.close()
        store.close()


def test_persistent_idempotency_across_restart_and_disk_verified_retry(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    dest_dir = tmp_path / "received"
    raw = _png_bytes((20, 120, 220))

    # Run 1: clipboard fails -> partial_success persisted in SQLite
    reg1 = TransferRegistry(db_path=db_path)
    coord1 = TransferCoordinator(
        storage_service=StorageService(dest_dir),
        clipboard_service=ClipboardService(
            writer=lambda _b: (_ for _ in ()).throw(ClipboardError("clipboard_busy", "Locked"))
        ),
        transfer_registry=reg1,
    )
    meta = TransferMetadata(
        protocol_version=PROTOCOL_VERSION,
        transfer_id="tx-persist-1",
        filename="photo.png",
        device_id="device-alpha",
    )
    first = coord1.process_transfer(raw, meta)
    assert first.status == "partial_success"
    assert first.saved_path is not None
    reg1.close()

    # Run 2: simulate receiver restart (new registry + new coordinator, empty memory cache)
    copied: list[bytes] = []
    reg2 = TransferRegistry(db_path=db_path)
    coord2 = TransferCoordinator(
        storage_service=StorageService(dest_dir),
        clipboard_service=ClipboardService(writer=copied.append),
        transfer_registry=reg2,
    )
    try:
        # Retry with empty payload (or same payload) recovers strictly from verified saved disk file
        retried = coord2.process_transfer(b"", meta)
        assert retried.status == "success"
        assert retried.deduplicated is True
        assert retried.saved_filename == first.saved_filename
        assert len(list(dest_dir.iterdir())) == 1
        assert len(copied) == 1

        # Subsequent retry after success returns cached success without duplicate work
        again = coord2.process_transfer(raw, meta)
        assert again.status == "success"
        assert again.deduplicated is True
        assert len(copied) == 1
    finally:
        reg2.close()


def test_cross_device_isolation_and_wrong_payload_conflict(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    dest_dir = tmp_path / "received"
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(dest_dir),
        clipboard_service=ClipboardService(writer=lambda _b: None),
        transfer_registry=reg,
    )

    img_a = _png_bytes((200, 30, 30))
    img_b = _png_bytes((30, 200, 30))

    try:
        res_a = coord.process_transfer(
            img_a,
            TransferMetadata(
                protocol_version=PROTOCOL_VERSION,
                transfer_id="shared-tx-id",
                filename="a.png",
                device_id="device-a",
            ),
        )
        assert res_a.status == "success"
        assert res_a.deduplicated is False

        # Different device reusing the same transfer_id is isolated, not deduplicated to Device A
        res_b = coord.process_transfer(
            img_b,
            TransferMetadata(
                protocol_version=PROTOCOL_VERSION,
                transfer_id="shared-tx-id",
                filename="b.png",
                device_id="device-b",
            ),
        )
        assert res_b.status == "success"
        assert res_b.deduplicated is False
        assert res_b.saved_filename != res_a.saved_filename

        # Same device retrying same transfer_id with DIFFERENT payload must be rejected (409)
        conflict = coord.process_transfer(
            img_b,
            TransferMetadata(
                protocol_version=PROTOCOL_VERSION,
                transfer_id="shared-tx-id",
                filename="a.png",
                device_id="device-a",
            ),
        )
        assert conflict.status == "error"
        assert conflict.error_code == "transfer_id_conflict"
        assert conflict.http_status_code() == 409
    finally:
        reg.close()


def test_partial_retry_detects_missing_or_corrupt_disk_file(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    dest_dir = tmp_path / "received"
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(dest_dir),
        clipboard_service=ClipboardService(
            writer=lambda _b: (_ for _ in ()).throw(ClipboardError("clipboard_busy", "Locked"))
        ),
        transfer_registry=reg,
    )
    raw = _png_bytes((90, 90, 220))
    meta = TransferMetadata(
        protocol_version=PROTOCOL_VERSION,
        transfer_id="tx-corrupt-disk",
        filename="disk.png",
        device_id="device-alpha",
    )
    try:
        res = coord.process_transfer(raw, meta)
        assert res.status == "partial_success"
        saved_path = Path(res.saved_path)

        # Corrupt the file on disk
        saved_path.write_bytes(b"tampered")
        corrupt_retry = coord.process_transfer(raw, meta)
        assert corrupt_retry.status == "error"
        assert corrupt_retry.error_code == "saved_file_corrupt"

        # Delete the file on disk
        saved_path.unlink()
        missing_retry = coord.process_transfer(raw, meta)
        assert missing_retry.status == "error"
        assert missing_retry.error_code == "saved_file_missing"
    finally:
        reg.close()
