"""SQLite paired-device store, expiring single-use pairing tokens, and credential verification."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from windows.app.config import get_app_data_dir
from windows.app.security.dpapi import read_protected_file, write_protected_file

DEVICE_COOKIE_NAME = "snaplink_device"


@dataclass(frozen=True, slots=True)
class PairingTokenInfo:
    """Represents an issued, expiring, single-use QR pairing token."""

    token: str
    expires_at_monotonic: float
    expires_at_utc: datetime


@dataclass(frozen=True, slots=True)
class DeviceRecord:
    """Persisted record for a paired mobile device."""

    device_id: str
    name: str
    paired_at: str
    last_seen_at: str | None
    last_seen_ip: str | None
    revoked_at: str | None

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    def activity_label(self, now_utc: datetime | None = None) -> str:
        """Return an honest activity status without conflating pairing with active connection."""
        if self.is_revoked:
            return "Revoked"
        if not self.last_seen_at:
            return "Paired (no transfers yet)"
        try:
            seen_dt = datetime.fromisoformat(self.last_seen_at)
            ref = now_utc or datetime.now(timezone.utc)
            delta = (ref - seen_dt).total_seconds()
            if delta <= 120:
                return "Recently active"
            return "Paired (idle)"
        except ValueError:
            return "Paired"


class PairingTokenManager:
    """Manages cryptographically random, expiring, single-use pairing tokens."""

    def __init__(self, default_ttl_seconds: int = 180) -> None:
        self.default_ttl_seconds = default_ttl_seconds
        self._lock = threading.Lock()
        self._tokens: dict[str, PairingTokenInfo] = {}

    def issue_token(self, ttl_seconds: int | None = None) -> PairingTokenInfo:
        """Generate a fresh single-use pairing token."""
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
        token = secrets.token_urlsafe(32)
        now_mono = time.monotonic()
        info = PairingTokenInfo(
            token=token,
            expires_at_monotonic=now_mono + ttl,
            expires_at_utc=datetime.now(timezone.utc) + timedelta(seconds=ttl),
        )
        with self._lock:
            self._prune_expired_locked(now_mono)
            self._tokens[token] = info
        return info

    def is_valid(self, token: str) -> bool:
        """Check whether a pairing token exists and has not expired (without consuming it)."""
        cleaned = token.strip()
        if not cleaned:
            return False
        now_mono = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now_mono)
            return any(hmac.compare_digest(k, cleaned) for k in self._tokens)

    def consume(self, token: str) -> bool:
        """Atomically consume a single-use pairing token. Returns False if missing or expired."""
        cleaned = token.strip()
        if not cleaned:
            return False
        now_mono = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now_mono)
            matched_key = next(
                (k for k in self._tokens if hmac.compare_digest(k, cleaned)),
                None,
            )
            if matched_key is None:
                return False
            self._tokens.pop(matched_key, None)
            return True

    def _prune_expired_locked(self, now_mono: float) -> None:
        expired = [k for k, info in self._tokens.items() if info.expires_at_monotonic <= now_mono]
        for key in expired:
            self._tokens.pop(key, None)


def load_or_create_hmac_key(key_path: Path | None = None) -> bytes:
    """Load or generate a DPAPI-protected 256-bit HMAC key for device credential verification."""
    resolved = (key_path or (get_app_data_dir() / "certs" / "device_hmac.dpapi")).expanduser().resolve()
    if resolved.is_file():
        try:
            key = read_protected_file(resolved)
            if len(key) >= 32:
                return key
        except Exception:
            pass
    key = secrets.token_bytes(32)
    write_protected_file(resolved, key, description="SnapLink Device Verifier Key")
    return key


class DeviceStore:
    """SQLite persistence and HMAC credential verifier for paired devices."""

    def __init__(
        self,
        db_path: Path | None = None,
        hmac_key: bytes | None = None,
    ) -> None:
        self.db_path = (db_path or (get_app_data_dir() / "snaplink.db")).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._hmac_key = hmac_key or load_or_create_hmac_key(self.db_path.parent / "certs" / "device_hmac.dpapi")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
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

    def _hash_secret(self, raw_secret: str) -> str:
        return hmac.new(self._hmac_key, raw_secret.encode("utf-8"), hashlib.sha256).hexdigest()

    def create_device(self, name: str, client_ip: str | None = None) -> tuple[DeviceRecord, str]:
        """Create a new paired device and return (record, raw_cookie_credential)."""
        cleaned_name = sanitize_device_name(name)
        device_id = uuid.uuid4().hex
        raw_secret = secrets.token_urlsafe(32)
        token_hash = self._hash_secret(raw_secret)
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO devices (device_id, name, token_hash, paired_at, last_seen_at, last_seen_ip, revoked_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (device_id, cleaned_name, token_hash, now_iso, now_iso, client_ip),
            )

        record = DeviceRecord(
            device_id=device_id,
            name=cleaned_name,
            paired_at=now_iso,
            last_seen_at=now_iso,
            last_seen_ip=client_ip,
            revoked_at=None,
        )
        return record, f"{device_id}.{raw_secret}"

    def verify_credential(
        self,
        raw_credential: str | None,
        client_ip: str | None = None,
        touch_last_seen: bool = True,
    ) -> DeviceRecord | None:
        """Verify a presented credential string; return DeviceRecord if active and valid."""
        if not raw_credential or "." not in raw_credential:
            return None
        device_id, raw_secret = raw_credential.split(".", 1)
        if not device_id or not raw_secret:
            return None

        expected_hash = self._hash_secret(raw_secret)
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None:
                return None
            if not hmac.compare_digest(row["token_hash"], expected_hash):
                return None

            last_seen_at = row["last_seen_at"]
            last_seen_ip = row["last_seen_ip"]
            if touch_last_seen:
                last_seen_at = now_iso
                last_seen_ip = client_ip or row["last_seen_ip"]
                with self._conn:
                    self._conn.execute(
                        "UPDATE devices SET last_seen_at = ?, last_seen_ip = ? WHERE device_id = ?",
                        (last_seen_at, last_seen_ip, device_id),
                    )

            return DeviceRecord(
                device_id=row["device_id"],
                name=row["name"],
                paired_at=row["paired_at"],
                last_seen_at=last_seen_at,
                last_seen_ip=last_seen_ip,
                revoked_at=row["revoked_at"],
            )

    def list_devices(self, include_revoked: bool = True) -> list[DeviceRecord]:
        query = "SELECT * FROM devices"
        if not include_revoked:
            query += " WHERE revoked_at IS NULL"
        query += " ORDER BY paired_at DESC"

        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return [
            DeviceRecord(
                device_id=r["device_id"],
                name=r["name"],
                paired_at=r["paired_at"],
                last_seen_at=r["last_seen_at"],
                last_seen_ip=r["last_seen_ip"],
                revoked_at=r["revoked_at"],
            )
            for r in rows
        ]

    def active_device_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM devices WHERE revoked_at IS NULL"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def rename_device(self, device_id: str, new_name: str) -> bool:
        cleaned = sanitize_device_name(new_name)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE devices SET name = ? WHERE device_id = ?",
                (cleaned, device_id),
            )
            return cur.rowcount > 0

    def revoke_device(self, device_id: str) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE devices SET revoked_at = COALESCE(revoked_at, ?) WHERE device_id = ?",
                (now_iso, device_id),
            )
            return cur.rowcount > 0

    def remove_device(self, device_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
            return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def sanitize_device_name(raw_name: str | None) -> str:
    """Normalize a user-provided mobile device name."""
    cleaned = " ".join((raw_name or "").strip().split())
    if not cleaned:
        return "Android Phone"
    return cleaned[:48]
