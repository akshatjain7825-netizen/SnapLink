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
from windows.app.network.usb_adapter import UsbSessionAdapter
from windows.app.network.usb_aoa_host import UsbAoaHost
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.clipboard_sync import ClipboardSyncService
from windows.app.services.history_service import HistoryService
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry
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
    db_path = app_data_dir / "snaplink.db"
    device_store = DeviceStore(db_path)
    transfer_registry = TransferRegistry(db_path)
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
        transfer_registry=transfer_registry,
        max_upload_bytes=settings.max_upload_bytes,
        max_file_bytes=settings.max_file_bytes,
        max_batch_items=settings.max_batch_items,
        max_batch_bytes=settings.max_batch_bytes,
        smart_folder_mode=settings.smart_folder_mode,
        smart_folder_date_format=settings.smart_folder_date_format,
        suspicious_file_policy=settings.suspicious_file_policy,
        save_text_history_content=settings.save_text_history_content,
        auto_copy_received_text=settings.auto_copy_received_text,
        on_transfer_completed=bridge.emit_transfer_completed,
    )
    HistoryService(coordinator).apply_retention(settings.history_retention_days)
    clipboard_sync = ClipboardSyncService(
        clipboard_service=clipboard,
        device_store=device_store,
        enabled=settings.clipboard_sync_enabled,
        direction=settings.clipboard_sync_direction,
        selected_device_id=settings.clipboard_sync_device_id,
    )

    window_ref: list[MainWindow] = []

    def build_app():
        current_https = window_ref[0].settings.use_https if window_ref else settings.use_https
        return create_app(
            coordinator=coordinator,
            pairing_coordinator=pairing_coordinator,
            cert_manager=cert_manager,
            clipboard_sync_service=clipboard_sync,
            require_auth=True,
            is_https=current_https,
            on_offer_changed=bridge.emit_outbound_changed,
        )

    server_manager = ReceiverServerManager(
        app_factory=build_app,
        on_state_changed=bridge.emit_server_state,
    )

    usb_host_ref: list[UsbAoaHost] = []

    def _on_usb_auth_changed(device) -> None:
        if usb_host_ref:
            label = f"{device.name} ({device.device_id})" if device is not None else None
            usb_host_ref[0].set_authenticated_device(label)

    usb_adapter = UsbSessionAdapter(
        coordinator=coordinator,
        device_store=device_store,
        on_auth_changed=_on_usb_auth_changed,
    )
    usb_aoa_host = UsbAoaHost(
        adapter=usb_adapter,
        backend_mode=settings.direct_usb_backend,
        on_state_changed=bridge.emit_usb_state,
    )
    usb_host_ref.append(usb_aoa_host)

    window = MainWindow(
        settings=settings,
        config_store=config_store,
        storage_service=storage,
        coordinator=coordinator,
        server_manager=server_manager,
        bridge=bridge,
        pairing_coordinator=pairing_coordinator,
        cert_manager=cert_manager,
        clipboard_service=clipboard,
        clipboard_sync_service=clipboard_sync,
        usb_aoa_host=usb_aoa_host,
    )
    window_ref.append(window)
    app.aboutToQuit.connect(usb_aoa_host.stop)
    app.aboutToQuit.connect(server_manager.stop)
    app.aboutToQuit.connect(device_store.close)
    app.aboutToQuit.connect(transfer_registry.close)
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

    if settings.direct_usb_enabled:
        try:
            usb_aoa_host.start_background(attempt_switch=True)
        except Exception as exc:
            logger.warning("Direct USB host failed to start (LAN/HTTPS unaffected): %s", exc)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
