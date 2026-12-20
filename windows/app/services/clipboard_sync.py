"""Opt-in, device-scoped clipboard synchronization service with echo/loop suppression."""

from __future__ import annotations

import hashlib
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from shared.protocol.constants import DEFAULT_MAX_TEXT_BYTES
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.security.device_store import DeviceStore


class ClipboardSyncError(RuntimeError):
    """Structured error raised by ClipboardSyncService."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class SyncedClipboardItem:
    """Device-scoped clipboard sync snapshot (kept in memory only, never logged)."""

    event_id: str
    device_id: str
    source: str  # "pc" | "phone"
    kind: str    # "text"
    text_content: str
    sha256: str
    created_at: str


class ClipboardSyncService:
    """Coordinates opt-in selected-peer clipboard sync and prevents echo loops."""

    def __init__(
        self,
        clipboard_service: ClipboardService,
        device_store: DeviceStore | None = None,
        *,
        enabled: bool = False,
        direction: str = "both",
        selected_device_id: str = "",
    ) -> None:
        self.clipboard_service = clipboard_service
        self.device_store = device_store
        self._lock = threading.Lock()
        self._enabled = bool(enabled)
        self._direction = direction if direction in {"phone_to_pc", "pc_to_phone", "both"} else "both"
        self._selected_device_id = selected_device_id.strip()
        self._paused = False
        self._latest_pc_to_phone: SyncedClipboardItem | None = None
        self._last_pc_sha: str | None = None
        self._last_phone_sha: str | None = None
        self._last_seen_event_id: str | None = None

    def configure(
        self,
        *,
        enabled: bool,
        direction: str,
        selected_device_id: str,
    ) -> None:
        with self._lock:
            self._enabled = bool(enabled)
            self._direction = direction if direction in {"phone_to_pc", "pc_to_phone", "both"} else "both"
            new_dev = selected_device_id.strip()
            if new_dev != self._selected_device_id or not self._enabled:
                self._latest_pc_to_phone = None
            self._selected_device_id = new_dev

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def set_paused(self, paused: bool) -> bool:
        with self._lock:
            self._paused = bool(paused)
            if self._paused:
                self._latest_pc_to_phone = None
            return self._paused

    def revoke_device(self, device_id: str) -> None:
        with self._lock:
            if self._selected_device_id == device_id:
                self._enabled = False
                self._selected_device_id = ""
                self._latest_pc_to_phone = None

    def _is_selected_active_device(self, device_id: str) -> tuple[bool, str | None]:
        if not self._enabled:
            return False, "Clipboard sync is disabled on Windows."
        if self._paused:
            return False, "Clipboard sync is paused on Windows."
        if not self._selected_device_id or self._selected_device_id != device_id:
            return False, "This device is not selected for Windows clipboard sync."
        if self.device_store is not None:
            dev = self.device_store.get_device(device_id)
            if dev is None or dev.is_revoked:
                return False, "Device is revoked or not paired."
        return True, None

    def status_for_device(self, device_id: str) -> dict[str, object]:
        with self._lock:
            eligible, reason = self._is_selected_active_device(device_id)
            latest = self._latest_pc_to_phone if (eligible and self._direction in {"pc_to_phone", "both"}) else None
            return {
                "enabled": self._enabled,
                "paused": self._paused,
                "eligible": eligible,
                "direction": self._direction if eligible else "none",
                "reason": reason,
                "latest": (
                    {
                        "event_id": latest.event_id,
                        "kind": latest.kind,
                        "text": latest.text_content,
                        "sha256": latest.sha256,
                        "created_at": latest.created_at,
                    }
                    if latest is not None
                    else None
                ),
            }

    def publish_pc_text(self, text: str) -> SyncedClipboardItem | None:
        """Record a local Windows clipboard change for the selected phone unless suppressed."""
        if not text:
            return None
        raw = text.encode("utf-8")
        if len(raw) > DEFAULT_MAX_TEXT_BYTES:
            return None
        sha = hashlib.sha256(raw).hexdigest()

        # Echo / loop suppression if SnapLink itself just wrote this text
        if self.clipboard_service.is_recent_local_write(sha):
            return None

        with self._lock:
            if not self._enabled or self._paused or not self._selected_device_id:
                return None
            if self._direction not in {"pc_to_phone", "both"}:
                return None
            if self.device_store is not None:
                dev = self.device_store.get_device(self._selected_device_id)
                if dev is None or dev.is_revoked:
                    self._enabled = False
                    self._selected_device_id = ""
                    self._latest_pc_to_phone = None
                    return None
            if sha == self._last_pc_sha:
                return None
            self._last_pc_sha = sha
            item = SyncedClipboardItem(
                event_id=uuid.uuid4().hex,
                device_id=self._selected_device_id,
                source="pc",
                kind="text",
                text_content=text,
                sha256=sha,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            self._latest_pc_to_phone = item
            return item

    def apply_phone_text(
        self,
        device_id: str,
        text: str,
        *,
        event_id: str | None = None,
    ) -> tuple[bool, str]:
        """Apply incoming synced phone clipboard text to Windows clipboard with loop prevention."""
        if not text:
            raise ClipboardSyncError("empty_text", "Clipboard text cannot be empty.", 400)
        raw = text.encode("utf-8")
        if len(raw) > DEFAULT_MAX_TEXT_BYTES:
            raise ClipboardSyncError("payload_too_large", "Clipboard text exceeds 256 KiB limit.", 413)
        sha = hashlib.sha256(raw).hexdigest()

        with self._lock:
            eligible, reason = self._is_selected_active_device(device_id)
            if not eligible:
                raise ClipboardSyncError("sync_not_allowed", reason or "Clipboard sync unavailable.", 403)
            if self._direction not in {"phone_to_pc", "both"}:
                raise ClipboardSyncError("sync_direction_blocked", "Phone-to-PC clipboard sync is disabled.", 403)

            # Deduplicate identical consecutive pushes or replayed event_id
            if (event_id and event_id == self._last_seen_event_id) or sha == self._last_phone_sha:
                return True, sha

            try:
                self.clipboard_service.copy_unicode_text(text)
            except ClipboardError as exc:
                raise ClipboardSyncError(exc.code, exc.message, 500) from exc

            self._last_phone_sha = sha
            self._last_pc_sha = sha
            if event_id:
                self._last_seen_event_id = event_id
            return False, sha
