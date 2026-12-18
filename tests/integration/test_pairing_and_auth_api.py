"""Integration tests for trusted local HTTPS, QR pairing, multi-device auth, and revocation."""

from __future__ import annotations

import io
import socket
from pathlib import Path

import httpx
from PIL import Image

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _jpeg_bytes(color: tuple[int, int, int] = (99, 102, 241)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def test_trusted_https_pairing_multi_device_and_revocation(tmp_path: Path) -> None:
    cert_manager = CertManager(tmp_path / "certs")
    bundle = cert_manager.ensure_server_cert(ip_addresses=["127.0.0.1"])

    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"k" * 32)
    pairing_coord = PairingCoordinator(
        store,
        approval_handler=lambda _name, _ip: True,
    )
    transfer_coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(writer=lambda _dib: None),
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
        # Verify real TLS handshake against generated SnapLink Local CA
        with (
            httpx.Client(base_url=base_url, verify=str(bundle.ca_cert_path), timeout=3.0) as phone_a,
            httpx.Client(base_url=base_url, verify=str(bundle.ca_cert_path), timeout=3.0) as phone_b,
        ):
            ca_resp = phone_a.get("/ca.crt")
            assert ca_resp.status_code == 200
            assert b"BEGIN CERTIFICATE" in ca_resp.content

            # Unauthenticated upload must fail 401
            unauth = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "unauth-1"},
                files={"file": ("x.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert unauth.status_code == 401

            # Pair Phone A
            info_a, _url_a, _qr_a = pairing_coord.issue_pairing_session(base_url)
            assert phone_a.get(f"/api/v1/pair/info?token={info_a.token}").status_code == 200
            pair_a = phone_a.post(
                "/api/v1/pair/complete",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                json={"token": info_a.token, "device_name": "Phone A"},
            )
            assert pair_a.status_code == 200
            dev_a_id = pair_a.json()["device_id"]

            # Reusing same pairing token must fail 401
            reuse = phone_a.post(
                "/api/v1/pair/complete",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                json={"token": info_a.token, "device_name": "Replay"},
            )
            assert reuse.status_code == 401

            # Pair Phone B
            info_b, _url_b, _qr_b = pairing_coord.issue_pairing_session(base_url)
            pair_b = phone_b.post(
                "/api/v1/pair/complete",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                json={"token": info_b.token, "device_name": "Phone B"},
            )
            assert pair_b.status_code == 200

            assert phone_a.get("/api/v1/auth/status").json()["authenticated"] is True
            assert phone_b.get("/api/v1/auth/status").json()["authenticated"] is True

            # CSRF defense: cross-site upload rejected even with valid cookie
            csrf = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION, "Sec-Fetch-Site": "cross-site"},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "csrf-1"},
                files={"file": ("x.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert csrf.status_code == 403

            # Missing custom protocol header rejected 403
            no_hdr = phone_a.post(
                "/api/v1/transfers",
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "no-hdr-1"},
                files={"file": ("x.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert no_hdr.status_code == 403

            # Valid authenticated uploads from both phones succeed
            up_a = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "tx-a-1"},
                files={"file": ("a.jpg", _jpeg_bytes((200, 50, 50)), "image/jpeg")},
            )
            up_b = phone_b.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "tx-b-1"},
                files={"file": ("b.jpg", _jpeg_bytes((50, 200, 50)), "image/jpeg")},
            )
            assert up_a.status_code == 200
            assert up_b.status_code == 200

            # Revoke Phone A: Phone A immediately blocked, Phone B continues working
            assert store.revoke_device(dev_a_id) is True
            assert phone_a.get("/api/v1/auth/status").json()["authenticated"] is False
            blocked_a = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "tx-a-2"},
                files={"file": ("a2.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert blocked_a.status_code == 401

            ok_b2 = phone_b.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "tx-b-2"},
                files={"file": ("b2.jpg", _jpeg_bytes(), "image/jpeg")},
            )
            assert ok_b2.status_code == 200
    finally:
        manager.stop()
        store.close()
