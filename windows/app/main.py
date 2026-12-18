"""Desktop application entry point for SnapLink (Windows 11 PySide6 GUI + background receiver)."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication

from shared.protocol.constants import APP_NAME
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.config import ConfigStore, get_app_data_dir, setup_logging
from windows.app.network.discovery import discover_local_endpoints
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.ui.bridge import DesktopBridge
from windows.app.ui.main_window import MainWindow


def main() -> int:
    setup_logging()
    logger = logging.getLogger("snaplink.main")
    logger.info("Starting %s desktop application", APP_NAME)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    app_data_dir = get_app_data_dir()
    config_store = ConfigStore(app_data_dir / "config.json")
    settings = config_store.load()
    bridge = DesktopBridge()

    cert_manager = CertManager(app_data_dir / "certs")
    device_store = DeviceStore(app_data_dir / "snaplink.db")
    pairing_coordinator = PairingCoordinator(
        device_store=device_store,
        approval_handler=bridge.request_pairing_approval,
        on_device_paired=lambda _rec: bridge.emit_devices_changed(),
    )

    storage = StorageService(destination_dir=settings.destination_path)
    clipboard = ClipboardService()
    coordinator = TransferCoordinator(
        storage_service=storage,
        clipboard_service=clipboard,
        max_upload_bytes=settings.max_upload_bytes,
        on_transfer_completed=bridge.emit_transfer_completed,
    )

    window_ref: list[MainWindow] = []

    def build_app():
        current_https = window_ref[0].settings.use_https if window_ref else settings.use_https
        return create_app(
            coordinator=coordinator,
            pairing_coordinator=pairing_coordinator,
            cert_manager=cert_manager,
            require_auth=True,
            is_https=current_https,
        )

    server_manager = ReceiverServerManager(
        app_factory=build_app,
        on_state_changed=bridge.emit_server_state,
    )

    window = MainWindow(
        settings=settings,
        config_store=config_store,
        storage_service=storage,
        coordinator=coordinator,
        server_manager=server_manager,
        bridge=bridge,
        pairing_coordinator=pairing_coordinator,
        cert_manager=cert_manager,
    )
    window_ref.append(window)
    app.aboutToQuit.connect(server_manager.stop)
    app.aboutToQuit.connect(device_store.close)
    window.show()

    if settings.receiver_enabled:
        ssl_kwargs: dict[str, str | None] = {"ssl_certfile": None, "ssl_keyfile": None}
        if settings.use_https:
            ips = [ep.ip_address for ep in discover_local_endpoints()]
            bundle = cert_manager.ensure_server_cert(ip_addresses=ips)
            ssl_kwargs = {
                "ssl_certfile": str(bundle.server_cert_path),
                "ssl_keyfile": str(bundle.server_key_path),
            }
        ok, msg = server_manager.start(settings.bind_interface, settings.port, **ssl_kwargs)
        if not ok:
            logger.warning("Auto-start failed: %s", msg)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
