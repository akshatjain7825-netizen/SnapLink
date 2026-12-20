"""Integration tests for coexisting v1/v2 APIs, device-scoped lookups, and mobile fail-closed auth."""

from __future__ import annotations

import io
import json
import shutil
import socket
import ssl
import subprocess
from pathlib import Path

import httpx
import pytest
from PIL import Image

from shared.protocol.constants import PROTOCOL_V2_VERSION, PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def test_v1_and_v2_apis_coexist_with_device_scoped_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    cert_mgr = CertManager(tmp_path / "certs")
    bundle = cert_mgr.ensure_server_cert(ip_addresses=["127.0.0.1"])
    ssl_ctx = ssl.create_default_context(cafile=str(bundle.ca_cert_path))

    store = DeviceStore(db_path=db_path, hmac_key=b"s" * 32)
    registry = TransferRegistry(db_path=db_path)
    pairing_coord = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
    transfer_coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(writer=lambda _b: None),
        transfer_registry=registry,
    )

    port = _find_free_port()
    manager = ReceiverServerManager(
        app_factory=lambda: create_app(
            coordinator=transfer_coord,
            pairing_coordinator=pairing_coord,
            cert_manager=cert_mgr,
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
        with (
            httpx.Client(base_url=base_url, verify=ssl_ctx, timeout=5.0) as phone_a,
            httpx.Client(base_url=base_url, verify=ssl_ctx, timeout=5.0) as phone_b,
        ):
            # Unauthenticated capabilities probe works and honestly reports authenticated=False
            cap_unauth = phone_a.get("/api/v2/capabilities").json()
            assert cap_unauth["api_version"] == PROTOCOL_V2_VERSION
            assert cap_unauth["supported_protocol_versions"] == [PROTOCOL_VERSION, PROTOCOL_V2_VERSION]
            assert cap_unauth["authenticated"] is False
            assert cap_unauth["features"]["persistent_idempotency"] is True
            assert cap_unauth["future_extensions"]["live_media"]["supported"] is False

            # Pair both phones
            info_a, _, _ = pairing_coord.issue_pairing_session(base_url)
            assert phone_a.post(
                "/api/v1/pair/complete",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                json={"token": info_a.token, "device_name": "Phone A"},
            ).status_code == 200

            info_b, _, _ = pairing_coord.issue_pairing_session(base_url)
            assert phone_b.post(
                "/api/v1/pair/complete",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                json={"token": info_b.token, "device_name": "Phone B"},
            ).status_code == 200

            cap_a = phone_a.get("/api/v2/capabilities").json()
            assert cap_a["authenticated"] is True
            assert cap_a["device_name"] == "Phone A"

            # Phone A uploads via v1 endpoint
            img_a = _jpeg_bytes((180, 40, 40))
            up_a = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "v2-check-1"},
                files={"file": ("a.jpg", img_a, "image/jpeg")},
            )
            assert up_a.status_code == 200

            # Phone A can inspect its own transfer via v2 lookup; Phone B gets 404 (isolated)
            assert phone_a.get("/api/v2/transfers/v2-check-1").status_code == 200
            assert phone_b.get("/api/v2/transfers/v2-check-1").status_code == 404

            # Phone A retrying same transfer_id with different bytes is rejected 409
            conflict = phone_a.post(
                "/api/v1/transfers",
                headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                data={"protocol_version": PROTOCOL_VERSION, "transfer_id": "v2-check-1"},
                files={"file": ("a.jpg", _jpeg_bytes((40, 180, 40)), "image/jpeg")},
            )
            assert conflict.status_code == 409
            assert conflict.json()["error_code"] == "transfer_id_conflict"
    finally:
        manager.stop()
        registry.close()
        store.close()


def test_mobile_uploader_fails_closed_when_auth_status_returns_non_ok() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available")

    uploader_uri = (Path(__file__).resolve().parents[2] / "mobile" / "js" / "uploader.js").as_uri()
    script = f"""
    globalThis.window = {{ crypto: {{ randomUUID: () => "uuid-1" }} }};
    globalThis.performance = {{ now: () => 10 }};
    globalThis.fetch = async (url) => {{
      if (url.includes("/health")) {{
        return {{ ok: true, status: 200, json: async () => ({{ status: "ok", protocol_version: "1.0" }}) }};
      }}
      return {{ ok: false, status: 500, json: async () => ({{}}) }};
    }};
    import {{ TransferClient }} from {json.dumps(uploader_uri)};
    const client = new TransferClient("1.0");
    try {{
      await client.checkStatus();
      console.log(JSON.stringify({{ failedClosed: false }}));
    }} catch (err) {{
      console.log(JSON.stringify({{ failedClosed: true, code: err.code }}));
    }}
    """
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout.strip())
    assert result["failedClosed"] is True
    assert result["code"] == "auth_check_failed"
