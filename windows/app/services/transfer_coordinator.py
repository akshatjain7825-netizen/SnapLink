"""Thread-safe transfer coordinator handling validation, atomic storage, clipboard, and persistent idempotency."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from shared.protocol.constants import (
    DEFAULT_MAX_BATCH_BYTES,
    DEFAULT_MAX_BATCH_ITEMS,
    DEFAULT_MAX_CONCURRENT_UPLOADS,
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_IMAGE_DIMENSION,
    DEFAULT_MAX_IMAGE_PIXELS,
    DEFAULT_MAX_UPLOAD_BYTES,
    DIRECTION_INBOUND,
    PROTOCOL_VERSION,
    TRANSFER_KIND_IMAGE,
)
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.services.image_validator import ImageValidationError, validate_image_payload
from windows.app.storage.files import StorageError, StorageService
from windows.app.storage.organizer import compute_smart_subparts
from windows.app.storage.transfer_registry import PersistedTransferRecord, TransferRegistry

_ScopeKey = tuple[str, str, str]  # (device_id, transfer_id, direction)


@dataclass(frozen=True, slots=True)
class TransferTimingMs:
    """Server-side processing stage timings in milliseconds."""

    validate_ms: float
    save_ms: float
    clipboard_ms: float
    total_ms: float


@dataclass(frozen=True, slots=True)
class TransferMetadata:
    """Validated metadata accompanying a photograph or typed transfer."""

    protocol_version: str
    transfer_id: str
    filename: str | None = None
    mime_type: str | None = None
    declared_size: int | None = None
    declared_sha256: str | None = None
    capture_timestamp: str | None = None
    edited: bool = False
    device_id: str | None = None
    device_name: str | None = None
    direction: str = DIRECTION_INBOUND
    kind: str = TRANSFER_KIND_IMAGE
    batch_id: str | None = None
    skip_clipboard: bool = False


@dataclass(frozen=True, slots=True)
class TransferResult:
    """Structured acknowledgement returned to the sending client."""

    transfer_id: str
    protocol_version: str
    status: str  # "success" | "partial_success" | "error"
    image_validation_status: str  # "ok" | "failed"
    file_save_status: str  # "ok" | "failed" | "skipped"
    clipboard_status: str  # "ok" | "failed" | "skipped"
    deduplicated: bool
    saved_filename: str | None
    saved_path: str | None
    file_size: int | None
    mime_type: str | None
    image_width: int | None
    image_height: int | None
    sha256: str | None
    error_code: str | None
    error_message: str | None
    server_timing_ms: TransferTimingMs
    kind: str = TRANSFER_KIND_IMAGE
    direction: str = DIRECTION_INBOUND
    device_id: str | None = None
    storage_relpath: str | None = None
    original_filename: str | None = None
    warning_code: str | None = None
    batch_id: str | None = None

    def http_status_code(self) -> int:
        if self.status == "success":
            return 200
        if self.status == "partial_success":
            return 207
        if self.error_code == "transfer_id_conflict":
            return 409
        if self.error_code in {"payload_too_large"}:
            return 413
        if self.error_code in {
            "empty_payload",
            "size_mismatch",
            "invalid_mime_type",
            "checksum_mismatch",
            "unsupported_format",
            "invalid_dimensions",
            "dimensions_too_large",
            "pixel_limit_exceeded",
            "decompression_bomb",
            "corrupt_image",
            "unsupported_protocol_version",
            "invalid_transfer_id",
        }:
            return 400
        if self.error_code == "server_busy":
            return 503
        return 500

    def to_response_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["image_dimensions"] = (
            {"width": self.image_width, "height": self.image_height}
            if self.image_width is not None and self.image_height is not None
            else None
        )
        return payload


class TransferCoordinator:
    """Coordinates image uploads, device-scoped persistent idempotency, storage, and clipboard."""

    def __init__(
        self,
        storage_service: StorageService | None = None,
        clipboard_service: ClipboardService | None = None,
        *,
        transfer_registry: TransferRegistry | None = None,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_batch_items: int = DEFAULT_MAX_BATCH_ITEMS,
        max_batch_bytes: int = DEFAULT_MAX_BATCH_BYTES,
        max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
        max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
        max_concurrent_uploads: int = DEFAULT_MAX_CONCURRENT_UPLOADS,
        smart_folder_mode: str = "flat",
        smart_folder_date_format: str = "%Y-%m-%d",
        suspicious_file_policy: str = "warn",
        save_text_history_content: bool = False,
        auto_copy_received_text: bool = True,
        idempotency_cache_size: int = 500,
        on_transfer_completed: Callable[[TransferResult], None] | None = None,
    ) -> None:
        self.storage_service = storage_service or StorageService()
        self.clipboard_service = clipboard_service or ClipboardService()
        self.transfer_registry = transfer_registry
        self.max_upload_bytes = max_upload_bytes
        self.max_file_bytes = max_file_bytes
        self.max_batch_items = max_batch_items
        self.max_batch_bytes = max_batch_bytes
        self.max_pixels = max_pixels
        self.max_dimension = max_dimension
        self.smart_folder_mode = smart_folder_mode
        self.smart_folder_date_format = smart_folder_date_format
        self.suspicious_file_policy = suspicious_file_policy
        self.save_text_history_content = save_text_history_content
        self.auto_copy_received_text = auto_copy_received_text
        self._on_transfer_completed = on_transfer_completed

        self._upload_semaphore = threading.BoundedSemaphore(max_concurrent_uploads)
        self._state_lock = threading.Lock()
        self._sequence = 0
        self._cache_limit = idempotency_cache_size
        self._completed: OrderedDict[_ScopeKey, TransferResult] = OrderedDict()
        self._inflight_locks: dict[_ScopeKey, threading.Lock] = {}

    def process_transfer(self, data: bytes, meta: TransferMetadata) -> TransferResult:
        """Execute validation, storage, and clipboard commit for a single transfer idempotently."""
        total_start_ns = time.perf_counter_ns()
        effective_device = (meta.device_id or "anonymous").strip() or "anonymous"

        if meta.protocol_version != PROTOCOL_VERSION:
            return self._error_result(
                transfer_id=meta.transfer_id,
                code="unsupported_protocol_version",
                message=f"Unsupported protocol version '{meta.protocol_version}'; expected '{PROTOCOL_VERSION}'.",
                total_start_ns=total_start_ns,
                meta=meta,
                device_id=effective_device,
            )

        cleaned_id = meta.transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            return self._error_result(
                transfer_id=meta.transfer_id,
                code="invalid_transfer_id",
                message="transfer_id must be a non-empty string up to 128 characters.",
                total_start_ns=total_start_ns,
                meta=meta,
                device_id=effective_device,
            )

        if not self._upload_semaphore.acquire(timeout=2.0):
            return self._error_result(
                transfer_id=cleaned_id,
                code="server_busy",
                message="Receiver is busy handling concurrent transfers. Please retry shortly.",
                total_start_ns=total_start_ns,
                meta=meta,
                device_id=effective_device,
            )

        scope_key: _ScopeKey = (effective_device, cleaned_id, meta.direction)
        try:
            id_lock = self._get_transfer_lock(scope_key)
            with id_lock:
                existing = self._lookup_existing(scope_key)
                if existing is not None:
                    conflict = self._check_retry_payload_conflict(existing, data, meta, total_start_ns)
                    if conflict is not None:
                        return conflict

                    if existing.status == "success":
                        return self._as_deduplicated(existing)
                    if existing.status == "partial_success" and existing.saved_path:
                        retried = self._retry_clipboard_from_disk(existing, scope_key, meta, total_start_ns)
                        self._notify_completed(retried)
                        return retried
                    if existing.status == "error" and existing.image_validation_status == "failed":
                        return self._as_deduplicated(existing)

                result = self._execute_pipeline(data, meta, cleaned_id, effective_device, total_start_ns)
                self._persist_result(scope_key, meta, result)
                self._notify_completed(result)
                return result
        finally:
            self._upload_semaphore.release()

    def _lookup_existing(self, scope_key: _ScopeKey) -> TransferResult | None:
        cached = self._get_cached(scope_key)
        if cached is not None:
            return cached
        if self.transfer_registry is None:
            return None
        persisted = self.transfer_registry.get_transfer(*scope_key)
        if persisted is None:
            return None
        reconstructed = _persisted_to_result(persisted)
        self._store_cached(scope_key, reconstructed)
        return reconstructed

    def _check_retry_payload_conflict(
        self,
        existing: TransferResult,
        data: bytes,
        meta: TransferMetadata,
        total_start_ns: int,
    ) -> TransferResult | None:
        if existing.kind != meta.kind:
            return self._error_result(
                transfer_id=existing.transfer_id,
                code="transfer_id_conflict",
                message="transfer_id is already associated with a different transfer kind.",
                total_start_ns=total_start_ns,
                meta=meta,
                device_id=existing.device_id,
            )

        if existing.sha256 and data:
            incoming_sha = hashlib.sha256(data).hexdigest()
            if incoming_sha != existing.sha256 or (
                existing.file_size is not None and len(data) != existing.file_size
            ):
                return self._error_result(
                    transfer_id=existing.transfer_id,
                    code="transfer_id_conflict",
                    message="transfer_id was already used with different payload content.",
                    total_start_ns=total_start_ns,
                    meta=meta,
                    device_id=existing.device_id,
                )
        return None

    def _execute_pipeline(
        self,
        data: bytes,
        meta: TransferMetadata,
        transfer_id: str,
        effective_device: str,
        total_start_ns: int,
    ) -> TransferResult:
        val_start_ns = time.perf_counter_ns()
        try:
            validated = validate_image_payload(
                data,
                declared_size=meta.declared_size,
                declared_sha256=meta.declared_sha256,
                declared_mime_type=meta.mime_type,
                max_upload_bytes=self.max_upload_bytes,
                max_pixels=self.max_pixels,
                max_dimension=self.max_dimension,
            )
        except ImageValidationError as exc:
            validate_ms = _elapsed_ms(val_start_ns)
            return TransferResult(
                transfer_id=transfer_id,
                protocol_version=PROTOCOL_VERSION,
                status="error",
                image_validation_status="failed",
                file_save_status="skipped",
                clipboard_status="skipped",
                deduplicated=False,
                saved_filename=None,
                saved_path=None,
                file_size=None,
                mime_type=None,
                image_width=None,
                image_height=None,
                sha256=None,
                error_code=exc.code,
                error_message=exc.message,
                server_timing_ms=TransferTimingMs(
                    validate_ms=validate_ms,
                    save_ms=0.0,
                    clipboard_ms=0.0,
                    total_ms=_elapsed_ms(total_start_ns),
                ),
                kind=meta.kind,
                direction=meta.direction,
                device_id=effective_device,
            )
        validate_ms = _elapsed_ms(val_start_ns)

        save_start_ns = time.perf_counter_ns()
        seq = self._next_sequence()
        subparts = compute_smart_subparts(
            self.smart_folder_mode,
            kind=meta.kind,
            extension=validated.extension,
            device_name=meta.device_name or effective_device,
            date_format=self.smart_folder_date_format,
        )
        try:
            saved = self.storage_service.save_bytes_atomically(
                validated.raw_bytes,
                meta.filename,
                validated.extension,
                seq,
                subparts=subparts,
            )
        except StorageError as exc:
            save_ms = _elapsed_ms(save_start_ns)
            return TransferResult(
                transfer_id=transfer_id,
                protocol_version=PROTOCOL_VERSION,
                status="error",
                image_validation_status="ok",
                file_save_status="failed",
                clipboard_status="skipped",
                deduplicated=False,
                saved_filename=None,
                saved_path=None,
                file_size=len(validated.raw_bytes),
                mime_type=validated.mime_type,
                image_width=validated.width,
                image_height=validated.height,
                sha256=validated.sha256,
                error_code=exc.code,
                error_message=exc.message,
                server_timing_ms=TransferTimingMs(
                    validate_ms=validate_ms,
                    save_ms=save_ms,
                    clipboard_ms=0.0,
                    total_ms=_elapsed_ms(total_start_ns),
                ),
                kind=meta.kind,
                direction=meta.direction,
                device_id=effective_device,
            )
        save_ms = _elapsed_ms(save_start_ns)

        clip_start_ns = time.perf_counter_ns()
        if meta.skip_clipboard:
            clipboard_status = "skipped"
            clipboard_ms = 0.0
        else:
            try:
                self.clipboard_service.copy_image_bytes(validated.raw_bytes)
                clipboard_status = "ok"
            except ClipboardError as exc:
                clipboard_ms = _elapsed_ms(clip_start_ns)
                return TransferResult(
                    transfer_id=transfer_id,
                    protocol_version=PROTOCOL_VERSION,
                    status="partial_success",
                    image_validation_status="ok",
                    file_save_status="ok",
                    clipboard_status="failed",
                    deduplicated=False,
                    saved_filename=saved.filename,
                    saved_path=str(saved.path),
                    file_size=saved.size_bytes,
                    mime_type=validated.mime_type,
                    image_width=validated.width,
                    image_height=validated.height,
                    sha256=validated.sha256,
                    error_code=exc.code,
                    error_message=exc.message,
                    server_timing_ms=TransferTimingMs(
                        validate_ms=validate_ms,
                        save_ms=save_ms,
                        clipboard_ms=clipboard_ms,
                        total_ms=_elapsed_ms(total_start_ns),
                    ),
                    kind=meta.kind,
                    direction=meta.direction,
                    device_id=effective_device,
                    storage_relpath=saved.relative_path,
                    original_filename=meta.filename,
                    batch_id=meta.batch_id,
                )
            clipboard_ms = _elapsed_ms(clip_start_ns)

        return TransferResult(
            transfer_id=transfer_id,
            protocol_version=PROTOCOL_VERSION,
            status="success",
            image_validation_status="ok",
            file_save_status="ok",
            clipboard_status=clipboard_status,
            deduplicated=False,
            saved_filename=saved.filename,
            saved_path=str(saved.path),
            file_size=saved.size_bytes,
            mime_type=validated.mime_type,
            image_width=validated.width,
            image_height=validated.height,
            sha256=validated.sha256,
            error_code=None,
            error_message=None,
            server_timing_ms=TransferTimingMs(
                validate_ms=validate_ms,
                save_ms=save_ms,
                clipboard_ms=clipboard_ms,
                total_ms=_elapsed_ms(total_start_ns),
            ),
            kind=meta.kind,
            direction=meta.direction,
            device_id=effective_device,
            storage_relpath=saved.relative_path,
            original_filename=meta.filename,
            batch_id=meta.batch_id,
        )

    def _retry_clipboard_from_disk(
        self,
        previous: TransferResult,
        scope_key: _ScopeKey,
        meta: TransferMetadata,
        total_start_ns: int,
    ) -> TransferResult:
        """Retry clipboard commit strictly from the verified saved file without duplicating files."""
        saved_file = Path(previous.saved_path) if previous.saved_path else None
        if saved_file is None or not saved_file.is_file():
            return TransferResult(
                transfer_id=previous.transfer_id,
                protocol_version=previous.protocol_version,
                status="error",
                image_validation_status="ok",
                file_save_status="failed",
                clipboard_status="skipped",
                deduplicated=True,
                saved_filename=previous.saved_filename,
                saved_path=previous.saved_path,
                file_size=previous.file_size,
                mime_type=previous.mime_type,
                image_width=previous.image_width,
                image_height=previous.image_height,
                sha256=previous.sha256,
                error_code="saved_file_missing",
                error_message="Saved file is no longer available on disk for clipboard retry.",
                server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, _elapsed_ms(total_start_ns)),
                kind=previous.kind,
                direction=previous.direction,
                device_id=previous.device_id,
            )

        disk_bytes = saved_file.read_bytes()
        if previous.sha256 and hashlib.sha256(disk_bytes).hexdigest() != previous.sha256:
            return TransferResult(
                transfer_id=previous.transfer_id,
                protocol_version=previous.protocol_version,
                status="error",
                image_validation_status="failed",
                file_save_status="failed",
                clipboard_status="skipped",
                deduplicated=True,
                saved_filename=previous.saved_filename,
                saved_path=previous.saved_path,
                file_size=previous.file_size,
                mime_type=previous.mime_type,
                image_width=previous.image_width,
                image_height=previous.image_height,
                sha256=previous.sha256,
                error_code="saved_file_corrupt",
                error_message="Saved file checksum mismatch on disk; cannot retry clipboard copy.",
                server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, _elapsed_ms(total_start_ns)),
                kind=previous.kind,
                direction=previous.direction,
                device_id=previous.device_id,
            )

        clip_start_ns = time.perf_counter_ns()
        try:
            self.clipboard_service.copy_image_bytes(disk_bytes)
        except ClipboardError as exc:
            clipboard_ms = _elapsed_ms(clip_start_ns)
            updated = TransferResult(
                transfer_id=previous.transfer_id,
                protocol_version=previous.protocol_version,
                status="partial_success",
                image_validation_status="ok",
                file_save_status="ok",
                clipboard_status="failed",
                deduplicated=True,
                saved_filename=previous.saved_filename,
                saved_path=previous.saved_path,
                file_size=previous.file_size,
                mime_type=previous.mime_type,
                image_width=previous.image_width,
                image_height=previous.image_height,
                sha256=previous.sha256,
                error_code=exc.code,
                error_message=exc.message,
                server_timing_ms=TransferTimingMs(
                    validate_ms=0.0,
                    save_ms=0.0,
                    clipboard_ms=clipboard_ms,
                    total_ms=_elapsed_ms(total_start_ns),
                ),
                kind=previous.kind,
                direction=previous.direction,
                device_id=previous.device_id,
            )
            self._persist_result(scope_key, meta, updated)
            return updated

        clipboard_ms = _elapsed_ms(clip_start_ns)
        upgraded = TransferResult(
            transfer_id=previous.transfer_id,
            protocol_version=previous.protocol_version,
            status="success",
            image_validation_status="ok",
            file_save_status="ok",
            clipboard_status="ok",
            deduplicated=True,
            saved_filename=previous.saved_filename,
            saved_path=previous.saved_path,
            file_size=previous.file_size,
            mime_type=previous.mime_type,
            image_width=previous.image_width,
            image_height=previous.image_height,
            sha256=previous.sha256,
            error_code=None,
            error_message=None,
            server_timing_ms=TransferTimingMs(
                validate_ms=0.0,
                save_ms=0.0,
                clipboard_ms=clipboard_ms,
                total_ms=_elapsed_ms(total_start_ns),
            ),
            kind=previous.kind,
            direction=previous.direction,
            device_id=previous.device_id,
        )
        self._persist_result(scope_key, meta, upgraded)
        return upgraded

    def _persist_result(
        self,
        scope_key: _ScopeKey,
        meta: TransferMetadata,
        result: TransferResult,
    ) -> None:
        self._store_cached(scope_key, result)
        if self.transfer_registry is None:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        device_id, transfer_id, direction = scope_key
        relpath = result.storage_relpath or result.saved_filename
        self.transfer_registry.upsert_transfer(
            PersistedTransferRecord(
                device_id=device_id,
                transfer_id=transfer_id,
                direction=direction,
                kind=result.kind,
                batch_id=meta.batch_id,
                status=result.status,
                image_validation_status=result.image_validation_status,
                file_save_status=result.file_save_status,
                clipboard_status=result.clipboard_status,
                saved_filename=result.saved_filename,
                storage_relpath=relpath,
                saved_path=result.saved_path,
                file_size=result.file_size,
                mime_type=result.mime_type,
                image_width=result.image_width,
                image_height=result.image_height,
                sha256=result.sha256,
                error_code=result.error_code,
                error_message=result.error_message,
                validate_ms=result.server_timing_ms.validate_ms,
                save_ms=result.server_timing_ms.save_ms,
                clipboard_ms=result.server_timing_ms.clipboard_ms,
                total_ms=result.server_timing_ms.total_ms,
                created_at=now_iso,
                updated_at=now_iso,
                original_filename=result.original_filename or meta.filename,
                warning_code=result.warning_code,
            )
        )
        if meta.batch_id:
            self.transfer_registry.refresh_batch_counts(meta.batch_id)

    def _error_result(
        self,
        *,
        transfer_id: str,
        code: str,
        message: str,
        total_start_ns: int,
        meta: TransferMetadata,
        device_id: str | None,
    ) -> TransferResult:
        return TransferResult(
            transfer_id=transfer_id,
            protocol_version=PROTOCOL_VERSION,
            status="error",
            image_validation_status="failed",
            file_save_status="skipped",
            clipboard_status="skipped",
            deduplicated=False,
            saved_filename=None,
            saved_path=None,
            file_size=None,
            mime_type=None,
            image_width=None,
            image_height=None,
            sha256=None,
            error_code=code,
            error_message=message,
            server_timing_ms=TransferTimingMs(
                validate_ms=0.0,
                save_ms=0.0,
                clipboard_ms=0.0,
                total_ms=_elapsed_ms(total_start_ns),
            ),
            kind=meta.kind,
            direction=meta.direction,
            device_id=device_id,
        )

    def _notify_completed(self, result: TransferResult) -> None:
        if self._on_transfer_completed is not None:
            try:
                self._on_transfer_completed(result)
            except Exception:
                pass

    def _next_sequence(self) -> int:
        with self._state_lock:
            self._sequence += 1
            return self._sequence

    def _get_transfer_lock(self, scope_key: _ScopeKey) -> threading.Lock:
        with self._state_lock:
            lock = self._inflight_locks.get(scope_key)
            if lock is None:
                lock = threading.Lock()
                self._inflight_locks[scope_key] = lock
            return lock

    def _get_cached(self, scope_key: _ScopeKey) -> TransferResult | None:
        with self._state_lock:
            result = self._completed.get(scope_key)
            if result is not None:
                self._completed.move_to_end(scope_key)
            return result

    def _store_cached(self, scope_key: _ScopeKey, result: TransferResult) -> None:
        with self._state_lock:
            self._completed[scope_key] = result
            self._completed.move_to_end(scope_key)
            while len(self._completed) > self._cache_limit:
                old_key, _ = self._completed.popitem(last=False)
                self._inflight_locks.pop(old_key, None)

    @staticmethod
    def _as_deduplicated(result: TransferResult) -> TransferResult:
        return TransferResult(
            transfer_id=result.transfer_id,
            protocol_version=result.protocol_version,
            status=result.status,
            image_validation_status=result.image_validation_status,
            file_save_status=result.file_save_status,
            clipboard_status=result.clipboard_status,
            deduplicated=True,
            saved_filename=result.saved_filename,
            saved_path=result.saved_path,
            file_size=result.file_size,
            mime_type=result.mime_type,
            image_width=result.image_width,
            image_height=result.image_height,
            sha256=result.sha256,
            error_code=result.error_code,
            error_message=result.error_message,
            server_timing_ms=result.server_timing_ms,
            kind=result.kind,
            direction=result.direction,
            device_id=result.device_id,
        )


def _persisted_to_result(rec: PersistedTransferRecord) -> TransferResult:
    return TransferResult(
        transfer_id=rec.transfer_id,
        protocol_version=PROTOCOL_VERSION,
        status=rec.status,
        image_validation_status=rec.image_validation_status or "ok",
        file_save_status=rec.file_save_status or "ok",
        clipboard_status=rec.clipboard_status or "ok",
        deduplicated=False,
        saved_filename=rec.saved_filename,
        saved_path=rec.saved_path,
        file_size=rec.file_size,
        mime_type=rec.mime_type,
        image_width=rec.image_width,
        image_height=rec.image_height,
        sha256=rec.sha256,
        error_code=rec.error_code,
        error_message=rec.error_message,
        server_timing_ms=TransferTimingMs(
            validate_ms=rec.validate_ms,
            save_ms=rec.save_ms,
            clipboard_ms=rec.clipboard_ms,
            total_ms=rec.total_ms,
        ),
        kind=rec.kind,
        direction=rec.direction,
        device_id=rec.device_id,
    )


def _elapsed_ms(start_ns: int) -> float:
    return round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
