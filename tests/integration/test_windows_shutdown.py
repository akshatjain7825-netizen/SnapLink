"""Regression test verifying clicking X (closeEvent) cleanly stops server, releases port, and shuts down."""

from __future__ import annotations

import os
import socket
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.config import AppSettings, ConfigStore
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry
from windows.app.ui.bridge import DesktopBridge
from windows.app.ui.main_window import MainWindow


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_close_event_completely_stops_receiver_and_releases_port(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    port = _free_port()
    db_path = tmp_path / "shutdown.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"z" * 32)
    reg = TransferRegistry(db_path=db_path)
    storage = StorageService(tmp_path / "rx")
    coord = TransferCoordinator(
        storage_service=storage,
        clipboard_service=ClipboardService(writer=lambda _b: None),
        transfer_registry=reg,
    )
    pairing = PairingCoordinator(store, approval_handler=lambda *_: True)
    bridge = DesktopBridge()
    mgr = ReceiverServerManager(
        app_factory=lambda: create_app(coordinator=coord, pairing_coordinator=pairing),
        on_state_changed=bridge.emit_server_state,
        enable_mdns=False,
    )
    # Even if user previously had minimize_to_tray=True in config.json, X must terminate!
    settings = AppSettings(
        destination_folder=str(tmp_path / "rx"),
        port=port,
        bind_interface="127.0.0.1",
        minimize_to_tray=True,
        notifications_enabled=False,
    )
    window = MainWindow(
        settings=settings,
        config_store=ConfigStore(tmp_path / "config.json"),
        storage_service=storage,
        coordinator=coord,
        server_manager=mgr,
        bridge=bridge,
        pairing_coordinator=pairing,
    )

    ok, msg = mgr.start("127.0.0.1", port)
    assert ok, msg
    assert mgr.is_running is True

    # Simulate clicking X
    window.close()
    QCoreApplication.processEvents()

    assert mgr.is_running is False
    assert window._shutdown_done is True

    # Port must be immediately re-bindable with no conflict
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
