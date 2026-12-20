"""Local FastAPI receiver for SnapLink pairing, auth, and binary image transfers."""

from __future__ import annotations

import asyncio
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from shared.protocol.constants import (
    APP_NAME,
    MAX_TEST_MESSAGE_LENGTH,
    PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
)
from windows.app.network.v2_router import create_v2_router
from windows.app.security.certs import CertManager
from windows.app.services.clipboard_sync import ClipboardSyncService
from windows.app.security.device_store import DEVICE_COOKIE_NAME, DeviceRecord
from windows.app.security.pairing import PairingCoordinator, PairingError
from windows.app.services.transfer_coordinator import (
    TransferCoordinator,
    TransferMetadata,
    TransferResult,
    TransferTimingMs,
)


def _default_mobile_dir() -> Path:
    """Resolve the mobile web client directory in source or PyInstaller frozen builds."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "mobile"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[3] / "mobile"


class TestMessageRequest(BaseModel):
    """Validated payload for the Milestone 1 echo/latency test endpoint."""

    message: str = Field(..., min_length=1, max_length=MAX_TEST_MESSAGE_LENGTH)
    client_id: str | None = Field(default=None, max_length=64)

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message must not be blank.")
        return value

    @field_validator("client_id")
    @classmethod
    def sanitize_client_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class PairCompleteRequest(BaseModel):
    """Validated payload for completing QR-based device pairing."""

    token: str = Field(..., min_length=8, max_length=256)
    device_name: str = Field(default="Android Phone", min_length=1, max_length=48)


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes | None:
    """Read an uploaded binary stream up to max_bytes; return None if limit exceeded."""
    chunks: list[bytes] = []
    total_read = 0
    chunk_size = 1024 * 1024  # 1 MiB
    try:
        while True:
            chunk = await upload.read(chunk_size)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                return None
            chunks.append(chunk)
    finally:
        await upload.close()
    return b"".join(chunks)


def _extract_credential(request: Request) -> tuple[str | None, str]:
    """Return (raw_credential, source) from Authorization Bearer header or HttpOnly cookie."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token, "bearer"
    cookie_val = request.cookies.get(DEVICE_COOKIE_NAME)
    if cookie_val:
        return cookie_val, "cookie"
    return None, "none"


def _is_cross_site_request(request: Request) -> bool:
    """Reject explicitly cross-site browser requests for CSRF defense in depth."""
    fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    return fetch_site == "cross-site"


def create_app(
    *,
    coordinator: TransferCoordinator | None = None,
    pairing_coordinator: PairingCoordinator | None = None,
    cert_manager: CertManager | None = None,
    clipboard_sync_service: ClipboardSyncService | None = None,
    require_auth: bool | None = None,
    is_https: bool = False,
    mobile_dir: Path | None = None,
    on_offer_changed: Callable[[], None] | None = None,
) -> FastAPI:
    """Create and configure the SnapLink FastAPI receiver application."""
    resolved_mobile_dir = (mobile_dir or _default_mobile_dir()).resolve()
    transfer_coordinator = coordinator or TransferCoordinator()
    auth_required = (pairing_coordinator is not None) if require_auth is None else require_auth
    started_monotonic_ns = time.perf_counter_ns()

    app = FastAPI(
        title=f"{APP_NAME} Local Receiver",
        version=PROTOCOL_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.transfer_coordinator = transfer_coordinator
    app.state.pairing_coordinator = pairing_coordinator

    app.include_router(
        create_v2_router(
            coordinator=transfer_coordinator,
            pairing_coordinator=pairing_coordinator,
            cert_manager=cert_manager,
            clipboard_sync_service=clipboard_sync_service,
            require_auth=auth_required,
            is_https=is_https,
            on_offer_changed=on_offer_changed,
        )
    )

    @app.middleware("http")
    async def attach_security_and_protocol_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-SnapLink-Protocol"] = PROTOCOL_VERSION
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path in ("/", "/pair") or request.url.path.startswith(("/css/", "/js/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/health")
    async def health() -> dict[str, object]:
        uptime_ms = round((time.perf_counter_ns() - started_monotonic_ns) / 1_000_000, 3)
        return {
            "status": "ok",
            "service": "snaplink-receiver",
            "protocol_version": PROTOCOL_VERSION,
            "https": is_https,
            "auth_required": auth_required,
            "uptime_ms": uptime_ms,
            "max_upload_bytes": transfer_coordinator.max_upload_bytes,
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/ca.crt", include_in_schema=False)
    @app.get("/api/v1/ca.crt")
    async def download_ca_certificate() -> Response:
        if cert_manager is None:
            return JSONResponse(status_code=404, content={"error": "Local CA certificate is unavailable."})
        cert_bytes = cert_manager.ca_cert_bytes()
        return Response(
            content=cert_bytes,
            media_type="application/x-x509-ca-cert",
            headers={"Content-Disposition": 'attachment; filename="SnapLink-CA.crt"'},
        )

    @app.get("/api/v1/pair/info")
    async def pair_info(token: str, request: Request) -> JSONResponse:
        if pairing_coordinator is None:
            return JSONResponse(status_code=503, content={"valid": False, "error": "Pairing not configured."})
        client_ip = request.client.host if request.client else "unknown"
        if not pairing_coordinator.rate_limiter.allow(f"pair-info:{client_ip}"):
            return JSONResponse(status_code=429, content={"valid": False, "error": "Too many requests."})

        valid = pairing_coordinator.inspect_token(token)
        return JSONResponse(
            status_code=200 if valid else 401,
            content={
                "valid": valid,
                "server_name": socket.gethostname(),
                "protocol_version": PROTOCOL_VERSION,
                "https": is_https,
            },
        )

    @app.post("/api/v1/pair/complete")
    async def pair_complete(payload: PairCompleteRequest, request: Request) -> JSONResponse:
        if pairing_coordinator is None:
            return JSONResponse(status_code=503, content={"status": "error", "error_message": "Pairing unavailable."})
        if _is_cross_site_request(request):
            return JSONResponse(status_code=403, content={"status": "error", "error_message": "Cross-site pairing blocked."})

        client_ip = request.client.host if request.client else "unknown"
        if not pairing_coordinator.rate_limiter.allow(f"pair-complete:{client_ip}"):
            return JSONResponse(status_code=429, content={"status": "error", "error_message": "Too many pairing attempts."})

        try:
            record, raw_credential = await asyncio.to_thread(
                pairing_coordinator.complete_pairing,
                token=payload.token,
                device_name=payload.device_name,
                client_ip=client_ip,
            )
        except PairingError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

        response = JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "device_id": record.device_id,
                "device_name": record.name,
                "paired_at": record.paired_at,
            },
        )
        response.set_cookie(
            key=DEVICE_COOKIE_NAME,
            value=raw_credential,
            httponly=True,
            secure=is_https,
            samesite="lax",
            path="/",
            max_age=60 * 60 * 24 * 365,
        )
        return response

    @app.get("/api/v1/auth/status")
    async def auth_status(request: Request) -> dict[str, object]:
        if not auth_required or pairing_coordinator is None:
            return {
                "authenticated": True,
                "require_auth": False,
                "device_id": None,
                "device_name": None,
            }

        raw_cred, _source = _extract_credential(request)
        client_ip = request.client.host if request.client else None
        device = pairing_coordinator.device_store.verify_credential(
            raw_cred,
            client_ip=client_ip,
            touch_last_seen=False,
        )
        return {
            "authenticated": device is not None,
            "require_auth": True,
            "device_id": device.device_id if device else None,
            "device_name": device.name if device else None,
        }

    @app.post("/api/v1/test-message")
    async def test_message(payload: TestMessageRequest, request: Request) -> dict[str, object]:
        req_start_ns = time.perf_counter_ns()
        message_id = uuid.uuid4().hex
        client_ip = request.client.host if request.client else None
        server_processing_ms = round((time.perf_counter_ns() - req_start_ns) / 1_000_000, 3)

        return {
            "status": "ok",
            "protocol_version": PROTOCOL_VERSION,
            "message_id": message_id,
            "echo": payload.message,
            "received_chars": len(payload.message),
            "client_id": payload.client_id,
            "client_ip": client_ip,
            "server_processing_ms": server_processing_ms,
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
        }

    @app.post("/api/v1/transfers")
    async def upload_transfer(
        request: Request,
        file: UploadFile = File(...),
        transfer_id: str = Form(...),
        protocol_version: str = Form(PROTOCOL_VERSION),
        filename: str | None = Form(None),
        mime_type: str | None = Form(None),
        file_size: int | None = Form(None),
        sha256: str | None = Form(None),
        capture_timestamp: str | None = Form(None),
        edited: bool = Form(False),
    ) -> JSONResponse:
        authenticated_device: DeviceRecord | None = None
        if auth_required:
            if _is_cross_site_request(request):
                return JSONResponse(
                    status_code=403,
                    content={"status": "error", "error_code": "cross_site_blocked", "error_message": "Cross-site upload rejected."},
                )

            raw_cred, cred_source = _extract_credential(request)
            proto_hdr = request.headers.get("x-snaplink-protocol", "").strip()
            if cred_source == "cookie" and proto_hdr not in SUPPORTED_PROTOCOL_VERSIONS:
                return JSONResponse(
                    status_code=403,
                    content={
                        "status": "error",
                        "error_code": "missing_protocol_header",
                        "error_message": "Missing X-SnapLink-Protocol security header.",
                    },
                )

            if pairing_coordinator is None:
                return JSONResponse(
                    status_code=401,
                    content={"status": "error", "error_code": "unauthorized", "error_message": "Device authentication unavailable."},
                )

            client_ip = request.client.host if request.client else None
            authenticated_device = pairing_coordinator.device_store.verify_credential(
                raw_cred,
                client_ip=client_ip,
                touch_last_seen=True,
            )
            if authenticated_device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device is not paired or has been revoked. Scan the pairing QR code on Windows.",
                    },
                )

        raw_bytes = await _read_upload_bounded(file, transfer_coordinator.max_upload_bytes)
        if raw_bytes is None:
            too_large = TransferResult(
                transfer_id=transfer_id,
                protocol_version=PROTOCOL_VERSION,
                status="error",
                image_validation_status="failed",
                file_save_status="skipped",
                clipboard_status="skipped",
                deduplicated=False,
                saved_filename=None,
                saved_path=None,
                file_size=None,
                mime_type=None,
                image_width=None,
                image_height=None,
                sha256=None,
                error_code="payload_too_large",
                error_message=(
                    f"Image exceeds maximum allowed size of "
                    f"{transfer_coordinator.max_upload_bytes} bytes."
                ),
                server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, 0.0),
            )
            return JSONResponse(status_code=413, content=too_large.to_response_dict())

        meta = TransferMetadata(
            protocol_version=protocol_version,
            transfer_id=transfer_id,
            filename=filename or file.filename,
            mime_type=mime_type or file.content_type,
            declared_size=file_size,
            declared_sha256=sha256,
            capture_timestamp=capture_timestamp,
            edited=edited,
            device_id=authenticated_device.device_id if authenticated_device else None,
            device_name=authenticated_device.name if authenticated_device else None,
        )
        result = await asyncio.to_thread(transfer_coordinator.process_transfer, raw_bytes, meta)
        return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())

    css_dir = resolved_mobile_dir / "css"
    js_dir = resolved_mobile_dir / "js"
    assets_dir = resolved_mobile_dir / "assets"
    if css_dir.is_dir():
        app.mount("/css", StaticFiles(directory=str(css_dir)), name="mobile-css")
    if js_dir.is_dir():
        app.mount("/js", StaticFiles(directory=str(js_dir)), name="mobile-js")
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="mobile-assets")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def serve_pwa_manifest():
        manifest_path = resolved_mobile_dir / "manifest.webmanifest"
        if not manifest_path.is_file():
            return JSONResponse(status_code=404, content={"error": "Manifest not found."})
        return FileResponse(
            manifest_path,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/sw.js", include_in_schema=False)
    async def serve_service_worker():
        sw_path = resolved_mobile_dir / "sw.js"
        if not sw_path.is_file():
            return JSONResponse(status_code=404, content={"error": "Service worker not found."})
        return FileResponse(
            sw_path,
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-store"},
        )

    @app.get("/pair", include_in_schema=False)
    async def serve_pair_page():
        pair_path = resolved_mobile_dir / "pair.html"
        if not pair_path.is_file():
            return JSONResponse(status_code=404, content={"error": "Pairing page not found."})
        return FileResponse(pair_path)

    @app.get("/", include_in_schema=False)
    async def serve_mobile_index():
        index_path = resolved_mobile_dir / "index.html"
        if not index_path.is_file():
            return JSONResponse(
                status_code=404,
                content={"status": "error", "error": "Mobile client index.html not found."},
            )
        return FileResponse(index_path)

    return app


def create_poc_app(mobile_dir: Path | None = None) -> FastAPI:
    """Backward-compatible factory for Milestone 1 PoC tests."""
    return create_app(mobile_dir=mobile_dir, require_auth=False)
