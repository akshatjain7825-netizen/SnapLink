"""Durable chunked resumable upload session engine with offset checkpoints and SHA-256 commit."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.protocol.constants import (
    DEFAULT_MAX_STAGING_BYTES,
    DEFAULT_RESUMABLE_CHUNK_BYTES,
    DEFAULT_SESSION_TTL_SECONDS,
    DIRECTION_INBOUND,
    MAX_ACTIVE_SESSIONS_PER_DEVICE,
    MAX_RESUMABLE_CHUNK_BYTES,
    PROTOCOL_V2_VERSION,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
)
from windows.app.clipboard.windows_clipboard import ClipboardError
from windows.app.services.image_validator import ImageValidationError, validate_image_payload
from windows.app.services.transfer_coordinator import (
    TransferCoordinator,
    TransferResult,
    TransferTimingMs,
)
from windows.app.storage.files import StorageError, sanitize_general_filename
from windows.app.storage.organizer import compute_smart_subparts
from windows.app.storage.transfer_registry import (
    PersistedTransferRecord,
    PersistedUploadSession,
    TransferRegistry,
)


class ResumableUploadError(RuntimeError):
    """Structured error raised by ResumableUploadService."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        expected_offset: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.expected_offset = expected_offset


class ResumableUploadService:
    """Manages durable chunked upload sessions, staging checkpoints, recovery, and atomic commits."""

    def __init__(
        self,
        coordinator: TransferCoordinator,
        *,
        max_staging_bytes: int = DEFAULT_MAX_STAGING_BYTES,
        session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
        max_active_per_device: int = MAX_ACTIVE_SESSIONS_PER_DEVICE,
    ) -> None:
        self.coordinator = coordinator
        self.max_staging_bytes = max_staging_bytes
        self.session_ttl_seconds = session_ttl_seconds
        self.max_active_per_device = max_active_per_device
        self._lock = threading.Lock()
        self._session_locks: dict[str, threading.Lock] = {}

    def _get_session_lock(self, session_id: str) -> threading.Lock:
        with self._lock:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._session_locks[session_id] = lock
            return lock

    def _require_registry(self) -> TransferRegistry:
        if self.coordinator.transfer_registry is None:
            raise ResumableUploadError("registry_unavailable", "Transfer registry unavailable.", 503)
        return self.coordinator.transfer_registry

    def _staging_root(self) -> Path:
        root = self.coordinator.storage_service.resolve_target_dir((".snaplink_staging",))
        return root

    def prune_expired_sessions(self) -> int:
        """Delete staging files for expired active sessions and mark them expired."""
        registry = self.coordinator.transfer_registry
        if registry is None:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        expired = registry.list_expired_sessions(now_iso)
        count = 0
        for sess in expired:
            with self._get_session_lock(sess.session_id):
                self._unlink_quietly(Path(sess.staging_path))
                registry.update_upload_session_status(sess.session_id, "expired")
                count += 1
        return count

    def create_or_resume_session(
        self,
        *,
        device_id: str,
        transfer_id: str,
        filename: str | None,
        mime_type: str | None,
        total_size: int,
        expected_sha256: str | None,
        kind: str = TRANSFER_KIND_FILE,
        batch_id: str | None = None,
        requested_chunk_size: int | None = None,
    ) -> tuple[PersistedUploadSession | None, PersistedTransferRecord | None]:
        """Create a new resumable session or return an active resumable checkpoint / completed record."""
        self.prune_expired_sessions()
        registry = self._require_registry()

        cleaned_id = transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            raise ResumableUploadError("invalid_transfer_id", "transfer_id must be 1..128 characters.", 400)
        if kind not in {TRANSFER_KIND_FILE, TRANSFER_KIND_IMAGE}:
            raise ResumableUploadError("invalid_kind", "Resumable upload kind must be 'file' or 'image'.", 400)

        max_allowed = (
            self.coordinator.max_upload_bytes
            if kind == TRANSFER_KIND_IMAGE
            else self.coordinator.max_file_bytes
        )
        if total_size <= 0:
            raise ResumableUploadError("empty_payload", "total_size must be positive.", 400)
        if total_size > max_allowed:
            raise ResumableUploadError(
                "payload_too_large",
                f"total_size ({total_size}) exceeds limit of {max_allowed} bytes.",
                413,
            )

        normalized_sha = expected_sha256.strip().lower() if expected_sha256 else None
        if normalized_sha is not None and len(normalized_sha) != 64:
            raise ResumableUploadError("invalid_checksum", "sha256 must be a 64-character hex digest.", 400)

        if batch_id:
            batch = registry.get_batch(batch_id)
            if batch is None or batch.device_id != device_id:
                raise ResumableUploadError("batch_not_found", "Referenced batch_id was not found.", 404)
            if batch.status == "canceled":
                raise ResumableUploadError("batch_canceled", "Batch transfer has been canceled.", 409)

        # Check already-completed transfer idempotency
        completed = registry.get_transfer(device_id, cleaned_id, DIRECTION_INBOUND)
        if completed is not None and completed.status == "success":
            if (
                completed.file_size is not None and completed.file_size != total_size
            ) or (
                normalized_sha and completed.sha256 and normalized_sha != completed.sha256
            ):
                raise ResumableUploadError(
                    "transfer_id_conflict",
                    "transfer_id was already committed with different content.",
                    409,
                )
            return None, completed

        safe_stem, safe_ext, is_suspicious = sanitize_general_filename(filename, fallback_stem="file")
        if kind == TRANSFER_KIND_FILE and is_suspicious and self.coordinator.suspicious_file_policy == "deny":
            raise ResumableUploadError(
                "suspicious_file_blocked",
                f"Blocked potentially dangerous executable or script file type '{safe_ext}'.",
                403,
            )
        warning_code = "executable_or_script" if (kind == TRANSFER_KIND_FILE and is_suspicious) else None
        safe_filename = f"{safe_stem}{safe_ext}"

        # Check existing resumable session for (device_id, transfer_id)
        existing = registry.get_upload_session_by_transfer(device_id, cleaned_id)
        if existing is not None:
            with self._get_session_lock(existing.session_id):
                if existing.status == "active" and not _is_expired(existing.expires_at):
                    if existing.total_size != total_size or (
                        normalized_sha and existing.expected_sha256 and normalized_sha != existing.expected_sha256
                    ):
                        raise ResumableUploadError(
                            "transfer_id_conflict",
                            "Active resumable session already exists for this transfer_id with different size or hash.",
                            409,
                        )
                    reconciled = self._reconcile_session_file(existing, registry)
                    return reconciled, None
                # Clean old staging file if prior session expired/canceled/failed
                self._unlink_quietly(Path(existing.staging_path))

        # Enforce per-device session count and staging quota
        if registry.count_active_sessions(device_id) >= self.max_active_per_device:
            raise ResumableUploadError(
                "too_many_active_sessions",
                f"Maximum active resumable sessions ({self.max_active_per_device}) reached for this device.",
                429,
            )
        if registry.total_active_staging_bytes() + total_size > self.max_staging_bytes:
            raise ResumableUploadError(
                "staging_quota_exceeded",
                "Total staging quota exceeded. Finish or cancel pending transfers first.",
                507,
            )

        staging_root = self._staging_root()
        try:
            self.coordinator.storage_service.check_free_space(staging_root, total_size)
        except StorageError as exc:
            raise ResumableUploadError(exc.code, exc.message, 507 if exc.code == "insufficient_disk_space" else 500) from exc

        chunk_size = DEFAULT_RESUMABLE_CHUNK_BYTES
        if requested_chunk_size is not None:
            chunk_size = max(64 * 1024, min(MAX_RESUMABLE_CHUNK_BYTES, int(requested_chunk_size)))

        session_id = uuid.uuid4().hex
        staging_path = staging_root / f"{session_id}.part"
        staging_path.write_bytes(b"")

        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self.session_ttl_seconds)
        session = PersistedUploadSession(
            session_id=session_id,
            device_id=device_id,
            transfer_id=cleaned_id,
            kind=kind,
            filename=safe_filename,
            mime_type=mime_type,
            total_size=total_size,
            expected_sha256=normalized_sha,
            acknowledged_offset=0,
            chunk_size=chunk_size,
            staging_path=str(staging_path),
            status="active",
            batch_id=batch_id,
            warning_code=warning_code,
            expires_at=expires.isoformat(),
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
        )
        created = registry.create_upload_session(session)
        return created, None

    def get_session_status(self, session_id: str, device_id: str) -> PersistedUploadSession:
        registry = self._require_registry()
        with self._get_session_lock(session_id):
            session = registry.get_upload_session(session_id)
            if session is None or session.device_id != device_id:
                raise ResumableUploadError("session_not_found", "Upload session not found.", 404)
            if session.status == "active" and _is_expired(session.expires_at):
                self._unlink_quietly(Path(session.staging_path))
                registry.update_upload_session_status(session_id, "expired")
                raise ResumableUploadError("session_expired", "Upload session has expired.", 410)
            if session.status == "active":
                return self._reconcile_session_file(session, registry)
            return session

    def write_chunk(
        self,
        *,
        session_id: str,
        device_id: str,
        offset: int,
        chunk_bytes: bytes,
        chunk_sha256: str | None = None,
    ) -> tuple[PersistedUploadSession, bool]:
        """Write or idempotently verify a single binary chunk at offset. Returns (session, deduplicated)."""
        if not chunk_bytes:
            raise ResumableUploadError("empty_chunk", "Chunk body must not be empty.", 400)
        if len(chunk_bytes) > MAX_RESUMABLE_CHUNK_BYTES:
            raise ResumableUploadError(
                "chunk_too_large",
                f"Chunk size exceeds {MAX_RESUMABLE_CHUNK_BYTES} bytes.",
                413,
            )
        if offset < 0:
            raise ResumableUploadError("invalid_offset", "Chunk offset must be non-negative.", 400)

        if chunk_sha256 is not None:
            actual_chunk_sha = hashlib.sha256(chunk_bytes).hexdigest()
            if chunk_sha256.strip().lower() != actual_chunk_sha:
                raise ResumableUploadError("chunk_checksum_mismatch", "Chunk SHA-256 mismatch.", 400)

        registry = self._require_registry()
        with self._get_session_lock(session_id):
            session = registry.get_upload_session(session_id)
            if session is None or session.device_id != device_id:
                raise ResumableUploadError("session_not_found", "Upload session not found.", 404)
            if session.status == "canceled":
                raise ResumableUploadError("session_canceled", "Upload session was canceled.", 409)
            if session.status == "completed":
                raise ResumableUploadError("session_already_completed", "Upload session is already finalized.", 409)
            if session.status != "active":
                raise ResumableUploadError("session_not_active", f"Upload session status is '{session.status}'.", 409)
            if _is_expired(session.expires_at):
                self._unlink_quietly(Path(session.staging_path))
                registry.update_upload_session_status(session_id, "expired")
                raise ResumableUploadError("session_expired", "Upload session has expired.", 410)

            session = self._reconcile_session_file(session, registry)

            if offset + len(chunk_bytes) > session.total_size:
                raise ResumableUploadError(
                    "chunk_exceeds_total_size",
                    "Chunk offset + length exceeds declared total_size.",
                    400,
                    expected_offset=session.acknowledged_offset,
                )

            staging_file = Path(session.staging_path)

            # Idempotent replay check for previously acknowledged range
            if offset < session.acknowledged_offset:
                if offset + len(chunk_bytes) <= session.acknowledged_offset:
                    with open(staging_file, "rb") as handle:
                        handle.seek(offset)
                        existing_slice = handle.read(len(chunk_bytes))
                    if existing_slice == chunk_bytes:
                        return session, True
                    raise ResumableUploadError(
                        "chunk_conflict",
                        "Chunk bytes conflict with previously acknowledged data at this offset.",
                        409,
                        expected_offset=session.acknowledged_offset,
                    )
                raise ResumableUploadError(
                    "offset_out_of_order",
                    f"Partial overlap with acknowledged offset {session.acknowledged_offset}.",
                    409,
                    expected_offset=session.acknowledged_offset,
                )

            if offset > session.acknowledged_offset:
                raise ResumableUploadError(
                    "offset_out_of_order",
                    f"Expected chunk at offset {session.acknowledged_offset}, received {offset}.",
                    409,
                    expected_offset=session.acknowledged_offset,
                )

            # Durable write at exact acknowledged_offset
            try:
                with open(staging_file, "r+b") as handle:
                    handle.seek(offset)
                    handle.write(chunk_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise ResumableUploadError("storage_write_error", f"Failed writing chunk to staging: {exc}", 500) from exc

            new_offset = offset + len(chunk_bytes)
            updated = registry.update_upload_session_offset(session_id, new_offset)
            assert updated is not None
            return updated, False

    def finalize_session(
        self,
        *,
        session_id: str,
        device_id: str,
        device_name: str | None,
    ) -> TransferResult:
        """Verify complete staged file SHA-256 and atomically commit to final destination."""
        total_start_ns = time.perf_counter_ns()
        registry = self._require_registry()

        with self._get_session_lock(session_id):
            session = registry.get_upload_session(session_id)
            if session is None or session.device_id != device_id:
                raise ResumableUploadError("session_not_found", "Upload session not found.", 404)

            if session.status == "completed":
                existing = registry.get_transfer(device_id, session.transfer_id, DIRECTION_INBOUND)
                if existing is not None:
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
                        image_width=existing.image_width,
                        image_height=existing.image_height,
                        sha256=existing.sha256,
                        error_code=existing.error_code,
                        error_message=existing.error_message,
                        server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, _elapsed_ms(total_start_ns)),
                        kind=existing.kind,
                        direction=DIRECTION_INBOUND,
                        device_id=device_id,
                        storage_relpath=existing.storage_relpath,
                        original_filename=existing.original_filename,
                        warning_code=existing.warning_code,
                        batch_id=existing.batch_id,
                    )

            if session.status != "active":
                raise ResumableUploadError("session_not_active", f"Cannot finalize session with status '{session.status}'.", 409)

            session = self._reconcile_session_file(session, registry)
            if session.acknowledged_offset != session.total_size:
                raise ResumableUploadError(
                    "incomplete_upload",
                    f"Upload incomplete ({session.acknowledged_offset}/{session.total_size} bytes received).",
                    409,
                    expected_offset=session.acknowledged_offset,
                )

            staging_file = Path(session.staging_path)
            if not staging_file.is_file():
                registry.update_upload_session_status(session_id, "failed")
                raise ResumableUploadError("staging_missing", "Staging file is missing on disk.", 500)

            val_start_ns = time.perf_counter_ns()
            actual_sha256 = _hash_file_streaming(staging_file)
            if session.expected_sha256 and actual_sha256 != session.expected_sha256:
                self._unlink_quietly(staging_file)
                registry.update_upload_session_status(session_id, "corrupt")
                if session.batch_id:
                    registry.increment_batch_failed(session.batch_id)
                raise ResumableUploadError("checksum_mismatch", "Final staged file SHA-256 mismatch.", 400)

            image_width: int | None = None
            image_height: int | None = None
            validation_status = "skipped"
            final_ext = Path(session.filename).suffix or ".bin"
            final_mime = session.mime_type or mimetypes.guess_type(session.filename)[0] or "application/octet-stream"
            preserve_name = True

            if session.kind == TRANSFER_KIND_IMAGE:
                raw_bytes = staging_file.read_bytes()
                try:
                    validated = validate_image_payload(
                        raw_bytes,
                        declared_size=session.total_size,
                        declared_sha256=actual_sha256,
                        max_upload_bytes=self.coordinator.max_upload_bytes,
                        max_pixels=self.coordinator.max_pixels,
                        max_dimension=self.coordinator.max_dimension,
                    )
                except ImageValidationError as exc:
                    self._unlink_quietly(staging_file)
                    registry.update_upload_session_status(session_id, "failed")
                    raise ResumableUploadError(exc.code, exc.message, 400) from exc
                image_width = validated.width
                image_height = validated.height
                validation_status = "ok"
                final_ext = validated.extension
                final_mime = validated.mime_type
                preserve_name = False

            validate_ms = _elapsed_ms(val_start_ns)
            save_start_ns = time.perf_counter_ns()

            subparts = compute_smart_subparts(
                self.coordinator.smart_folder_mode,
                kind=session.kind,
                extension=final_ext,
                device_name=device_name or device_id,
                date_format=self.coordinator.smart_folder_date_format,
            )
            storage = self.coordinator.storage_service
            target_dir = storage.resolve_target_dir(subparts)
            seq = self.coordinator._next_sequence()
            saved = storage.commit_staged_file(
                tmp_path=staging_file,
                target_dir=target_dir,
                raw_filename=session.filename,
                extension=final_ext,
                size_bytes=session.total_size,
                sequence=seq,
                preserve_original_name=preserve_name,
            )
            save_ms = _elapsed_ms(save_start_ns)

            clip_status = "skipped"
            clip_ms = 0.0
            status = "success"
            err_code = None
            err_msg = None
            if session.kind == TRANSFER_KIND_IMAGE and not session.batch_id:
                clip_start_ns = time.perf_counter_ns()
                try:
                    self.coordinator.clipboard_service.copy_image_bytes(saved.path.read_bytes())
                    clip_status = "ok"
                except ClipboardError as exc:
                    clip_status = "failed"
                    status = "partial_success"
                    err_code = exc.code
                    err_msg = exc.message
                clip_ms = _elapsed_ms(clip_start_ns)

            total_ms = _elapsed_ms(total_start_ns)
            result = TransferResult(
                transfer_id=session.transfer_id,
                protocol_version=PROTOCOL_V2_VERSION,
                status=status,
                image_validation_status=validation_status,
                file_save_status="ok",
                clipboard_status=clip_status,
                deduplicated=False,
                saved_filename=saved.filename,
                saved_path=str(saved.path),
                file_size=saved.size_bytes,
                mime_type=final_mime,
                image_width=image_width,
                image_height=image_height,
                sha256=actual_sha256,
                error_code=err_code,
                error_message=err_msg,
                server_timing_ms=TransferTimingMs(validate_ms, save_ms, clip_ms, total_ms),
                kind=session.kind,
                direction=DIRECTION_INBOUND,
                device_id=device_id,
                storage_relpath=saved.relative_path,
                original_filename=session.filename,
                warning_code=session.warning_code,
                batch_id=session.batch_id,
            )

            now_iso = datetime.now(timezone.utc).isoformat()
            registry.upsert_transfer(
                PersistedTransferRecord(
                    device_id=device_id,
                    transfer_id=session.transfer_id,
                    direction=DIRECTION_INBOUND,
                    kind=session.kind,
                    batch_id=session.batch_id,
                    status=result.status,
                    image_validation_status=result.image_validation_status,
                    file_save_status=result.file_save_status,
                    clipboard_status=result.clipboard_status,
                    saved_filename=result.saved_filename,
                    storage_relpath=result.storage_relpath,
                    saved_path=result.saved_path,
                    file_size=result.file_size,
                    mime_type=result.mime_type,
                    image_width=result.image_width,
                    image_height=result.image_height,
                    sha256=result.sha256,
                    error_code=result.error_code,
                    error_message=result.error_message,
                    validate_ms=validate_ms,
                    save_ms=save_ms,
                    clipboard_ms=clip_ms,
                    total_ms=total_ms,
                    created_at=now_iso,
                    updated_at=now_iso,
                    original_filename=session.filename,
                    warning_code=session.warning_code,
                )
            )
            registry.update_upload_session_status(session_id, "completed")
            if session.batch_id:
                registry.refresh_batch_counts(session.batch_id)

            self.coordinator._notify_completed(result)
            return result

    def cancel_session(self, session_id: str, device_id: str) -> PersistedUploadSession:
        registry = self._require_registry()
        with self._get_session_lock(session_id):
            session = registry.get_upload_session(session_id)
            if session is None or session.device_id != device_id:
                raise ResumableUploadError("session_not_found", "Upload session not found.", 404)
            if session.status == "completed":
                raise ResumableUploadError("session_already_completed", "Completed sessions cannot be canceled.", 409)
            self._unlink_quietly(Path(session.staging_path))
            updated = registry.update_upload_session_status(session_id, "canceled")
            assert updated is not None
            return updated

    def _reconcile_session_file(
        self,
        session: PersistedUploadSession,
        registry: TransferRegistry,
    ) -> PersistedUploadSession:
        """Align SQLite acknowledged_offset with the real staging file size on disk after crashes/restarts."""
        staging = Path(session.staging_path)
        if not staging.is_file():
            staging.parent.mkdir(parents=True, exist_ok=True)
            staging.write_bytes(b"")
            if session.acknowledged_offset != 0:
                return registry.update_upload_session_offset(session.session_id, 0) or session
            return session

        actual_size = staging.stat().st_size
        if actual_size < session.acknowledged_offset:
            return registry.update_upload_session_offset(session.session_id, actual_size) or session
        if actual_size > session.acknowledged_offset:
            with open(staging, "r+b") as handle:
                handle.truncate(session.acknowledged_offset)
                handle.flush()
                os.fsync(handle.fileno())
        return session

    @staticmethod
    def _unlink_quietly(path: Path) -> None:
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def _hash_file_streaming(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(256 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _is_expired(expires_at_iso: str) -> bool:
    try:
        return datetime.fromisoformat(expires_at_iso) <= datetime.now(timezone.utc)
    except ValueError:
        return True


def _elapsed_ms(start_ns: int) -> float:
    return round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)
