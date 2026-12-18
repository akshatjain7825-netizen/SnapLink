"""Non-intrusive Windows system tray notifications."""

from __future__ import annotations

import logging

from PySide6.QtWidgets import QSystemTrayIcon

from shared.protocol.constants import APP_NAME
from windows.app.services.transfer_coordinator import TransferResult

logger = logging.getLogger("snaplink.notifications")


class TrayNotifier:
    """Displays brief non-intrusive notifications via QSystemTrayIcon."""

    def __init__(self, tray_icon: QSystemTrayIcon, enabled: bool = True) -> None:
        self._tray_icon = tray_icon
        self.enabled = enabled

    def notify_transfer(self, result: TransferResult) -> bool:
        """Show a non-intrusive tray notification for a completed transfer."""
        if not self.enabled or result.deduplicated:
            return False

        try:
            if not self._tray_icon.isVisible() or not QSystemTrayIcon.supportsMessages():
                return False

            duration_ms = result.server_timing_ms.total_ms
            if result.status == "success":
                body = (
                    f"Photo saved ({result.saved_filename}) and copied to clipboard "
                    f"({duration_ms:.1f} ms server)."
                )
                self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Information, 3000)
                return True

            if result.status == "partial_success":
                body = (
                    f"Photo saved ({result.saved_filename}), but clipboard copy failed. "
                    "Retry from phone."
                )
                self._tray_icon.showMessage(APP_NAME, body, QSystemTrayIcon.Warning, 4000)
                return True
        except Exception as exc:
            # Notification errors must remain isolated from transfer success.
            logger.warning("Failed to display tray notification: %s", exc)
        return False
