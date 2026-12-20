"""Persistent SQLite transfer & batch registry supporting device-scoped idempotency."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from windows.app.config import get_app_data_dir
from windows.app.storage.migrations import open_snaplink_db


@dataclass(frozen=True, slots=True)
class PersistedTransferRecord:
    """Authoritative SQLite transfer state scoped by (device_id, transfer_id, direction)."""

    device_id: str
    transfer_id: str
    direction: str
    kind: str
    batch_id: str | None
    status: str
    image_validation_status: str | None
    file_save_status: str | None
    clipboard_status: str | None
    saved_filename: str | None
    storage_relpath: str | None
    saved_path: str | None
    file_size: int | None
    mime_type: str | None
    image_width: int | None
    image_height: int | None
    sha256: str | None
    error_code: str | None
    error_message: str | None
    validate_ms: float
    save_ms: float
    clipboard_ms: float
    total_ms: float
    created_at: str
    updated_at: str
    original_filename: str | None = None
    text_preview_optin: bool = False
    text_content: str | None = None
    warning_code: str | None = None


@dataclass(frozen=True, slots=True)
class PersistedBatchRecord:
    """Persisted batch queue state scoped by device_id."""

    batch_id: str
    device_id: str
    direction: str
    mode: str
    total_items: int
    completed_items: int
    failed_items: int
    status: str
    clipboard_policy: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class PersistedUploadSession:
    """Durable resumable chunked upload session state."""

    session_id: str
    device_id: str
    transfer_id: str
    kind: str
    filename: str
    mime_type: str | None
    total_size: int
    expected_sha256: str | None
    acknowledged_offset: int
    chunk_size: int
    staging_path: str
    status: str
    batch_id: str | None
    warning_code: str | None
    expires_at: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class PersistedOutboundOffer:
    """Scoped laptop-to-phone transfer offer waiting for recipient acceptance/download."""

    offer_id: str
    target_device_id: str
    transfer_id: str
    kind: str
    title: str
    mime_type: str | None
    file_size: int
    sha256: str | None
    source_path: str | None
    source_mtime_ns: int | None
    source_size: int | None
    text_content: str | None
    status: str
    bytes_served: int
    expires_at: str
    created_at: str
    updated_at: str
    acknowledged_at: str | None = None


class TransferRegistry:
    """Thread-safe SQLite repository for transfer state, batches, and persistent idempotency."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = (db_path or (get_app_data_dir() / "snaplink.db")).expanduser().resolve()
        self._lock = threading.Lock()
        self._conn = open_snaplink_db(self.db_path)

    def get_transfer(
        self,
        device_id: str,
        transfer_id: str,
        direction: str = "inbound",
    ) -> PersistedTransferRecord | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM transfers
                WHERE device_id = ? AND transfer_id = ? AND direction = ?
                """,
                (device_id, transfer_id, direction),
            ).fetchone()
        return _row_to_record(row) if row is not None else None

    def upsert_transfer(self, record: PersistedTransferRecord) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        created_at = record.created_at or now_iso
        updated_at = record.updated_at or now_iso
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO transfers (
                    device_id, transfer_id, direction, kind, batch_id,
                    status, image_validation_status, file_save_status, clipboard_status,
                    saved_filename, storage_relpath, saved_path,
                    file_size, mime_type, image_width, image_height, sha256,
                    error_code, error_message,
                    validate_ms, save_ms, clipboard_ms, total_ms,
                    created_at, updated_at,
                    original_filename, text_preview_optin, text_content, warning_code
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, transfer_id, direction) DO UPDATE SET
                    status = excluded.status,
                    image_validation_status = excluded.image_validation_status,
                    file_save_status = excluded.file_save_status,
                    clipboard_status = excluded.clipboard_status,
                    saved_filename = COALESCE(excluded.saved_filename, transfers.saved_filename),
                    storage_relpath = COALESCE(excluded.storage_relpath, transfers.storage_relpath),
                    saved_path = COALESCE(excluded.saved_path, transfers.saved_path),
                    file_size = COALESCE(excluded.file_size, transfers.file_size),
                    mime_type = COALESCE(excluded.mime_type, transfers.mime_type),
                    image_width = COALESCE(excluded.image_width, transfers.image_width),
                    image_height = COALESCE(excluded.image_height, transfers.image_height),
                    sha256 = COALESCE(excluded.sha256, transfers.sha256),
                    error_code = excluded.error_code,
                    error_message = excluded.error_message,
                    validate_ms = excluded.validate_ms,
                    save_ms = excluded.save_ms,
                    clipboard_ms = excluded.clipboard_ms,
                    total_ms = excluded.total_ms,
                    updated_at = excluded.updated_at,
                    original_filename = COALESCE(excluded.original_filename, transfers.original_filename),
                    text_preview_optin = excluded.text_preview_optin,
                    text_content = COALESCE(excluded.text_content, transfers.text_content),
                    warning_code = COALESCE(excluded.warning_code, transfers.warning_code)
                """,
                (
                    record.device_id,
                    record.transfer_id,
                    record.direction,
                    record.kind,
                    record.batch_id,
                    record.status,
                    record.image_validation_status,
                    record.file_save_status,
                    record.clipboard_status,
                    record.saved_filename,
                    record.storage_relpath,
                    record.saved_path,
                    record.file_size,
                    record.mime_type,
                    record.image_width,
                    record.image_height,
                    record.sha256,
                    record.error_code,
                    record.error_message,
                    record.validate_ms,
                    record.save_ms,
                    record.clipboard_ms,
                    record.total_ms,
                    created_at,
                    updated_at,
                    record.original_filename,
                    1 if record.text_preview_optin else 0,
                    record.text_content,
                    record.warning_code,
                ),
            )

    def list_transfers_for_device(
        self,
        device_id: str,
        limit: int = 50,
    ) -> list[PersistedTransferRecord]:
        clamped_limit = max(1, min(500, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM transfers
                WHERE device_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (device_id, clamped_limit),
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def list_recent_transfers(self, limit: int = 50) -> list[PersistedTransferRecord]:
        clamped_limit = max(1, min(500, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM transfers
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (clamped_limit,),
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def search_transfers(
        self,
        *,
        device_id: str | None = None,
        direction: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PersistedTransferRecord]:
        """Search and filter persisted transfers with optional device scoping and pagination."""
        clamped_limit = max(1, min(200, int(limit)))
        clamped_offset = max(0, int(offset))
        clauses: list[str] = []
        params: list[object] = []

        if device_id:
            clauses.append("device_id = ?")
            params.append(device_id)
        if direction:
            clauses.append("direction = ?")
            params.append(direction)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if query and query.strip():
            like = f"%{query.strip()}%"
            clauses.append(
                "(COALESCE(saved_filename, '') LIKE ? "
                "OR COALESCE(original_filename, '') LIKE ? "
                "OR COALESCE(storage_relpath, '') LIKE ? "
                "OR COALESCE(text_content, '') LIKE ? "
                "OR transfer_id LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM transfers
            {where_sql}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([clamped_limit, clamped_offset])
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_record(r) for r in rows]

    def delete_transfer(
        self,
        device_id: str,
        transfer_id: str,
        direction: str = "inbound",
    ) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM transfers WHERE device_id = ? AND transfer_id = ? AND direction = ?",
                (device_id, transfer_id, direction),
            )
        return cur.rowcount > 0

    def clear_transfers(self, device_id: str | None = None) -> int:
        with self._lock, self._conn:
            if device_id:
                cur = self._conn.execute("DELETE FROM transfers WHERE device_id = ?", (device_id,))
            else:
                cur = self._conn.execute("DELETE FROM transfers")
        return int(cur.rowcount or 0)

    def prune_transfers_older_than(self, cutoff_iso: str) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM transfers WHERE created_at < ?", (cutoff_iso,))
        return int(cur.rowcount or 0)

    def update_transfer_status(
        self,
        device_id: str,
        transfer_id: str,
        direction: str,
        status: str,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE transfers
                SET status = ?, error_code = ?, error_message = ?, updated_at = ?
                WHERE device_id = ? AND transfer_id = ? AND direction = ?
                """,
                (status, error_code, error_message, now_iso, device_id, transfer_id, direction),
            )

    def create_batch(
        self,
        *,
        batch_id: str,
        device_id: str,
        mode: str,
        total_items: int,
        clipboard_policy: str = "none",
        direction: str = "inbound",
    ) -> PersistedBatchRecord:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO batches (
                    batch_id, device_id, direction, mode, total_items,
                    completed_items, failed_items, status, clipboard_policy,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 0, 0, 'transferring', ?, ?, ?)
                """,
                (batch_id, device_id, direction, mode, total_items, clipboard_policy, now_iso, now_iso),
            )
        return self.get_batch(batch_id)  # type: ignore[return-value]

    def get_batch(self, batch_id: str) -> PersistedBatchRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
        return _row_to_batch(row) if row is not None else None

    def refresh_batch_counts(self, batch_id: str) -> PersistedBatchRecord | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            counts = self._conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status IN ('success', 'partial_success') THEN 1 ELSE 0 END) AS ok_cnt,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS err_cnt
                FROM transfers
                WHERE batch_id = ?
                """,
                (batch_id,),
            ).fetchone()
            ok_cnt = int(counts["ok_cnt"] or 0) if counts else 0
            err_cnt = int(counts["err_cnt"] or 0) if counts else 0
            total = int(row["total_items"])
            status = row["status"]
            if status != "canceled" and (ok_cnt + err_cnt) >= total:
                if err_cnt == 0:
                    status = "completed"
                elif ok_cnt > 0:
                    status = "partial_failure"
                else:
                    status = "failed"

            self._conn.execute(
                """
                UPDATE batches
                SET completed_items = ?, failed_items = ?, status = ?, updated_at = ?
                WHERE batch_id = ?
                """,
                (ok_cnt, err_cnt, status, now_iso, batch_id),
            )
        return self.get_batch(batch_id)

    def cancel_batch(self, batch_id: str, device_id: str) -> PersistedBatchRecord | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE batches
                SET status = 'canceled', updated_at = ?
                WHERE batch_id = ? AND device_id = ?
                """,
                (now_iso, batch_id, device_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_batch(batch_id)

    def increment_batch_failed(self, batch_id: str) -> PersistedBatchRecord | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            ok_cnt = int(row["completed_items"])
            err_cnt = int(row["failed_items"]) + 1
            total = int(row["total_items"])
            status = row["status"]
            if status != "canceled" and (ok_cnt + err_cnt) >= total:
                status = "partial_failure" if ok_cnt > 0 else "failed"
            self._conn.execute(
                "UPDATE batches SET failed_items = ?, status = ?, updated_at = ? WHERE batch_id = ?",
                (err_cnt, status, now_iso, batch_id),
            )
        return self.get_batch(batch_id)

    def list_batch_items(self, batch_id: str, device_id: str) -> list[PersistedTransferRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM transfers
                WHERE batch_id = ? AND device_id = ?
                ORDER BY id ASC
                """,
                (batch_id, device_id),
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def create_upload_session(self, session: PersistedUploadSession) -> PersistedUploadSession:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO upload_sessions (
                    session_id, device_id, transfer_id, kind, filename, mime_type,
                    total_size, expected_sha256, acknowledged_offset, chunk_size,
                    staging_path, status, batch_id, warning_code,
                    expires_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, transfer_id) DO UPDATE SET
                    session_id = excluded.session_id,
                    kind = excluded.kind,
                    filename = excluded.filename,
                    mime_type = excluded.mime_type,
                    total_size = excluded.total_size,
                    expected_sha256 = excluded.expected_sha256,
                    acknowledged_offset = excluded.acknowledged_offset,
                    chunk_size = excluded.chunk_size,
                    staging_path = excluded.staging_path,
                    status = excluded.status,
                    batch_id = excluded.batch_id,
                    warning_code = excluded.warning_code,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (
                    session.session_id,
                    session.device_id,
                    session.transfer_id,
                    session.kind,
                    session.filename,
                    session.mime_type,
                    session.total_size,
                    session.expected_sha256,
                    session.acknowledged_offset,
                    session.chunk_size,
                    session.staging_path,
                    session.status,
                    session.batch_id,
                    session.warning_code,
                    session.expires_at,
                    session.created_at,
                    session.updated_at,
                ),
            )
        return self.get_upload_session(session.session_id)  # type: ignore[return-value]

    def get_upload_session(self, session_id: str) -> PersistedUploadSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM upload_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return _row_to_upload_session(row) if row is not None else None

    def get_upload_session_by_transfer(
        self,
        device_id: str,
        transfer_id: str,
    ) -> PersistedUploadSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM upload_sessions WHERE device_id = ? AND transfer_id = ?",
                (device_id, transfer_id),
            ).fetchone()
        return _row_to_upload_session(row) if row is not None else None

    def update_upload_session_offset(
        self,
        session_id: str,
        acknowledged_offset: int,
    ) -> PersistedUploadSession | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE upload_sessions
                SET acknowledged_offset = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (acknowledged_offset, now_iso, session_id),
            )
        return self.get_upload_session(session_id)

    def update_upload_session_status(
        self,
        session_id: str,
        status: str,
    ) -> PersistedUploadSession | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE upload_sessions
                SET status = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (status, now_iso, session_id),
            )
        return self.get_upload_session(session_id)

    def count_active_sessions(self, device_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM upload_sessions WHERE device_id = ? AND status = 'active'",
                (device_id,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def total_active_staging_bytes(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(total_size), 0) AS total FROM upload_sessions WHERE status = 'active'"
            ).fetchone()
        return int(row["total"]) if row else 0

    def list_expired_sessions(self, now_iso: str) -> list[PersistedUploadSession]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM upload_sessions WHERE status = 'active' AND expires_at <= ?",
                (now_iso,),
            ).fetchall()
        return [_row_to_upload_session(r) for r in rows]

    def create_outbound_offer(self, offer: PersistedOutboundOffer) -> PersistedOutboundOffer:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO outbound_offers (
                    offer_id, target_device_id, transfer_id, kind, title, mime_type,
                    file_size, sha256, source_path, source_mtime_ns, source_size,
                    text_content, status, bytes_served, expires_at, created_at, updated_at, acknowledged_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    offer.offer_id,
                    offer.target_device_id,
                    offer.transfer_id,
                    offer.kind,
                    offer.title,
                    offer.mime_type,
                    offer.file_size,
                    offer.sha256,
                    offer.source_path,
                    offer.source_mtime_ns,
                    offer.source_size,
                    offer.text_content,
                    offer.status,
                    offer.bytes_served,
                    offer.expires_at,
                    offer.created_at,
                    offer.updated_at,
                    offer.acknowledged_at,
                ),
            )
        return self.get_outbound_offer(offer.offer_id)  # type: ignore[return-value]

    def get_outbound_offer(self, offer_id: str) -> PersistedOutboundOffer | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM outbound_offers WHERE offer_id = ?",
                (offer_id,),
            ).fetchone()
        return _row_to_outbound_offer(row) if row is not None else None

    def list_outbound_offers_for_device(
        self,
        device_id: str,
        *,
        include_terminal: bool = False,
        limit: int = 100,
    ) -> list[PersistedOutboundOffer]:
        clamped_limit = max(1, min(300, int(limit)))
        with self._lock:
            if include_terminal:
                rows = self._conn.execute(
                    """
                    SELECT * FROM outbound_offers
                    WHERE target_device_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (device_id, clamped_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM outbound_offers
                    WHERE target_device_id = ?
                      AND status IN ('pending', 'downloading', 'downloaded')
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (device_id, clamped_limit),
                ).fetchall()
        return [_row_to_outbound_offer(r) for r in rows]

    def list_recent_outbound_offers(self, limit: int = 60) -> list[PersistedOutboundOffer]:
        clamped_limit = max(1, min(300, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM outbound_offers ORDER BY created_at DESC LIMIT ?",
                (clamped_limit,),
            ).fetchall()
        return [_row_to_outbound_offer(r) for r in rows]

    def update_outbound_offer_status(
        self,
        offer_id: str,
        status: str,
        *,
        bytes_served: int | None = None,
        acknowledged_at: str | None = None,
    ) -> PersistedOutboundOffer | None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE outbound_offers
                SET status = ?,
                    bytes_served = COALESCE(?, bytes_served),
                    acknowledged_at = COALESCE(?, acknowledged_at),
                    updated_at = ?
                WHERE offer_id = ?
                """,
                (status, bytes_served, acknowledged_at, now_iso, offer_id),
            )
        return self.get_outbound_offer(offer_id)

    def mark_expired_outbound_offers(self, now_iso: str) -> list[PersistedOutboundOffer]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM outbound_offers
                WHERE status IN ('pending', 'downloading', 'downloaded') AND expires_at <= ?
                """,
                (now_iso,),
            ).fetchall()
        expired = [_row_to_outbound_offer(r) for r in rows]
        if expired:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    UPDATE outbound_offers
                    SET status = 'expired', updated_at = ?
                    WHERE status IN ('pending', 'downloading', 'downloaded') AND expires_at <= ?
                    """,
                    (now_iso, now_iso),
                )
        return expired

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _row_to_record(row: sqlite3.Row) -> PersistedTransferRecord:
    keys = set(row.keys())
    return PersistedTransferRecord(
        device_id=row["device_id"],
        transfer_id=row["transfer_id"],
        direction=row["direction"],
        kind=row["kind"],
        batch_id=row["batch_id"],
        status=row["status"],
        image_validation_status=row["image_validation_status"],
        file_save_status=row["file_save_status"],
        clipboard_status=row["clipboard_status"],
        saved_filename=row["saved_filename"],
        storage_relpath=row["storage_relpath"],
        saved_path=row["saved_path"],
        file_size=row["file_size"],
        mime_type=row["mime_type"],
        image_width=row["image_width"],
        image_height=row["image_height"],
        sha256=row["sha256"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        validate_ms=float(row["validate_ms"]),
        save_ms=float(row["save_ms"]),
        clipboard_ms=float(row["clipboard_ms"]),
        total_ms=float(row["total_ms"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        original_filename=row["original_filename"] if "original_filename" in keys else None,
        text_preview_optin=bool(row["text_preview_optin"]) if "text_preview_optin" in keys else False,
        text_content=row["text_content"] if "text_content" in keys else None,
        warning_code=row["warning_code"] if "warning_code" in keys else None,
    )


def _row_to_batch(row: sqlite3.Row) -> PersistedBatchRecord:
    return PersistedBatchRecord(
        batch_id=row["batch_id"],
        device_id=row["device_id"],
        direction=row["direction"],
        mode=row["mode"],
        total_items=int(row["total_items"]),
        completed_items=int(row["completed_items"]),
        failed_items=int(row["failed_items"]),
        status=row["status"],
        clipboard_policy=row["clipboard_policy"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_outbound_offer(row: sqlite3.Row) -> PersistedOutboundOffer:
    return PersistedOutboundOffer(
        offer_id=row["offer_id"],
        target_device_id=row["target_device_id"],
        transfer_id=row["transfer_id"],
        kind=row["kind"],
        title=row["title"],
        mime_type=row["mime_type"],
        file_size=int(row["file_size"]),
        sha256=row["sha256"],
        source_path=row["source_path"],
        source_mtime_ns=row["source_mtime_ns"],
        source_size=row["source_size"],
        text_content=row["text_content"],
        status=row["status"],
        bytes_served=int(row["bytes_served"]),
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        acknowledged_at=row["acknowledged_at"],
    )


def _row_to_upload_session(row: sqlite3.Row) -> PersistedUploadSession:
    return PersistedUploadSession(
        session_id=row["session_id"],
        device_id=row["device_id"],
        transfer_id=row["transfer_id"],
        kind=row["kind"],
        filename=row["filename"],
        mime_type=row["mime_type"],
        total_size=int(row["total_size"]),
        expected_sha256=row["expected_sha256"],
        acknowledged_offset=int(row["acknowledged_offset"]),
        chunk_size=int(row["chunk_size"]),
        staging_path=row["staging_path"],
        status=row["status"],
        batch_id=row["batch_id"],
        warning_code=row["warning_code"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_outbound_offer(row: sqlite3.Row) -> PersistedOutboundOffer:
    return PersistedOutboundOffer(
        offer_id=row["offer_id"],
        target_device_id=row["target_device_id"],
        transfer_id=row["transfer_id"],
        kind=row["kind"],
        title=row["title"],
        mime_type=row["mime_type"],
        file_size=int(row["file_size"]),
        sha256=row["sha256"],
        source_path=row["source_path"],
        source_mtime_ns=row["source_mtime_ns"],
        source_size=row["source_size"],
        text_content=row["text_content"],
        status=row["status"],
        bytes_served=int(row["bytes_served"]),
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        acknowledged_at=row["acknowledged_at"],
    )
