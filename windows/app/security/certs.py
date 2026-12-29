"""Pure-Python Local Root CA and dynamic SAN leaf certificate manager for trusted local HTTPS."""

from __future__ import annotations

import ipaddress
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from windows.app.config import get_app_data_dir
from windows.app.security.dpapi import read_protected_file, write_protected_file


@dataclass(frozen=True, slots=True)
class CertBundle:
    """Paths to the active TLS server certificate, private key, and Root CA certificate."""

    ca_cert_path: Path
    server_cert_path: Path
    server_key_path: Path
    covered_ips: tuple[str, ...]
    ca_fingerprint_sha256: str


class CertManager:
    """Generates a DPAPI-protected local Root CA and dynamically re-issues SAN leaf certs."""

    def __init__(self, certs_dir: Path | None = None) -> None:
        self.certs_dir = (certs_dir or (get_app_data_dir() / "certs")).expanduser().resolve()
        self.ca_cert_path = self.certs_dir / "SnapLink-CA.crt"
        self.ca_key_path = self.certs_dir / "ca_key.dpapi"
        self.server_cert_path = self.certs_dir / "server_cert.pem"
        self.server_key_path = self.certs_dir / "server_key.pem"

    def ensure_ca(self) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
        """Load the existing local Root CA or create a new ECDSA P-256 Root CA."""
        if self.ca_cert_path.is_file() and self.ca_key_path.is_file():
            try:
                ca_cert = x509.load_pem_x509_certificate(self.ca_cert_path.read_bytes())
                ca_key_pem = read_protected_file(self.ca_key_path)
                ca_key = serialization.load_pem_private_key(ca_key_pem, password=None)
                if isinstance(ca_key, ec.EllipticCurvePrivateKey):
                    return ca_cert, ca_key
            except Exception:
                pass

        self.certs_dir.mkdir(parents=True, exist_ok=True)
        ca_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        hostname = socket.gethostname()
        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SnapLink Local"),
                x509.NameAttribute(NameOID.COMMON_NAME, f"SnapLink Local CA ({hostname})"),
            ]
        )

        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=1825))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(private_key=ca_key, algorithm=hashes.SHA256())
        )

        ca_cert_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
        ca_key_pem = ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        _atomic_write_bytes(self.ca_cert_path, ca_cert_pem)
        write_protected_file(self.ca_key_path, ca_key_pem, description="SnapLink Local CA Key")
        return ca_cert, ca_key

    def ensure_server_cert(
        self,
        ip_addresses: Iterable[str] = (),
        hostname: str | None = None,
    ) -> CertBundle:
        """Ensure the leaf TLS cert covers localhost, <host>.local, 127.0.0.1, and active IPv4s."""
        ca_cert, ca_key = self.ensure_ca()
        host = (hostname or socket.gethostname()).strip()

        normalized_ips = sorted({"127.0.0.1", *{ip.strip() for ip in ip_addresses if _is_ipv4(ip)}})
        dns_names = sorted({"localhost", f"{host}.local"} if host else {"localhost"})

        if self._existing_leaf_matches(ca_cert, dns_names, normalized_ips):
            return CertBundle(
                ca_cert_path=self.ca_cert_path,
                server_cert_path=self.server_cert_path,
                server_key_path=self.server_key_path,
                covered_ips=tuple(normalized_ips),
                ca_fingerprint_sha256=_cert_fingerprint(ca_cert),
            )

        leaf_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)

        san_entries: list[x509.GeneralName] = [x509.DNSName(name) for name in dns_names]
        san_entries.extend(x509.IPAddress(ipaddress.IPv4Address(ip)) for ip in normalized_ips)

        subject = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SnapLink Local"),
                x509.NameAttribute(NameOID.COMMON_NAME, f"{host}.local" if host else "localhost"),
            ]
        )

        leaf_cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(ca_cert.subject)
            .public_key(leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=True,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                critical=False,
            )
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()),
                critical=False,
            )
            .sign(private_key=ca_key, algorithm=hashes.SHA256())
        )

        leaf_cert_pem = leaf_cert.public_bytes(serialization.Encoding.PEM)
        leaf_key_pem = leaf_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        _atomic_write_bytes(self.server_cert_path, leaf_cert_pem)
        _atomic_write_bytes(self.server_key_path, leaf_key_pem)

        return CertBundle(
            ca_cert_path=self.ca_cert_path,
            server_cert_path=self.server_cert_path,
            server_key_path=self.server_key_path,
            covered_ips=tuple(normalized_ips),
            ca_fingerprint_sha256=_cert_fingerprint(ca_cert),
        )

    def ca_cert_bytes(self) -> bytes:
        """Return public Root CA PEM/CRT bytes (safe to export to Android)."""
        self.ensure_ca()
        return self.ca_cert_path.read_bytes()

    def ca_fingerprint_hex(self) -> str:
        """Return lowercase 64-hex SHA-256 fingerprint of the DER-encoded Root CA certificate."""
        ca_cert, _ = self.ensure_ca()
        return ca_cert.fingerprint(hashes.SHA256()).hex()

    def leaf_fingerprint_hex(self) -> str | None:
        """Return lowercase 64-hex SHA-256 fingerprint of the active TLS leaf cert, if present."""
        if not self.server_cert_path.is_file():
            return None
        try:
            leaf = x509.load_pem_x509_certificate(self.server_cert_path.read_bytes())
            return leaf.fingerprint(hashes.SHA256()).hex()
        except Exception:
            return None

    def export_ca_cert(self, destination: Path) -> Path:
        """Write the public Root CA certificate to a user-chosen path."""
        data = self.ca_cert_bytes()
        _atomic_write_bytes(destination, data)
        return destination

    def _existing_leaf_matches(
        self,
        ca_cert: x509.Certificate,
        expected_dns: list[str],
        expected_ips: list[str],
    ) -> bool:
        if not (self.server_cert_path.is_file() and self.server_key_path.is_file()):
            return False
        try:
            leaf = x509.load_pem_x509_certificate(self.server_cert_path.read_bytes())
            if leaf.issuer != ca_cert.subject:
                return False
            if leaf.not_valid_after_utc <= datetime.now(timezone.utc) + timedelta(days=30):
                return False
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            actual_dns = sorted(san.get_values_for_type(x509.DNSName))
            actual_ips = sorted(str(ip) for ip in san.get_values_for_type(x509.IPAddress))
            return actual_dns == expected_dns and actual_ips == expected_ips
        except Exception:
            return False


def _is_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value.strip())
        return True
    except ipaddress.AddressValueError:
        return False


def _cert_fingerprint(cert: x509.Certificate) -> str:
    digest = cert.fingerprint(hashes.SHA256())
    return ":".join(f"{b:02X}" for b in digest)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
