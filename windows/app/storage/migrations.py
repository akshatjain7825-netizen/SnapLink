"""Versioned, transactional SQLite schema migrations for SnapLink."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

LATEST_SCHEMA_VERSION = 5


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _apply_v1_baseline(conn: sqlite3.Connection) -> None:
    """Ensure the v1.0 devices table exists without altering existing paired rows."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS devices (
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


def _apply_v2_transfer_registry(conn: sqlite3.Connection) -> None:
    """Add persistent transfer registry with device-scoped idempotency keys."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            transfer_id TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'inbound',
            kind TEXT NOT NULL DEFAULT 'image',
            batch_id TEXT,
            status TEXT NOT NULL,
            image_validation_status TEXT,
            file_save_status TEXT,
            clipboard_status TEXT,
            saved_filename TEXT,
            storage_relpath TEXT,
            saved_path TEXT,
            file_size INTEGER,
            mime_type TEXT,
            image_width INTEGER,
            image_height INTEGER,
            sha256 TEXT,
            error_code TEXT,
            error_message TEXT,
            validate_ms REAL NOT NULL DEFAULT 0.0,
            save_ms REAL NOT NULL DEFAULT 0.0,
            clipboard_ms REAL NOT NULL DEFAULT 0.0,
            total_ms REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(device_id, transfer_id, direction)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_transfers_created_at ON transfers(created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_transfers_device_created ON transfers(device_id, created_at DESC)"
    )


def _apply_v3_batches_and_typed_shares(conn: sqlite3.Connection) -> None:
    """Add batches table and typed sharing metadata columns to transfers."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS batches (
            batch_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'inbound',
            mode TEXT NOT NULL DEFAULT 'files',
            total_items INTEGER NOT NULL,
            completed_items INTEGER NOT NULL DEFAULT 0,
            failed_items INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'transferring',
            clipboard_policy TEXT NOT NULL DEFAULT 'none',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_batches_device_created ON batches(device_id, created_at DESC)"
    )

    existing_cols = {
        row["name"] if isinstance(row, sqlite3.Row) else row[1]
        for row in conn.execute("PRAGMA table_info(transfers)").fetchall()
    }
    additive_columns = (
        ("original_filename", "TEXT"),
        ("text_preview_optin", "INTEGER NOT NULL DEFAULT 0"),
        ("text_content", "TEXT"),
        ("warning_code", "TEXT"),
    )
    for col_name, col_def in additive_columns:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE transfers ADD COLUMN {col_name} {col_def}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_transfers_batch ON transfers(batch_id)"
    )


def _apply_v4_upload_sessions(conn: sqlite3.Connection) -> None:
    """Add durable resumable upload sessions table."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS upload_sessions (
            session_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            transfer_id TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'file',
            filename TEXT NOT NULL,
            mime_type TEXT,
            total_size INTEGER NOT NULL,
            expected_sha256 TEXT,
            acknowledged_offset INTEGER NOT NULL DEFAULT 0,
            chunk_size INTEGER NOT NULL,
            staging_path TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            batch_id TEXT,
            warning_code TEXT,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(device_id, transfer_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_upload_sessions_status ON upload_sessions(status, expires_at)"
    )


def _apply_v5_outbound_offers(conn: sqlite3.Connection) -> None:
    """Add scoped laptop-to-phone outbound offers table."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS outbound_offers (
            offer_id TEXT PRIMARY KEY,
            target_device_id TEXT NOT NULL,
            transfer_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            mime_type TEXT,
            file_size INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT,
            source_path TEXT,
            source_mtime_ns INTEGER,
            source_size INTEGER,
            text_content TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            bytes_served INTEGER NOT NULL DEFAULT 0,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            acknowledged_at TEXT
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_outbound_target_status ON outbound_offers(target_device_id, status, created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_outbound_created ON outbound_offers(created_at DESC)"
    )


_MIGRATIONS: tuple[tuple[int, str, object], ...] = (
    (1, "Baseline v1.0 paired devices table", _apply_v1_baseline),
    (2, "Add v2.0 persistent transfer registry and device-scoped idempotency", _apply_v2_transfer_registry),
    (3, "Add v2.0 batches table and typed share metadata columns", _apply_v3_batches_and_typed_shares),
    (4, "Add v2.0 durable resumable upload_sessions table", _apply_v4_upload_sessions),
    (5, "Add v2.0 scoped outbound_offers table", _apply_v5_outbound_offers),
)


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied schema version (0 if unversioned)."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if row is None:
        return 0
    ver_row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(ver_row[0]) if ver_row else 0


def ensure_schema(conn: sqlite3.Connection) -> int:
    """Run pending SQLite migrations transactionally while preserving existing v1 data."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    conn.commit()

    current = get_schema_version(conn)
    for version, description, fn in _MIGRATIONS:
        if version <= current:
            continue
        with conn:
            fn(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                (version, description, _utc_now_iso()),
            )
        current = version
    return current


def open_snaplink_db(db_path: Path) -> sqlite3.Connection:
    """Open SnapLink's SQLite database with safe concurrency pragmas and run migrations."""
    resolved = db_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass
    ensure_schema(conn)
    return conn
