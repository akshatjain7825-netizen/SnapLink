"""Typed v2 sharing domain service for streamed files, UTF-8 text/links, and batches."""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from fastapi import UploadFile

from shared.protocol.constants import (
    DEFAULT_MAX_TEXT_BYTES,
    DIRECTION_INBOUND,
    PROTOCOL_V2_VERSION,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.clipboard.windows_clipboard import ClipboardError
from windows.app.services.transfer_coordinator import (
    TransferCoordinator,
    TransferResult,
    TransferTimingMs,
)
from windows.app.storage.files import StorageError, sanitize_general_filename
from windows.app.storage.organizer import compute_smart_subparts
from windows.app.storage.transfer_registry import PersistedBatchRecord, PersistedTransferRecord


class ShareServiceError(RuntimeError):
    """Structured error raised by ShareService for clean HTTP status mapping."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ShareService:
    """Handles v2 streamed files, UTF-8 text/link shares, and batch queue coordination."""

    def __init__(self, coordinator: TransferCoordinator) -> None:
        self.coordinator = coordinator

    def create_batch(
        self,
        *,
        batch_id: str,
        device_id: str,
        mode: str,
        total_items: int,
        declared_total_bytes: int | None,
        clipboard_policy: str,
    ) -> PersistedBatchRecord:
        if self.coordinator.transfer_registry is None:
            raise ShareServiceError("registry_unavailable", "Transfer registry unavailable.", 503)

        cleaned_id = batch_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            raise ShareServiceError("invalid_batch_id", "batch_id must be 1..128 characters.", 400)
        if total_items < 1 or total_items > self.coordinator.max_batch_items:
            raise ShareServiceError(
                "batch_item_limit_exceeded",
                f"Batch item count ({total_items}) exceeds limit ({self.coordinator.max_batch_items}).",
                400,
            )
        if declared_total_bytes is not None and declared_total_bytes > self.coordinator.max_batch_bytes:
            raise ShareServiceError(
                "batch_size_limit_exceeded",
                f"Batch size exceeds limit of {self.coordinator.max_batch_bytes} bytes.",
                413,
            )
        if mode not in {"gallery", "files"}:
            raise ShareServiceError("invalid_batch_mode", "Batch mode must be 'gallery' or 'files'.", 400)
        if clipboard_policy not in {"none", "last_image"}:
            raise ShareServiceError("invalid_clipboard_policy", "Invalid batch clipboard_policy.", 400)

        existing = self.coordinator.transfer_registry.get_batch(cleaned_id)
        if existing is not None:
            if existing.device_id != device_id:
                raise ShareServiceError("batch_id_conflict", "Batch ID belongs to another device.", 409)
            return existing

        return self.coordinator.transfer_registry.create_batch(
            batch_id=cleaned_id,
            device_id=device_id,
            mode=mode,
            total_items=total_items,
            clipboard_policy=clipboard_policy,
        )

    def get_batch_for_device(self, batch_id: str, device_id: str) -> tuple[PersistedBatchRecord, list[PersistedTransferRecord]]:
        if self.coordinator.transfer_registry is None:
            raise ShareServiceError("registry_unavailable", "Transfer registry unavailable.", 503)
        batch = self.coordinator.transfer_registry.get_batch(batch_id)
        if batch is None or batch.device_id != device_id:
            raise ShareServiceError("batch_not_found", "Batch not found.", 404)
        items = self.coordinator.transfer_registry.list_batch_items(batch_id, device_id)
        return batch, items

    def cancel_batch(self, batch_id: str, device_id: str) -> PersistedBatchRecord:
        if self.coordinator.transfer_registry is None:
            raise ShareServiceError("registry_unavailable", "Transfer registry unavailable.", 503)
        batch = self.coordinator.transfer_registry.cancel_batch(batch_id, device_id)
        if batch is None:
            raise ShareServiceError("batch_not_found", "Batch not found.", 404)
        return batch

    def finalize_batch_clipboard(self, batch_id: str, device_id: str) -> dict[str, object]:
        batch, items = self.get_batch_for_device(batch_id, device_id)
        clipboard_status = "skipped"
        copied_filename: str | None = None

        if batch.mode == "gallery" and batch.clipboard_policy == "last_image" and batch.status != "canceled":
            successful_images = [
                it for it in items if it.kind == TRANSFER_KIND_IMAGE and it.status in {"success", "partial_success"} and it.saved_path
            ]
            if successful_images:
                last_item = successful_images[-1]
                path = Path(last_item.saved_path)  # type: ignore[arg-type]
                if path.is_file():
                    raw = path.read_bytes()
                    try:
                        self.coordinator.clipboard_service.copy_image_bytes(raw)
                        clipboard_status = "ok"
                        copied_filename = last_item.saved_filename
                    except ClipboardError:
                        clipboard_status = "failed"

        return {
            "status": "ok",
            "batch_id": batch.batch_id,
            "batch_status": batch.status,
            "completed_items": batch.completed_items,
            "failed_items": batch.failed_items,
            "clipboard_status": clipboard_status,
            "copied_filename": copied_filename,
        }

    async def process_streamed_file_upload(
        self,
        *,
        upload: UploadFile,
        transfer_id: str,
        device_id: str,
        device_name: str | None,
        raw_filename: str | None,
        declared_mime: str | None,
        declared_size: int | None,
        declared_sha256: str | None,
        batch_id: str | None,
        copy_file_ref: bool = False,
    ) -> TransferResult:
        """Stream an arbitrary binary file directly to disk without buffering it in RAM."""
        total_start_ns = time.perf_counter_ns()
        cleaned_id = transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            await upload.close()
            raise ShareServiceError("invalid_transfer_id", "transfer_id must be 1..128 characters.", 400)

        self._check_batch_not_canceled(batch_id, device_id)

        registry = self.coordinator.transfer_registry
        existing = (
            registry.get_transfer(device_id, cleaned_id, DIRECTION_INBOUND)
            if registry is not None
            else None
        )
        if existing is not None and existing.kind != TRANSFER_KIND_FILE:
            await upload.close()
            raise ShareServiceError("transfer_id_conflict", "transfer_id belongs to a different kind.", 409)

        safe_stem, safe_ext, is_suspicious = sanitize_general_filename(
            raw_filename or upload.filename,
            fallback_stem="file",
        )
        if is_suspicious and self.coordinator.suspicious_file_policy == "deny":
            await upload.close()
            raise ShareServiceError(
                "suspicious_file_blocked",
                f"Blocked potentially dangerous executable or script file type '{safe_ext}'.",
                403,
            )

        warning_code = "executable_or_script" if is_suspicious else None
        subparts = compute_smart_subparts(
            self.coordinator.smart_folder_mode,
            kind=TRANSFER_KIND_FILE,
            extension=safe_ext,
            device_name=device_name or device_id,
            date_format=self.coordinator.smart_folder_date_format,
        )

        storage = self.coordinator.storage_service
        try:
            target_dir, tmp_path = storage.create_temp_stage_file(subparts)
            if declared_size is not None:
                if declared_size <= 0 or declared_size > self.coordinator.max_file_bytes:
                    raise ShareServiceError(
                        "payload_too_large" if declared_size > 0 else "empty_payload",
                        f"File size must be between 1 and {self.coordinator.max_file_bytes} bytes.",
                        413 if declared_size > 0 else 400,
                    )
                storage.check_free_space(target_dir, declared_size)
        except StorageError as exc:
            await upload.close()
            raise ShareServiceError(exc.code, exc.message, 507 if exc.code == "insufficient_disk_space" else 500) from exc

        hasher = hashlib.sha256()
        total_bytes = 0
        chunk_size = 256 * 1024  # 256 KiB fixed bounded memory buffer
        save_start_ns = time.perf_counter_ns()

        try:
            with open(tmp_path, "wb") as handle:
                while True:
                    chunk = await upload.read(chunk_size)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > self.coordinator.max_file_bytes:
                        raise ShareServiceError(
                            "payload_too_large",
                            f"File exceeds maximum allowed size of {self.coordinator.max_file_bytes} bytes.",
                            413,
                        )
                    hasher.update(chunk)
                    await asyncio.to_thread(handle.write, chunk)
                await asyncio.to_thread(handle.flush)
                await asyncio.to_thread(os.fsync, handle.fileno())
        except ShareServiceError:
            storage._unlink_quietly(tmp_path)
            raise
        except OSError as exc:
            storage._unlink_quietly(tmp_path)
            raise ShareServiceError("storage_write_error", f"Failed writing streamed file: {exc}", 500) from exc
        finally:
            await upload.close()

        if total_bytes == 0:
            storage._unlink_quietly(tmp_path)
            raise ShareServiceError("empty_payload", "Uploaded file is empty.", 400)

        actual_sha256 = hasher.hexdigest()

        # Verify declared metadata
        if declared_size is not None and declared_size != total_bytes:
            storage._unlink_quietly(tmp_path)
            self._record_failed_batch_item(
                device_id=device_id,
                transfer_id=cleaned_id,
                batch_id=batch_id,
                kind=TRANSFER_KIND_FILE,
                filename=raw_filename or upload.filename,
                error_code="size_mismatch",
                error_message=f"Declared file_size ({declared_size}) does not match received bytes ({total_bytes}).",
            )
            raise ShareServiceError(
                "size_mismatch",
                f"Declared file_size ({declared_size}) does not match received bytes ({total_bytes}).",
                400,
            )
        if declared_sha256 is not None and declared_sha256.strip().lower() != actual_sha256:
            storage._unlink_quietly(tmp_path)
            self._record_failed_batch_item(
                device_id=device_id,
                transfer_id=cleaned_id,
                batch_id=batch_id,
                kind=TRANSFER_KIND_FILE,
                filename=raw_filename or upload.filename,
                error_code="checksum_mismatch",
                error_message="File SHA-256 checksum mismatch.",
            )
            raise ShareServiceError("checksum_mismatch", "File SHA-256 checksum mismatch.", 400)

        # Persistent idempotency & conflict check (only for prior non-error commits)
        if existing is not None and existing.status != "error":
            storage._unlink_quietly(tmp_path)
            if existing.sha256 and existing.sha256 != actual_sha256:
                raise ShareServiceError(
                    "transfer_id_conflict",
                    "transfer_id was already used with different file content.",
                    409,
                )
            return TransferResult(
                transfer_id=existing.transfer_id,
                protocol_version=PROTOCOL_V2_VERSION,
                status=existing.status,
                image_validation_status=existing.image_validation_status or "skipped",
                file_save_status=existing.file_save_status or "ok",
                clipboard_status=existing.clipboard_status or "skipped",
                deduplicated=True,
                saved_filename=existing.saved_filename,
                saved_path=existing.saved_path,
                file_size=existing.file_size,
                mime_type=existing.mime_type,
                image_width=None,
                image_height=None,
                sha256=existing.sha256,
                error_code=existing.error_code,
                error_message=existing.error_message,
                server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, _elapsed_ms(total_start_ns)),
                kind=TRANSFER_KIND_FILE,
                direction=DIRECTION_INBOUND,
                device_id=device_id,
                storage_relpath=existing.storage_relpath,
                original_filename=existing.original_filename,
                warning_code=existing.warning_code,
                batch_id=existing.batch_id,
            )

        try:
            storage.check_free_space(target_dir, 0)
            seq = self.coordinator._next_sequence()
            saved = storage.commit_staged_file(
                tmp_path=tmp_path,
                target_dir=target_dir,
                raw_filename=f"{safe_stem}{safe_ext}",
                extension=safe_ext,
                size_bytes=total_bytes,
                sequence=seq,
                preserve_original_name=True,
            )
        except StorageError as exc:
            storage._unlink_quietly(tmp_path)
            raise ShareServiceError(exc.code, exc.message, 500) from exc

        save_ms = _elapsed_ms(save_start_ns)

        clip_status = "skipped"
        clip_ms = 0.0
        status = "success"
        err_code = None
        err_msg = None
        if copy_file_ref and not is_suspicious:
            clip_start_ns = time.perf_counter_ns()
            try:
                self.coordinator.clipboard_service.copy_file_drop([saved.path])
                clip_status = "ok"
            except ClipboardError as exc:
                clip_status = "failed"
                status = "partial_success"
                err_code = exc.code
                err_msg = exc.message
            clip_ms = _elapsed_ms(clip_start_ns)

        guessed_mime = (
            declared_mime.split(";")[0].strip()
            if declared_mime
            else (mimetypes.guess_type(saved.filename)[0] or "application/octet-stream")
        )
        total_ms = _elapsed_ms(total_start_ns)

        result = TransferResult(
            transfer_id=cleaned_id,
            protocol_version=PROTOCOL_V2_VERSION,
            status=status,
            image_validation_status="skipped",
            file_save_status="ok",
            clipboard_status=clip_status,
            deduplicated=False,
            saved_filename=saved.filename,
            saved_path=str(saved.path),
            file_size=saved.size_bytes,
            mime_type=guessed_mime,
            image_width=None,
            image_height=None,
            sha256=actual_sha256,
            error_code=err_code,
            error_message=err_msg,
            server_timing_ms=TransferTimingMs(0.0, save_ms, clip_ms, total_ms),
            kind=TRANSFER_KIND_FILE,
            direction=DIRECTION_INBOUND,
            device_id=device_id,
            storage_relpath=saved.relative_path,
            original_filename=raw_filename or upload.filename,
            warning_code=warning_code,
            batch_id=batch_id,
        )
        self._persist_v2_record(result)
        self.coordinator._notify_completed(result)
        return result

    def process_text_transfer(
        self,
        *,
        transfer_id: str,
        device_id: str,
        device_name: str | None,
        text: str,
        kind: str = TRANSFER_KIND_TEXT,
        title: str | None = None,
        copy_to_clipboard: bool = True,
        save_to_file: bool = False,
        batch_id: str | None = None,
    ) -> TransferResult:
        """Process a UTF-8 text or inert link share with optional clipboard & file persistence."""
        total_start_ns = time.perf_counter_ns()
        cleaned_id = transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            raise ShareServiceError("invalid_transfer_id", "transfer_id must be 1..128 characters.", 400)
        if kind not in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
            raise ShareServiceError("invalid_kind", "Text transfer kind must be 'text' or 'url'.", 400)
        if not text:
            raise ShareServiceError("empty_payload", "Text payload must not be empty.", 400)

        encoded = text.encode("utf-8")
        if len(encoded) > DEFAULT_MAX_TEXT_BYTES:
            raise ShareServiceError(
                "payload_too_large",
                f"Text exceeds maximum size of {DEFAULT_MAX_TEXT_BYTES} bytes.",
                413,
            )

        self._check_batch_not_canceled(batch_id, device_id)
        digest = hashlib.sha256(encoded).hexdigest()

        registry = self.coordinator.transfer_registry
        existing = (
            registry.get_transfer(device_id, cleaned_id, DIRECTION_INBOUND)
            if registry is not None
            else None
        )
        if existing is not None:
            if existing.kind != kind or (existing.sha256 and existing.sha256 != digest):
                raise ShareServiceError(
                    "transfer_id_conflict",
                    "transfer_id was already used with different text content.",
                    409,
                )
            if existing.status == "success":
                return TransferResult(
                    transfer_id=existing.transfer_id,
                    protocol_version=PROTOCOL_V2_VERSION,
                    status=existing.status,
                    image_validation_status="skipped",
                    file_save_status=existing.file_save_status or "skipped",
                    clipboard_status=existing.clipboard_status or "skipped",
                    deduplicated=True,
                    saved_filename=existing.saved_filename,
                    saved_path=existing.saved_path,
                    file_size=existing.file_size,
                    mime_type=existing.mime_type,
                    image_width=None,
                    image_height=None,
                    sha256=existing.sha256,
                    error_code=existing.error_code,
                    error_message=existing.error_message,
                    server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, _elapsed_ms(total_start_ns)),
                    kind=existing.kind,
                    direction=DIRECTION_INBOUND,
                    device_id=device_id,
                    storage_relpath=existing.storage_relpath,
                    original_filename=existing.original_filename,
                    batch_id=existing.batch_id,
                )

        saved_filename: str | None = None
        saved_path: str | None = None
        storage_relpath: str | None = None
        file_save_status = "skipped"
        save_ms = 0.0

        if save_to_file:
            save_start_ns = time.perf_counter_ns()
            subparts = compute_smart_subparts(
                self.coordinator.smart_folder_mode,
                kind=kind,
                extension=".txt",
                device_name=device_name or device_id,
                date_format=self.coordinator.smart_folder_date_format,
            )
            seq = self.coordinator._next_sequence()
            hint = title or ("link" if kind == TRANSFER_KIND_URL else "note")
            saved = self.coordinator.storage_service.save_bytes_atomically(
                encoded,
                hint,
                ".txt",
                seq,
                subparts=subparts,
                preserve_original_name=False,
            )
            saved_filename = saved.filename
            saved_path = str(saved.path)
            storage_relpath = saved.relative_path
            file_save_status = "ok"
            save_ms = _elapsed_ms(save_start_ns)

        clip_status = "skipped"
        clip_ms = 0.0
        status = "success"
        err_code = None
        err_msg = None

        if copy_to_clipboard and self.coordinator.auto_copy_received_text:
            clip_start_ns = time.perf_counter_ns()
            try:
                self.coordinator.clipboard_service.copy_unicode_text(text)
                clip_status = "ok"
            except ClipboardError as exc:
                clip_status = "failed"
                status = "partial_success" if save_to_file else "error"
                err_code = exc.code
                err_msg = exc.message
            clip_ms = _elapsed_ms(clip_start_ns)

        total_ms = _elapsed_ms(total_start_ns)
        result = TransferResult(
            transfer_id=cleaned_id,
            protocol_version=PROTOCOL_V2_VERSION,
            status=status,
            image_validation_status="skipped",
            file_save_status=file_save_status,
            clipboard_status=clip_status,
            deduplicated=existing is not None,
            saved_filename=saved_filename,
            saved_path=saved_path,
            file_size=len(encoded),
            mime_type="text/plain; charset=utf-8",
            image_width=None,
            image_height=None,
            sha256=digest,
            error_code=err_code,
            error_message=err_msg,
            server_timing_ms=TransferTimingMs(0.0, save_ms, clip_ms, total_ms),
            kind=kind,
            direction=DIRECTION_INBOUND,
            device_id=device_id,
            storage_relpath=storage_relpath,
            original_filename=title,
            batch_id=batch_id,
        )
        optin = self.coordinator.save_text_history_content
        self._persist_v2_record(
            result,
            text_preview_optin=optin,
            text_content=text if optin else None,
        )
        self.coordinator._notify_completed(result)
        return result

    def _record_failed_batch_item(
        self,
        *,
        device_id: str,
        transfer_id: str,
        batch_id: str | None,
        kind: str,
        filename: str | None,
        error_code: str,
        error_message: str,
    ) -> None:
        if not batch_id or self.coordinator.transfer_registry is None:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        self.coordinator.transfer_registry.upsert_transfer(
            PersistedTransferRecord(
                device_id=device_id,
                transfer_id=transfer_id,
                direction=DIRECTION_INBOUND,
                kind=kind,
                batch_id=batch_id,
                status="error",
                image_validation_status="failed",
                file_save_status="skipped",
                clipboard_status="skipped",
                saved_filename=None,
                storage_relpath=None,
                saved_path=None,
                file_size=None,
                mime_type=None,
                image_width=None,
                image_height=None,
                sha256=None,
                error_code=error_code,
                error_message=error_message,
                validate_ms=0.0,
                save_ms=0.0,
                clipboard_ms=0.0,
                total_ms=0.0,
                created_at=now_iso,
                updated_at=now_iso,
                original_filename=filename,
            )
        )
        self.coordinator.transfer_registry.refresh_batch_counts(batch_id)

    def _check_batch_not_canceled(self, batch_id: str | None, device_id: str) -> None:
        if not batch_id or self.coordinator.transfer_registry is None:
            return
        batch = self.coordinator.transfer_registry.get_batch(batch_id)
        if batch is None or batch.device_id != device_id:
            raise ShareServiceError("batch_not_found", "Referenced batch_id was not found.", 404)
        if batch.status == "canceled":
            raise ShareServiceError("batch_canceled", "Batch transfer has been canceled.", 409)

    def _persist_v2_record(
        self,
        result: TransferResult,
        *,
        text_preview_optin: bool = False,
        text_content: str | None = None,
    ) -> None:
        registry = self.coordinator.transfer_registry
        if registry is None:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        registry.upsert_transfer(
            PersistedTransferRecord(
                device_id=result.device_id or "anonymous",
                transfer_id=result.transfer_id,
                direction=result.direction,
                kind=result.kind,
                batch_id=result.batch_id,
                status=result.status,
                image_validation_status=result.image_validation_status,
                file_save_status=result.file_save_status,
                clipboard_status=result.clipboard_status,
                saved_filename=result.saved_filename,
                storage_relpath=result.storage_relpath or result.saved_filename,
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
                original_filename=result.original_filename,
                text_preview_optin=text_preview_optin,
                text_content=text_content,
                warning_code=result.warning_code,
            )
        )
        if result.batch_id:
            registry.refresh_batch_counts(result.batch_id)


def _elapsed_ms(start_ns: int) -> float:
    return round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
