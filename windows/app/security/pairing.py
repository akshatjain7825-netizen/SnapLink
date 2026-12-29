"""QR generation, rate limiting, and Windows-approved device pairing coordination."""

from __future__ import annotations

import io
import socket
import threading
import time
from collections import defaultdict, deque
from typing import Callable
from urllib.parse import urlencode

import qrcode

from windows.app.security.device_store import (
    DeviceRecord,
    DeviceStore,
    PairingTokenInfo,
    PairingTokenManager,
    sanitize_device_name,
)


class PairingError(RuntimeError):
    """Raised when a pairing request is invalid, expired, denied, or rate-limited."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class SlidingWindowRateLimiter:
    """Thread-safe per-IP rate limiter protecting pairing and authentication endpoints."""

    def __init__(self, max_requests: int = 20, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[client_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


def generate_qr_png_bytes(payload: str, box_size: int = 8, border: int = 2) -> bytes:
    """Generate a local QR code PNG image without any external APIs."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#101114", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class PairingCoordinator:
    """Orchestrates QR token issuance, Windows user approval, and SQLite device creation."""

    def __init__(
        self,
        device_store: DeviceStore,
        *,
        token_ttl_seconds: int = 180,
        approval_handler: Callable[[str, str | None], bool] | None = None,
        on_device_paired: Callable[[DeviceRecord], None] | None = None,
    ) -> None:
        self.device_store = device_store
        self.token_manager = PairingTokenManager(default_ttl_seconds=token_ttl_seconds)
        self.rate_limiter = SlidingWindowRateLimiter(max_requests=25, window_seconds=60.0)
        self.approval_handler = approval_handler
        self.on_device_paired = on_device_paired

    def issue_pairing_session(
        self,
        base_url: str,
        *,
        server_name: str | None = None,
        server_id: str | None = None,
        ca_fingerprint_hex: str | None = None,
        leaf_fingerprint_hex: str | None = None,
    ) -> tuple[PairingTokenInfo, str, bytes]:
        """Create a single-use pairing URL (with optional QR trust-bootstrap metadata) and PNG QR bytes."""
        info = self.token_manager.issue_token()
        params: dict[str, str] = {"token": info.token}
        if ca_fingerprint_hex or leaf_fingerprint_hex or server_name or server_id:
            params["v"] = "2"
            params["name"] = (server_name or socket.gethostname()).strip()[:48]
            if server_id:
                params["id"] = server_id.strip()[:64]
            if ca_fingerprint_hex:
                params["fp"] = ca_fingerprint_hex.strip().lower().replace(":", "")
            if leaf_fingerprint_hex:
                params["lfp"] = leaf_fingerprint_hex.strip().lower().replace(":", "")
        pairing_url = f"{base_url.rstrip('/')}/pair?{urlencode(params)}"
        qr_png = generate_qr_png_bytes(pairing_url)
        return info, pairing_url, qr_png

    def inspect_token(self, token: str) -> bool:
        """Check token validity without consuming it."""
        return self.token_manager.is_valid(token)

    def complete_pairing(
        self,
        *,
        token: str,
        device_name: str,
        client_ip: str | None,
    ) -> tuple[DeviceRecord, str]:
        """Consume pairing token, require Windows approval, and persist device credential."""
        if not self.token_manager.consume(token):
            raise PairingError(
                "invalid_or_expired_token",
                "Pairing token is invalid, expired, or has already been used.",
                status_code=401,
            )

        cleaned_name = sanitize_device_name(device_name)
        if self.approval_handler is not None:
            approved = bool(self.approval_handler(cleaned_name, client_ip))
            if not approved:
                raise PairingError(
                    "pairing_denied",
                    "Pairing request was declined or timed out on the Windows receiver.",
                    status_code=403,
                )

        record, raw_credential = self.device_store.create_device(cleaned_name, client_ip=client_ip)
        if self.on_device_paired is not None:
            try:
                self.on_device_paired(record)
            except Exception:
                pass
        return record, raw_credential
