"""Non-intrusive Windows system tray notifications."""

from __future__ import annotations

import logging

from PySide6.QtWidgets import QSystemTrayIcon

from shared.protocol.constants import (
    APP_NAME,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_PDF,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.services.transfer_coordinator import TransferResult

logger = logging.getLogger("snaplink.notifications")


class TrayNotifier:
    """Displays brief non-intrusive notifications via QSystemTrayIcon."""

    def __init__(self, tray_icon: QSystemTrayIcon, enabled: bool = True) -> None:
        self._tray_icon = tray_icon
        self.enabled = enabled

    def notify_text(self, title: str, body: str) -> bool:
        """Display a brief non-intrusive status message via tray notification."""
        if not self.enabled:
            return False
        try:
            if not self._tray_icon.isVisible() or not QSystemTrayIcon.supportsMessages():
                return False
            self._tray_icon.showMessage(title, body, QSystemTrayIcon.Information, 2500)
            return True
        except Exception as exc:
            logger.warning("Failed to display tray message: %s", exc)
            return False

    def notify_transfer(self, result: TransferResult) -> bool:
        """Show a non-intrusive tray notification for a completed transfer."""
        if not self.enabled or result.deduplicated:
            return False

        try:
            if not self._tray_icon.isVisible() or not QSystemTrayIcon.supportsMessages():
                return False

            duration_ms = result.server_timing_ms.total_ms
            if result.status == "success":
                if result.kind in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
                    label = "Link" if result.kind == TRANSFER_KIND_URL else "Text"
                    body = f"{label} ({result.file_size or 0} B) copied to clipboard ({duration_ms:.1f} ms)."
                    self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Information, 3000)
                    return True

                if result.kind == TRANSFER_KIND_PDF:
                    clip_note = " & copied to clipboard" if result.clipboard_status == "ok" else ""
                    body = f"PDF saved ({result.saved_filename}){clip_note} ({duration_ms:.1f} ms)."
                    self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Information, 3500)
                    return True

                if result.kind == TRANSFER_KIND_FILE:
                    warn = " [Warning: executable/script]" if result.warning_code else ""
                    body = f"File saved ({result.saved_filename}){warn} ({duration_ms:.1f} ms)."
                    icon = QSystemTrayIcon.Warning if result.warning_code else QSystemTrayIcon.Information
                    self._tray_icon.showMessage(APP_NAME, body, icon, 3500)
                    return True

                body = (
                    f"Photo saved ({result.saved_filename}) and copied to clipboard "
                    f"({duration_ms:.1f} ms server)."
                )
                self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Information, 3000)
                return True

            if result.status == "partial_success":
                body = (
                    f"Saved ({result.saved_filename}), but clipboard copy failed. "
                    "Retry from phone."
                )
                self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Warning, 4000)
                return True
        except Exception as exc:
            logger.warning("Failed to display tray notification: %s", exc)
        return False
