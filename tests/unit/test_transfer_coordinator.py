"""Unit tests for TransferCoordinator idempotency, partial-success retry, and concurrency."""

from __future__ import annotations

import concurrent.futures
import io
from pathlib import Path

from PIL import Image

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.services.transfer_coordinator import TransferCoordinator, TransferMetadata
from windows.app.storage.files import StorageService


def _png_bytes(color: tuple[int, int, int] = (20, 180, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(buf, format="PNG")
    return buf.getvalue()


def test_idempotency_prevents_duplicate_file_writes(tmp_path: Path) -> None:
    copied: list[bytes] = []
    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=copied.append),
    )
    raw = _png_bytes()
    meta = TransferMetadata(protocol_version=PROTOCOL_VERSION, transfer_id="tx-unique-1", filename="shot.png")

    first = coordinator.process_transfer(raw, meta)
    second = coordinator.process_transfer(raw, meta)

    assert first.status == "success"
    assert first.deduplicated is False
    assert second.status == "success"
    assert second.deduplicated is True
    assert first.saved_filename == second.saved_filename
    assert len(list(tmp_path.iterdir())) == 1
    assert len(copied) == 1


def test_partial_success_retry_recovers_clipboard_without_duplicate_file(tmp_path: Path) -> None:
    attempts = {"count": 0}

    def flaky_writer(_dib: bytes) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise ClipboardError("clipboard_busy_or_unavailable", "Clipboard locked by another app")

    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=flaky_writer),
    )
    raw = _png_bytes()
    meta = TransferMetadata(protocol_version=PROTOCOL_VERSION, transfer_id="tx-retry-1", filename="retry.png")

    first = coordinator.process_transfer(raw, meta)
    assert first.status == "partial_success"
    assert first.file_save_status == "ok"
    assert first.clipboard_status == "failed"
    assert first.http_status_code() == 207
    assert len(list(tmp_path.iterdir())) == 1

    retried = coordinator.process_transfer(raw, meta)
    assert retried.status == "success"
    assert retried.deduplicated is True
    assert retried.file_save_status == "ok"
    assert retried.clipboard_status == "ok"
    assert retried.saved_filename == first.saved_filename
    assert len(list(tmp_path.iterdir())) == 1


def test_concurrent_transfers_succeed_without_collisions(tmp_path: Path) -> None:
    written_dibs: list[bytes] = []
    coordinator = TransferCoordinator(
        storage_service=StorageService(tmp_path),
        clipboard_service=ClipboardService(writer=written_dibs.append),
        max_concurrent_uploads=4,
    )

    def submit(idx: int):
        data = _png_bytes(color=(idx * 20 % 255, 100, 150))
        meta = TransferMetadata(
            protocol_version=PROTOCOL_VERSION,
            transfer_id=f"tx-concurrent-{idx}",
            filename="phone.png",
        )
        return coordinator.process_transfer(data, meta)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(submit, range(8)))

    assert all(r.status == "success" for r in results)
    saved_names = {r.saved_filename for r in results}
    assert len(saved_names) == 8
    assert len(list(tmp_path.iterdir())) == 8
    assert len(written_dibs) == 8
