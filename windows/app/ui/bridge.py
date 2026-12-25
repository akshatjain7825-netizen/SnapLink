"""Thread-safe Qt signal bridge between background server threads and the Qt GUI thread."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal


class PendingPairingApproval:
    """Thread-safe synchronization primitive for Windows user pairing confirmation."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.approved: bool = False

    def resolve(self, approved: bool) -> None:
        self.approved = approved
        self._event.set()

    def wait(self, timeout_seconds: float = 60.0) -> bool:
        completed = self._event.wait(timeout=timeout_seconds)
        return completed and self.approved


class DesktopBridge(QObject):
    """Forwards server lifecycle, transfer, and pairing events onto the Qt main loop."""

    server_state_changed = Signal(str, str)
    transfer_completed = Signal(object)
    pairing_requested = Signal(str, str, object)
    devices_changed = Signal()
    outbound_changed = Signal()
    usb_state_changed = Signal(object)

    def emit_server_state(self, state: str, message: str) -> None:
        self.server_state_changed.emit(state, message)

    def emit_transfer_completed(self, result: object) -> None:
        self.transfer_completed.emit(result)

    def emit_devices_changed(self) -> None:
        self.devices_changed.emit()

    def emit_outbound_changed(self) -> None:
        self.outbound_changed.emit()

    def emit_usb_state(self, state: object) -> None:
        self.usb_state_changed.emit(state)

    def request_pairing_approval(
        self,
        device_name: str,
        client_ip: str | None,
        timeout_seconds: float = 60.0,
    ) -> bool:
        """Prompt the Windows user on the Qt main thread and block caller until resolved or timed out."""
        pending = PendingPairingApproval()
        self.pairing_requested.emit(device_name, client_ip or "unknown", pending)
        return pending.wait(timeout_seconds=timeout_seconds)
