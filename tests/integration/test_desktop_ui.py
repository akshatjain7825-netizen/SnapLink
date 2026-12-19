"""Integration tests for the PySide6 MainWindow, background receiver, and UI signal updates."""

from __future__ import annotations

import io
import os
import socket
from pathlib import Path

import httpx
from PIL import Image
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.config import AppSettings, ConfigStore
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.ui.bridge import DesktopBridge
from windows.app.ui.main_window import MainWindow


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (96, 64), (99, 102, 241)).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def test_desktop_window_receives_transfer_and_persists_settings(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    dest_dir = tmp_path / "Received"
    cfg_store = ConfigStore(tmp_path / "config.json")
    port = _find_free_port()
    settings = AppSettings(
        destination_folder=str(dest_dir),
        port=port,
        bind_interface="127.0.0.1",
        receiver_enabled=True,
        notifications_enabled=False,
        minimize_to_tray=True,
    )

    bridge = DesktopBridge()
    storage = StorageService(dest_dir)
    coordinator = TransferCoordinator(
        storage_service=storage,
        clipboard_service=ClipboardService(writer=lambda _dib: None),
        max_upload_bytes=settings.max_upload_bytes,
        on_transfer_completed=bridge.emit_transfer_completed,
    )
    server_manager = ReceiverServerManager(
        app_factory=lambda: create_app(coordinator=coordinator),
        on_state_changed=bridge.emit_server_state,
    )
    window = MainWindow(
        settings=settings,
        config_store=cfg_store,
        storage_service=storage,
        coordinator=coordinator,
        server_manager=server_manager,
        bridge=bridge,
    )

    try:
        ok, msg = server_manager.start("127.0.0.1", port)
        assert ok is True, msg
        QCoreApplication.processEvents()
        assert window._overview_status_pill.text() == "Running"

        raw = _jpeg_bytes()
        resp = httpx.post(
            f"http://127.0.0.1:{port}/api/v1/transfers",
            data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "ui-tx-1"},
            files={"file": ("desktop_test.jpg", raw, "image/jpeg")},
            timeout=3.0,
        )
        assert resp.status_code == 200
        QCoreApplication.processEvents()

        assert window._latest_photo_path is not None
        assert window._latest_photo_path.is_file()
        assert window._open_latest_btn.isEnabled() is True
        assert window._overview_thumb.pixmap() is not None
        assert not window._overview_thumb.pixmap().isNull()

        # Verify settings save & persistence through UI controls
        new_dest = tmp_path / "UpdatedDest"
        window._dest_input.setText(str(new_dest))
        window._max_size_spin.setValue(40)
        window._save_and_apply_settings()

        saved_cfg = cfg_store.load()
        assert saved_cfg.destination_folder == str(new_dest)
        assert saved_cfg.max_upload_mb == 40
        assert coordinator.max_upload_bytes == 40 * 1024 * 1024
    finally:
        server_manager.stop()
        window._tray_icon.hide()
        window.close()
        app.processEvents()


def test_desktop_window_renders_paired_and_revoked_device_cards(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"x" * 32)
    rec_active, _ = store.create_device("Pixel 8", client_ip="10.0.0.10")
    rec_revoked, _ = store.create_device("Old Phone", client_ip="10.0.0.11")
    store.revoke_device(rec_revoked.device_id)

    cert_manager = CertManager(tmp_path / "certs")
    pairing_coord = PairingCoordinator(store)
    bridge = DesktopBridge()
    storage = StorageService(tmp_path / "Received")
    coordinator = TransferCoordinator(
        storage_service=storage,
        clipboard_service=ClipboardService(writer=lambda _dib: None),
    )
    server_manager = ReceiverServerManager(app_factory=lambda: create_app(coordinator=coordinator))
    window = MainWindow(
        settings=AppSettings(destination_folder=str(tmp_path / "Received"), use_https=True),
        config_store=ConfigStore(tmp_path / "config.json"),
        storage_service=storage,
        coordinator=coordinator,
        server_manager=server_manager,
        bridge=bridge,
        pairing_coordinator=pairing_coord,
        cert_manager=cert_manager,
    )
    try:
        assert window._overview_paired_label.text() == "Paired Devices: 1"
        assert window._qr_image_label.pixmap() is not None
        assert not window._qr_image_label.pixmap().isNull()
        assert rec_active.name == "Pixel 8"
    finally:
        window._tray_icon.hide()
        window.close()
        store.close()
        app.processEvents()
