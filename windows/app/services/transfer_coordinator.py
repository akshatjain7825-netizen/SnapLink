"""Thread-safe transfer coordinator handling validation, atomic storage, clipboard, and idempotency."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from shared.protocol.constants import (
    DEFAULT_MAX_CONCURRENT_UPLOADS,
    DEFAULT_MAX_IMAGE_DIMENSION,
    DEFAULT_MAX_IMAGE_PIXELS,
    DEFAULT_MAX_UPLOAD_BYTES,
    PROTOCOL_VERSION,
)
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.services.image_validator import ImageValidationError, validate_image_payload
from windows.app.storage.files import StorageError, StorageService


@dataclass(frozen=True, slots=True)
class TransferTimingMs:
    """Server-side processing stage timings in milliseconds."""

    validate_ms: float
    save_ms: float
    clipboard_ms: float
    total_ms: float


@dataclass(frozen=True, slots=True)
class TransferMetadata:
    """Validated metadata accompanying a binary photograph upload."""

    protocol_version: str
    transfer_id: str
    filename: str | None = None
    mime_type: str | None = None
    declared_size: int | None = None
    declared_sha256: str | None = None
    capture_timestamp: str | None = None
    edited: bool = False
    device_id: str | None = None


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

    def http_status_code(self) -> int:
        if self.status == "success":
            return 200
        if self.status == "partial_success":
            return 207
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
    """Coordinates image uploads, idempotent retries, atomic disk writes, and serialized clipboard."""

    def __init__(
        self,
        storage_service: StorageService | None = None,
        clipboard_service: ClipboardService | None = None,
        *,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
        max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
        max_concurrent_uploads: int = DEFAULT_MAX_CONCURRENT_UPLOADS,
        idempotency_cache_size: int = 500,
        on_transfer_completed: Callable[[TransferResult], None] | None = None,
    ) -> None:
        self.storage_service = storage_service or StorageService()
        self.clipboard_service = clipboard_service or ClipboardService()
        self.max_upload_bytes = max_upload_bytes
        self.max_pixels = max_pixels
        self.max_dimension = max_dimension
        self._on_transfer_completed = on_transfer_completed

        self._upload_semaphore = threading.BoundedSemaphore(max_concurrent_uploads)
        self._state_lock = threading.Lock()
        self._sequence = 0
        self._cache_limit = idempotency_cache_size
        self._completed: OrderedDict[str, TransferResult] = OrderedDict()
        self._inflight_locks: dict[str, threading.Lock] = {}

    def process_transfer(self, data: bytes, meta: TransferMetadata) -> TransferResult:
        """Execute validation, storage, and clipboard commit for a single transfer idempotently."""
        total_start_ns = time.perf_counter_ns()

        if meta.protocol_version != PROTOCOL_VERSION:
            return self._error_result(
                transfer_id=meta.transfer_id,
                code="unsupported_protocol_version",
                message=f"Unsupported protocol version '{meta.protocol_version}'; expected '{PROTOCOL_VERSION}'.",
                total_start_ns=total_start_ns,
            )

        cleaned_id = meta.transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            return self._error_result(
                transfer_id=meta.transfer_id,
                code="invalid_transfer_id",
                message="transfer_id must be a non-empty string up to 128 characters.",
                total_start_ns=total_start_ns,
            )

        if not self._upload_semaphore.acquire(timeout=2.0):
            return self._error_result(
                transfer_id=cleaned_id,
                code="server_busy",
                message="Receiver is busy handling concurrent transfers. Please retry shortly.",
                total_start_ns=total_start_ns,
            )

        try:
            id_lock = self._get_transfer_lock(cleaned_id)
            with id_lock:
                existing = self._get_cached(cleaned_id)
                if existing is not None:
                    if existing.status == "success":
                        return self._as_deduplicated(existing)
                    if existing.status == "partial_success" and existing.saved_path:
                        retried = self._retry_clipboard_only(existing, data, total_start_ns)
                        self._notify_completed(retried)
                        return retried
                    if existing.status == "error" and existing.image_validation_status == "failed":
                        return self._as_deduplicated(existing)

                result = self._execute_pipeline(data, meta, cleaned_id, total_start_ns)
                self._store_cached(cleaned_id, result)
                self._notify_completed(result)
                return result
        finally:
            self._upload_semaphore.release()

    def _execute_pipeline(
        self,
        data: bytes,
        meta: TransferMetadata,
        transfer_id: str,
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
            )
        validate_ms = _elapsed_ms(val_start_ns)

        save_start_ns = time.perf_counter_ns()
        seq = self._next_sequence()
        try:
            saved = self.storage_service.save_bytes_atomically(
                validated.raw_bytes,
                meta.filename,
                validated.extension,
                seq,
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
            )
        save_ms = _elapsed_ms(save_start_ns)

        clip_start_ns = time.perf_counter_ns()
        try:
            self.clipboard_service.copy_image_bytes(validated.raw_bytes)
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
            )
        clipboard_ms = _elapsed_ms(clip_start_ns)

        return TransferResult(
            transfer_id=transfer_id,
            protocol_version=PROTOCOL_VERSION,
            status="success",
            image_validation_status="ok",
            file_save_status="ok",
            clipboard_status="ok",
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
        )

    def _retry_clipboard_only(
        self,
        previous: TransferResult,
        fallback_bytes: bytes,
        total_start_ns: int,
    ) -> TransferResult:
        """Retry clipboard commit for an already-saved partial_success transfer without duplicating files."""
        image_bytes = fallback_bytes
        if not image_bytes and previous.saved_path:
            saved_file = Path(previous.saved_path)
            if saved_file.is_file():
                image_bytes = saved_file.read_bytes()

        clip_start_ns = time.perf_counter_ns()
        try:
            self.clipboard_service.copy_image_bytes(image_bytes)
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
            )
            self._store_cached(previous.transfer_id, updated)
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
        )
        self._store_cached(previous.transfer_id, upgraded)
        return upgraded

    def _error_result(
        self,
        *,
        transfer_id: str,
        code: str,
        message: str,
        total_start_ns: int,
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

    def _get_transfer_lock(self, transfer_id: str) -> threading.Lock:
        with self._state_lock:
            lock = self._inflight_locks.get(transfer_id)
            if lock is None:
                lock = threading.Lock()
                self._inflight_locks[transfer_id] = lock
            return lock

    def _get_cached(self, transfer_id: str) -> TransferResult | None:
        with self._state_lock:
            result = self._completed.get(transfer_id)
            if result is not None:
                self._completed.move_to_end(transfer_id)
            return result

    def _store_cached(self, transfer_id: str, result: TransferResult) -> None:
        with self._state_lock:
            self._completed[transfer_id] = result
            self._completed.move_to_end(transfer_id)
            while len(self._completed) > self._cache_limit:
                old_id, _ = self._completed.popitem(last=False)
                self._inflight_locks.pop(old_id, None)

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
        )


def _elapsed_ms(start_ns: int) -> float:
    return round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
