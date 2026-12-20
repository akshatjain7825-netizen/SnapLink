"""Integration & unit tests for Milestone 6: PWA assets, SW privacy policy, Discovery, and mDNS."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.mdns_advertiser import (
    SERVICE_TYPE,
    MdnsServiceInfo,
    build_dns_sd_response_packet,
    encode_dns_name,
    extract_dns_questions,
)
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService


def test_pwa_manifest_service_worker_and_discovery_auth(tmp_path: Path) -> None:
    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"m6" * 16)
    pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
    certs = CertManager(tmp_path / "certs")
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(writer=lambda _b: None),
    )
    app = create_app(
        coordinator=coord,
        pairing_coordinator=pairing,
        cert_manager=certs,
        require_auth=True,
        is_https=True,
    )
    client = TestClient(app, base_url="https://testserver")
    try:
        manifest_r = client.get("/manifest.webmanifest")
        assert manifest_r.status_code == 200
        manifest = manifest_r.json()
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "/"
        assert len(manifest["icons"]) >= 2

        sw_r = client.get("/sw.js")
        assert sw_r.status_code == 200
        assert sw_r.headers.get("service-worker-allowed") == "/"

        # Discovery requires authenticated paired device when require_auth=True
        assert client.get("/api/v2/discovery").status_code == 401

        info, _, _ = pairing.issue_pairing_session("https://testserver")
        pair_r = client.post(
            "/api/v1/pair/complete",
            headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
            json={"token": info.token, "device_name": "PWA Phone"},
        )
        assert pair_r.status_code == 200
        dev_id = pair_r.json()["device_id"]

        cap = client.get("/api/v2/capabilities").json()
        assert cap["features"]["pwa_install"] is True
        assert cap["features"]["mdns_advertisement"] is True

        disc_r = client.get("/api/v2/discovery")
        assert disc_r.status_code == 200
        disc = disc_r.json()
        assert disc["mdns_service"] == SERVICE_TYPE
        assert disc["https"] is True
        assert disc["ca_fingerprint_sha256"]
        assert "token" not in json.dumps(disc)

        # Revocation denies subsequent discovery checks
        assert store.revoke_device(dev_id) is True
        assert client.get("/api/v2/discovery").status_code == 401
    finally:
        client.close()
        store.close()


def test_service_worker_never_caches_private_or_api_requests() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        return

    sw_path = Path(__file__).resolve().parents[2] / "mobile" / "sw.js"
    sw_src = sw_path.read_text(encoding="utf-8")
    script = f"""
    const self = {{
      location: {{ origin: "https://10.0.0.5:5050" }},
      addEventListener: () => {{}},
    }};
    {sw_src}
    const checks = {{
      shellRoot: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/"), "GET"),
      shellJs: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/js/app.js"), "GET"),
      apiTransfers: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/api/v1/transfers"), "POST"),
      apiInbox: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/api/v2/inbox/offers"), "GET"),
      apiHistory: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/api/v2/history"), "GET"),
      pairToken: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/pair?token=secret"), "GET"),
      tokenQueryRoot: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/?token=secret"), "GET"),
      caCert: isPublicStaticShellRequest(new URL("https://10.0.0.5:5050/ca.crt"), "GET"),
      crossOrigin: isPublicStaticShellRequest(new URL("https://evil.example/js/app.js"), "GET"),
    }};
    console.log(JSON.stringify(checks));
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout.strip())
    assert res["shellRoot"] is True
    assert res["shellJs"] is True
    assert res["apiTransfers"] is False
    assert res["apiInbox"] is False
    assert res["apiHistory"] is False
    assert res["pairToken"] is False
    assert res["tokenQueryRoot"] is False
    assert res["caCert"] is False
    assert res["crossOrigin"] is False


def test_mdns_dns_sd_query_parse_and_response_packet() -> None:
    query = struct.pack("!HHHHHH", 0, 0x0000, 1, 0, 0, 0) + encode_dns_name(SERVICE_TYPE) + struct.pack("!HH", 12, 1)
    questions = extract_dns_questions(query)
    assert questions == [(SERVICE_TYPE.lower(), 12)]

    info = MdnsServiceInfo(
        instance_id="abc123456789",
        service_name="SnapLink-LAPTOP",
        hostname="LAPTOP",
        port=5050,
        ipv4_address="192.168.1.42",
        is_https=True,
    )
    pkt = build_dns_sd_response_packet(info, ttl=120)
    assert b"_snaplink" in pkt
    assert b"id=abc123456789" in pkt
    assert b"https=1" in pkt
    assert b"api=2.0" in pkt
    assert b"token" not in pkt
