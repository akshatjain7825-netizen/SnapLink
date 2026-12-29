"""Unit tests for pairing tokens, SQLite device store, QR generation, and Local PKI certs."""

from __future__ import annotations

import ipaddress
import sqlite3
import time
from pathlib import Path

from cryptography import x509

from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore, PairingTokenManager
from windows.app.security.pairing import PairingCoordinator, PairingError


def test_pairing_token_single_use_and_expiration() -> None:
    mgr = PairingTokenManager(default_ttl_seconds=10)
    info = mgr.issue_token()
    assert mgr.is_valid(info.token) is True
    assert mgr.consume(info.token) is True
    # Single-use: second consume must fail
    assert mgr.is_valid(info.token) is False
    assert mgr.consume(info.token) is False

    short_lived = mgr.issue_token(ttl_seconds=0)
    time.sleep(0.02)
    assert mgr.is_valid(short_lived.token) is False
    assert mgr.consume(short_lived.token) is False


def test_device_store_persists_across_restarts_and_enforces_revocation(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    hmac_key = b"0123456789abcdef0123456789abcdef"

    store1 = DeviceStore(db_path=db_path, hmac_key=hmac_key)
    rec_a, cred_a = store1.create_device("Pixel 8", client_ip="10.0.0.5")
    rec_b, cred_b = store1.create_device("Galaxy S24", client_ip="10.0.0.6")
    assert store1.active_device_count() == 2

    # Raw secret must never be stored in SQLite
    raw_secret_a = cred_a.split(".", 1)[1]
    conn = sqlite3.connect(str(db_path))
    stored_hashes = [r[0] for r in conn.execute("SELECT token_hash FROM devices").fetchall()]
    conn.close()
    assert all(raw_secret_a not in h for h in stored_hashes)
    store1.close()

    # Re-open SQLite store to simulate receiver restart
    store2 = DeviceStore(db_path=db_path, hmac_key=hmac_key)
    assert store2.active_device_count() == 2
    verified_a = store2.verify_credential(cred_a, client_ip="10.0.0.5")
    assert verified_a is not None and verified_a.device_id == rec_a.device_id
    assert verified_a.activity_label() == "Recently active"

    assert store2.rename_device(rec_a.device_id, "My Work Pixel") is True
    assert store2.revoke_device(rec_a.device_id) is True
    assert store2.active_device_count() == 1
    assert store2.verify_credential(cred_a) is None
    assert store2.verify_credential(cred_b) is not None
    store2.close()


def test_pairing_coordinator_qr_and_approval_gate(tmp_path: Path) -> None:
    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"a" * 32)
    try:
        approved_flag = {"allow": False}
        coord = PairingCoordinator(
            store,
            approval_handler=lambda _name, _ip: approved_flag["allow"],
        )
        info, url, qr_png = coord.issue_pairing_session("https://10.35.183.35:5050")
        assert url == f"https://10.35.183.35:5050/pair?token={info.token}"
        assert qr_png.startswith(b"\x89PNG\r\n\x1a\n")

        # Denied on Windows
        try:
            coord.complete_pairing(token=info.token, device_name="Phone", client_ip="10.0.0.2")
            raise AssertionError("Expected PairingError when denied")
        except PairingError as exc:
            assert exc.status_code == 403

        # Issue a fresh token and approve
        info2, _url2, _png2 = coord.issue_pairing_session("https://10.35.183.35:5050")
        approved_flag["allow"] = True
        rec, cred = coord.complete_pairing(token=info2.token, device_name="Pixel 9", client_ip="10.0.0.3")
        assert rec.name == "Pixel 9"
        assert store.verify_credential(cred) is not None

        # QR trust-bootstrap payload includes v=2, name, CA fingerprint, and leaf fingerprint
        info3, url3, qr3 = coord.issue_pairing_session(
            "https://10.35.183.35:5050",
            server_name="DEV-LAPTOP",
            server_id="inst-123",
            ca_fingerprint_hex="AA:BB:" * 16,
            leaf_fingerprint_hex="11" * 32,
        )
        assert qr3.startswith(b"\x89PNG\r\n\x1a\n")
        assert f"token={info3.token}" in url3
        assert "v=2" in url3
        assert "name=DEV-LAPTOP" in url3
        assert "id=inst-123" in url3
        assert f"fp={'aabb' * 16}" in url3
        assert f"lfp={'11' * 32}" in url3
    finally:
        store.close()


def test_cert_manager_generates_ca_and_updates_leaf_sans(tmp_path: Path) -> None:
    certs_dir = tmp_path / "certs"
    mgr = CertManager(certs_dir=certs_dir)

    b1 = mgr.ensure_server_cert(ip_addresses=["192.168.1.20"])
    assert b1.ca_cert_path.is_file()
    assert b1.server_cert_path.is_file()
    assert b1.server_key_path.is_file()
    assert mgr.ca_key_path.is_file()
    assert b1.covered_ips == ("127.0.0.1", "192.168.1.20")

    leaf1_bytes = b1.server_cert_path.read_bytes()
    # Re-calling with same IPs reuses existing leaf cert
    b2 = mgr.ensure_server_cert(ip_addresses=["192.168.1.20"])
    assert b2.server_cert_path.read_bytes() == leaf1_bytes

    # New network IP triggers automatic leaf re-issue under same CA
    b3 = mgr.ensure_server_cert(ip_addresses=["192.168.42.129", "192.168.1.20"])
    assert b3.covered_ips == ("127.0.0.1", "192.168.1.20", "192.168.42.129")
    leaf3 = x509.load_pem_x509_certificate(b3.server_cert_path.read_bytes())
    san = leaf3.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    san_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    assert str(ipaddress.IPv4Address("192.168.42.129")) in san_ips
