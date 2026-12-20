"""Reliability, multi-device concurrency, server recovery, and UI responsiveness tests."""

from __future__ import annotations

import concurrent.futures
import io
import os
import socket
import ssl
import threading
import time
from pathlib import Path

import httpx
import pytest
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
from windows.app.services.transfer_coordinator import TransferCoordinator, TransferMetadata
from windows.app.storage.files import StorageService
from windows.app.ui.bridge import DesktopBridge
from windows.app.ui.main_window import MainWindow


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_jpeg(size: tuple[int, int] = (120, 90), color: tuple[int, int, int] = (99, 102, 241)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def test_concurrent_https_phones_serialize_clipboard_and_recover_from_restart(tmp_path: Path) -> None:
    cert_manager = CertManager(tmp_path / "certs")
    bundle = cert_manager.ensure_server_cert(ip_addresses=["127.0.0.1"])
    ssl_ctx = ssl.create_default_context(cafile=str(bundle.ca_cert_path))

    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"z" * 32)
    pairing_coord = PairingCoordinator(store, approval_handler=lambda _n, _i: True)

    concurrency_probe_lock = threading.Lock()
    probe = {"active": 0, "max_active": 0, "commits": 0}

    def serialized_probe_writer(_dib: bytes) -> None:
        with concurrency_probe_lock:
            probe["active"] += 1
            probe["max_active"] = max(probe["max_active"], probe["active"])
        time.sleep(0.02)
        with concurrency_probe_lock:
            probe["active"] -= 1
            probe["commits"] += 1

    storage = StorageService(tmp_path / "received")
    transfer_coord = TransferCoordinator(
        storage_service=storage,
        clipboard_service=ClipboardService(writer=serialized_probe_writer),
        max_upload_bytes=512 * 1024,
        max_dimension=2000,
    )

    port = _find_free_port()
    manager = ReceiverServerManager(
        app_factory=lambda: create_app(
            coordinator=transfer_coord,
            pairing_coordinator=pairing_coord,
            cert_manager=cert_manager,
            require_auth=True,
            is_https=True,
        )
    )
    ok, msg = manager.start(
        "127.0.0.1",
        port,
        ssl_certfile=str(bundle.server_cert_path),
        ssl_keyfile=str(bundle.server_key_path),
    )
    assert ok is True, msg
    base_url = f"https://127.0.0.1:{port}"

    try:
        # Pair 4 distinct phones
        creds: list[str] = []
        with httpx.Client(base_url=base_url, verify=ssl_ctx, timeout=5.0) as setup_client:
            for idx in range(4):
                info, _u, _qr = pairing_coord.issue_pairing_session(base_url)
                resp = setup_client.post(
                    "/api/v1/pair/complete",
                    headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                    json={"token": info.token, "device_name": f"Phone-{idx}"},
                )
                assert resp.status_code == 200
                creds.append(resp.cookies["snaplink_device"])

        # Concurrent uploads from all 4 paired phones
        def upload_from_phone(idx: int) -> tuple[int, dict]:
            img = _make_jpeg(color=((idx * 50) % 255, 120, 200))
            with httpx.Client(
                base_url=base_url,
                verify=ssl_ctx,
                cookies={"snaplink_device": creds[idx]},
                timeout=5.0,
            ) as client:
                r = client.post(
                    "/api/v1/transfers",
                    headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                    data={"protocol_version": PROTOCOL_VERSION, "transfer_id": f"conc-{idx}"},
                    files={"file": (f"p{idx}.jpg", img, "image/jpeg")},
                )
                return r.status_code, r.json()

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(upload_from_phone, range(4)))

        assert all(code == 200 for code, _ in outcomes)
        assert probe["max_active"] == 1
        assert probe["commits"] == 4
        assert len({body["saved_filename"] for _, body in outcomes}) == 4

        # Duplicate retry returns deduplicated=True without adding files or extra clipboard commit
        with httpx.Client(
            base_url=base_url,
            verify=ssl_ctx,
            cookies={"snaplink_device": creds[0]},
            timeout=5.0,
        ) as c0:
            dup = c0.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "conc-0"},
                files={"file": ("p0.jpg", _make_jpeg(color=(0, 120, 200)), "image/jpeg")},
            )
            assert dup.status_code == 200
            assert dup.json()["deduplicated"] is True
            assert probe["commits"] == 4

        # Simulated interruption (server stops) followed by clean restart recovery
        manager.stop()
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"{base_url}/api/v1/health", verify=ssl_ctx, timeout=1.0)

        ok_restart, restart_msg = manager.start(
            "127.0.0.1",
            port,
            ssl_certfile=str(bundle.server_cert_path),
            ssl_keyfile=str(bundle.server_key_path),
        )
        assert ok_restart is True, restart_msg

        with httpx.Client(
            base_url=base_url,
            verify=ssl_ctx,
            cookies={"snaplink_device": creds[1]},
            timeout=5.0,
        ) as c1:
            after_recovery = c1.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "after-recovery-1"},
                files={"file": ("rec.jpg", _make_jpeg(), "image/jpeg")},
            )
            assert after_recovery.status_code == 200
            assert len(list((tmp_path / "received").iterdir())) == 5
    finally:
        manager.stop()
        store.close()


def test_desktop_ui_stays_responsive_under_rapid_transfer_burst(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    dest_dir = tmp_path / "Received"
    bridge = DesktopBridge()
    storage = StorageService(dest_dir)
    coordinator = TransferCoordinator(
        storage_service=storage,
        clipboard_service=ClipboardService(writer=lambda _dib: None),
        on_transfer_completed=bridge.emit_transfer_completed,
    )
    server_manager = ReceiverServerManager(app_factory=lambda: create_app(coordinator=coordinator))
    window = MainWindow(
        settings=AppSettings(destination_folder=str(dest_dir), notifications_enabled=False),
        config_store=ConfigStore(tmp_path / "config.json"),
        storage_service=storage,
        coordinator=coordinator,
        server_manager=server_manager,
        bridge=bridge,
    )
    try:
        large_img = _make_jpeg(size=(1600, 1200))
        for i in range(5):
            coordinator.process_transfer(
                large_img,
                TransferMetadata(
                    protocol_version=PROTOCOL_VERSION,
                    transfer_id=f"burst-{i}",
                    filename=f"burst_{i}.jpg",
                ),
            )
        t0 = time.perf_counter()
        QCoreApplication.processEvents()
        ui_flush_ms = (time.perf_counter() - t0) * 1000.0

        assert window._latest_photo_path is not None
        assert window._latest_photo_path.name.endswith("burst_4.jpg")
        assert ui_flush_ms < 2000.0
    finally:
        window._tray_icon.hide()
        window.close()
        app.processEvents()
