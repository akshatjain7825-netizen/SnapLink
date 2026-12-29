"""Version 2.0 API router providing capabilities, gallery/file/text shares, and batch endpoints."""

from __future__ import annotations

import asyncio
import json
import socket
from dataclasses import asdict
from typing import Callable

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from shared.protocol.constants import (
    DEFAULT_MAX_TEXT_BYTES,
    DEFAULT_RESUMABLE_CHUNK_BYTES,
    DEFAULT_RESUMABLE_THRESHOLD_BYTES,
    DIRECTION_INBOUND,
    MAX_PDF_PAGES,
    MAX_RESUMABLE_CHUNK_BYTES,
    PROTOCOL_V2_VERSION,
    PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    SUPPORTED_TRANSFER_KINDS_V2,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
)
from windows.app.network.discovery import discover_local_endpoints
from windows.app.network.mdns_advertiser import SERVICE_TYPE as MDNS_SERVICE_TYPE
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DEVICE_COOKIE_NAME, DeviceRecord
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.barcode_service import BarcodeError, SUPPORTED_SYMBOLOGIES, decode_barcodes_from_bytes
from windows.app.services.clipboard_sync import ClipboardSyncError, ClipboardSyncService
from windows.app.services.document_studio import ScannerError, process_scan_bytes
from windows.app.services.history_service import HistoryService
from windows.app.services.ocr_service import OcrError, OfflineOcrService
from windows.app.services.outbound_service import (
    OutboundShareError,
    OutboundShareService,
    build_content_disposition,
)
from windows.app.services.pdf_service import PdfCreatorService, PdfPageInput, PdfServiceError
from windows.app.services.resumable_service import ResumableUploadError, ResumableUploadService
from windows.app.services.share_service import ShareService, ShareServiceError
from windows.app.services.transfer_coordinator import (
    TransferCoordinator,
    TransferMetadata,
    TransferResult,
    TransferTimingMs,
)
from windows.app.storage.transfer_registry import PersistedOutboundOffer, PersistedUploadSession


class CreateBatchRequest(BaseModel):
    batch_id: str = Field(..., min_length=1, max_length=128)
    mode: str = Field(default="files")
    total_items: int = Field(..., ge=1, le=100)
    declared_total_bytes: int | None = Field(default=None, ge=0)
    clipboard_policy: str = Field(default="none")


class TextTransferRequest(BaseModel):
    transfer_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=DEFAULT_MAX_TEXT_BYTES)
    kind: str = Field(default=TRANSFER_KIND_TEXT)
    title: str | None = Field(default=None, max_length=120)
    copy_to_clipboard: bool = Field(default=True)
    save_to_file: bool = Field(default=False)
    batch_id: str | None = Field(default=None, max_length=128)


class CreateUploadSessionRequest(BaseModel):
    transfer_id: str = Field(..., min_length=1, max_length=128)
    filename: str | None = Field(default=None, max_length=255)
    mime_type: str | None = Field(default=None, max_length=128)
    total_size: int = Field(..., ge=1)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    kind: str = Field(default=TRANSFER_KIND_FILE)
    batch_id: str | None = Field(default=None, max_length=128)
    chunk_size: int | None = Field(default=None, ge=1)


class AckOfferRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=32)


class PushClipboardRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=DEFAULT_MAX_TEXT_BYTES)
    event_id: str | None = Field(default=None, max_length=128)


class RenameDeviceRequest(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=48)


def _extract_raw_credential(request: Request) -> tuple[str | None, str]:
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
    return request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site"


def _authenticate_request(
    request: Request,
    pairing_coordinator: PairingCoordinator | None,
    *,
    touch_last_seen: bool = False,
) -> DeviceRecord | None:
    if pairing_coordinator is None:
        return None
    raw_cred, _ = _extract_raw_credential(request)
    client_ip = request.client.host if request.client else None
    return pairing_coordinator.device_store.verify_credential(
        raw_cred,
        client_ip=client_ip,
        touch_last_seen=touch_last_seen,
    )


def _authorize_write(
    request: Request,
    pairing_coordinator: PairingCoordinator | None,
    require_auth: bool,
) -> tuple[str, str | None, JSONResponse | None]:
    """Enforce CSRF checks and device authentication for state-changing v2 endpoints."""
    if _is_cross_site_request(request):
        return (
            "anonymous",
            None,
            JSONResponse(
                status_code=403,
                content={"status": "error", "error_code": "cross_site_blocked", "error_message": "Cross-site request rejected."},
            ),
        )

    if not require_auth:
        return "anonymous", None, None

    raw_cred, cred_source = _extract_raw_credential(request)
    proto_hdr = request.headers.get("x-snaplink-protocol", "").strip()
    if cred_source == "cookie" and proto_hdr not in SUPPORTED_PROTOCOL_VERSIONS:
        return (
            "anonymous",
            None,
            JSONResponse(
                status_code=403,
                content={
                    "status": "error",
                    "error_code": "missing_protocol_header",
                    "error_message": "Missing X-SnapLink-Protocol security header.",
                },
            ),
        )

    if pairing_coordinator is None:
        return (
            "anonymous",
            None,
            JSONResponse(
                status_code=401,
                content={"status": "error", "error_code": "unauthorized", "error_message": "Authentication unavailable."},
            ),
        )

    client_ip = request.client.host if request.client else None
    device = pairing_coordinator.device_store.verify_credential(
        raw_cred,
        client_ip=client_ip,
        touch_last_seen=True,
    )
    if device is None:
        return (
            "anonymous",
            None,
            JSONResponse(
                status_code=401,
                content={
                    "status": "error",
                    "error_code": "unauthorized_or_revoked",
                    "error_message": "Device is not paired or has been revoked.",
                },
            ),
        )
    return device.device_id, device.name, None


def create_v2_router(
    *,
    coordinator: TransferCoordinator,
    pairing_coordinator: PairingCoordinator | None,
    cert_manager: CertManager | None = None,
    clipboard_sync_service: ClipboardSyncService | None = None,
    require_auth: bool,
    is_https: bool,
    on_offer_changed: Callable[[], None] | None = None,
) -> APIRouter:
    """Build the /api/v2 FastAPI router backed by shared domain services."""
    router = APIRouter(prefix="/api/v2", tags=["v2"])
    share_service = ShareService(coordinator)
    resumable_service = ResumableUploadService(coordinator)
    resumable_service.prune_expired_sessions()
    device_store = pairing_coordinator.device_store if pairing_coordinator is not None else None
    outbound_service = OutboundShareService(
        coordinator,
        device_store,
        on_offer_changed=on_offer_changed,
    )
    outbound_service.prune_expired_offers()
    history_service = HistoryService(coordinator)
    ocr_service = OfflineOcrService()
    pdf_service = PdfCreatorService(coordinator)

    def _offer_payload(offer: PersistedOutboundOffer, *, include_text: bool = True) -> dict[str, object]:
        return {
            "offer_id": offer.offer_id,
            "transfer_id": offer.transfer_id,
            "kind": offer.kind,
            "title": offer.title,
            "mime_type": offer.mime_type,
            "file_size": offer.file_size,
            "sha256": offer.sha256,
            "text_content": offer.text_content if include_text else None,
            "status": offer.status,
            "bytes_served": offer.bytes_served,
            "expires_at": offer.expires_at,
            "created_at": offer.created_at,
            "updated_at": offer.updated_at,
            "acknowledged_at": offer.acknowledged_at,
        }

    def _session_payload(sess: PersistedUploadSession) -> dict[str, object]:
        return {
            "session_id": sess.session_id,
            "transfer_id": sess.transfer_id,
            "kind": sess.kind,
            "filename": sess.filename,
            "mime_type": sess.mime_type,
            "total_size": sess.total_size,
            "expected_sha256": sess.expected_sha256,
            "acknowledged_offset": sess.acknowledged_offset,
            "chunk_size": sess.chunk_size,
            "status": sess.status,
            "batch_id": sess.batch_id,
            "warning_code": sess.warning_code,
            "expires_at": sess.expires_at,
            "created_at": sess.created_at,
            "updated_at": sess.updated_at,
        }

    def _resumable_error(exc: ResumableUploadError) -> JSONResponse:
        body: dict[str, object] = {
            "status": "error",
            "error_code": exc.code,
            "error_message": exc.message,
        }
        if exc.expected_offset is not None:
            body["expected_offset"] = exc.expected_offset
        return JSONResponse(status_code=exc.status_code, content=body)

    @router.get("/capabilities")
    async def get_capabilities(request: Request) -> dict[str, object]:
        device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
        authenticated = (not require_auth) or (device is not None)
        return {
            "status": "ok",
            "api_version": PROTOCOL_V2_VERSION,
            "supported_protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
            "https": is_https,
            "require_auth": require_auth,
            "authenticated": authenticated,
            "device_id": device.device_id if device else None,
            "device_name": device.name if device else None,
            "supported_kinds": list(SUPPORTED_TRANSFER_KINDS_V2),
            "limits": {
                "max_photo_bytes": coordinator.max_upload_bytes,
                "max_file_bytes": coordinator.max_file_bytes,
                "max_text_bytes": DEFAULT_MAX_TEXT_BYTES,
                "max_batch_items": coordinator.max_batch_items,
                "max_batch_bytes": coordinator.max_batch_bytes,
                "max_image_pixels": coordinator.max_pixels,
                "max_image_dimension": coordinator.max_dimension,
                "resumable_chunk_bytes": DEFAULT_RESUMABLE_CHUNK_BYTES,
                "resumable_max_chunk_bytes": MAX_RESUMABLE_CHUNK_BYTES,
                "resumable_threshold_bytes": DEFAULT_RESUMABLE_THRESHOLD_BYTES,
                "max_pdf_pages": MAX_PDF_PAGES,
            },
            "smart_folder_mode": coordinator.smart_folder_mode,
            "suspicious_file_policy": coordinator.suspicious_file_policy,
            "features": {
                "camera_capture": True,
                "image_editing": True,
                "persistent_idempotency": coordinator.transfer_registry is not None,
                "gallery_sharing": True,
                "universal_files": True,
                "text_sharing": True,
                "batch_transfers": coordinator.transfer_registry is not None,
                "smart_folders": True,
                "resumable_uploads": coordinator.transfer_registry is not None,
                "laptop_to_phone": coordinator.transfer_registry is not None,
                "history_search": coordinator.transfer_registry is not None,
                "document_studio": True,
                "pwa_install": True,
                "mdns_advertisement": True,
                "clipboard_sync": clipboard_sync_service is not None,
            },
            "future_extensions": {
                "direct_usb": {
                    "supported": False,
                    "status": "deferred",
                },
                "live_media": {
                    "supported": False,
                    "target_version": "3.0",
                }
            },
        }

    @router.post("/batches")
    async def create_batch(payload: CreateBatchRequest, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            batch = await asyncio.to_thread(
                share_service.create_batch,
                batch_id=payload.batch_id,
                device_id=device_id,
                mode=payload.mode,
                total_items=payload.total_items,
                declared_total_bytes=payload.declared_total_bytes,
                clipboard_policy=payload.clipboard_policy,
            )
            return JSONResponse(status_code=200, content={"status": "ok", "batch": asdict(batch)})
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/batches/{batch_id}")
    async def get_batch(batch_id: str, request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(status_code=401, content={"status": "error", "error_code": "unauthorized_or_revoked"})
            device_id = device.device_id
        else:
            device_id = "anonymous"

        try:
            batch, items = await asyncio.to_thread(share_service.get_batch_for_device, batch_id, device_id)
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ok",
                    "batch": asdict(batch),
                    "items": [
                        {
                            "transfer_id": it.transfer_id,
                            "kind": it.kind,
                            "status": it.status,
                            "saved_filename": it.saved_filename,
                            "file_size": it.file_size,
                            "warning_code": it.warning_code,
                            "error_code": it.error_code,
                        }
                        for it in items
                    ],
                },
            )
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/batches/{batch_id}/complete")
    async def complete_batch(batch_id: str, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp
        try:
            summary = await asyncio.to_thread(share_service.finalize_batch_clipboard, batch_id, device_id)
            return JSONResponse(status_code=200, content=summary)
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/batches/{batch_id}/cancel")
    async def cancel_batch(batch_id: str, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp
        try:
            batch = await asyncio.to_thread(share_service.cancel_batch, batch_id, device_id)
            return JSONResponse(status_code=200, content={"status": "ok", "batch": asdict(batch)})
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/transfers/image")
    async def upload_v2_image(
        request: Request,
        file: UploadFile = File(...),
        transfer_id: str = Form(...),
        filename: str | None = Form(None),
        mime_type: str | None = Form(None),
        file_size: int | None = Form(None),
        sha256: str | None = Form(None),
        capture_timestamp: str | None = Form(None),
        edited: bool = Form(False),
        batch_id: str | None = Form(None),
        skip_clipboard: bool = Form(False),
    ) -> JSONResponse:
        device_id, device_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            await file.close()
            return err_resp

        if batch_id:
            try:
                share_service._check_batch_not_canceled(batch_id, device_id)
            except ShareServiceError as exc:
                await file.close()
                return JSONResponse(
                    status_code=exc.status_code,
                    content={"status": "error", "error_code": exc.code, "error_message": exc.message},
                )

        chunks: list[bytes] = []
        total_read = 0
        try:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > coordinator.max_upload_bytes:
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
                        error_message=f"Image exceeds limit of {coordinator.max_upload_bytes} bytes.",
                        server_timing_ms=TransferTimingMs(0.0, 0.0, 0.0, 0.0),
                    )
                    return JSONResponse(status_code=413, content=too_large.to_response_dict())
                chunks.append(chunk)
        finally:
            await file.close()

        meta = TransferMetadata(
            protocol_version=PROTOCOL_VERSION,
            transfer_id=transfer_id,
            filename=filename or file.filename,
            mime_type=mime_type or file.content_type,
            declared_size=file_size,
            declared_sha256=sha256,
            capture_timestamp=capture_timestamp,
            edited=edited,
            device_id=device_id,
            device_name=device_name,
            direction=DIRECTION_INBOUND,
            kind=TRANSFER_KIND_IMAGE,
            batch_id=batch_id,
            skip_clipboard=skip_clipboard,
        )
        result = await asyncio.to_thread(coordinator.process_transfer, b"".join(chunks), meta)
        return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())

    @router.post("/transfers/file")
    async def upload_v2_file(
        request: Request,
        file: UploadFile = File(...),
        transfer_id: str = Form(...),
        filename: str | None = Form(None),
        mime_type: str | None = Form(None),
        file_size: int | None = Form(None),
        sha256: str | None = Form(None),
        batch_id: str | None = Form(None),
        copy_file_ref: bool = Form(False),
    ) -> JSONResponse:
        device_id, device_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            await file.close()
            return err_resp

        try:
            result = await share_service.process_streamed_file_upload(
                upload=file,
                transfer_id=transfer_id,
                device_id=device_id,
                device_name=device_name,
                raw_filename=filename or file.filename,
                declared_mime=mime_type or file.content_type,
                declared_size=file_size,
                declared_sha256=sha256,
                batch_id=batch_id,
                copy_file_ref=copy_file_ref,
            )
            return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/transfers/text")
    async def upload_v2_text(payload: TextTransferRequest, request: Request) -> JSONResponse:
        device_id, device_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            result = await asyncio.to_thread(
                share_service.process_text_transfer,
                transfer_id=payload.transfer_id,
                device_id=device_id,
                device_name=device_name,
                text=payload.text,
                kind=payload.kind,
                title=payload.title,
                copy_to_clipboard=payload.copy_to_clipboard,
                save_to_file=payload.save_to_file,
                batch_id=payload.batch_id,
            )
            return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())
        except ShareServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/transfers/{transfer_id}")
    async def get_transfer_status(transfer_id: str, request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            scope_device = device.device_id
        else:
            scope_device = "anonymous"

        if coordinator.transfer_registry is None:
            return JSONResponse(
                status_code=404,
                content={"status": "error", "error_code": "not_found", "error_message": "Transfer not found."},
            )

        rec = coordinator.transfer_registry.get_transfer(
            scope_device,
            transfer_id.strip(),
            DIRECTION_INBOUND,
        )
        if rec is None:
            return JSONResponse(
                status_code=404,
                content={"status": "error", "error_code": "not_found", "error_message": "Transfer not found."},
            )

        return JSONResponse(
            status_code=200,
            content={
                "status": rec.status,
                "transfer_id": rec.transfer_id,
                "direction": rec.direction,
                "kind": rec.kind,
                "saved_filename": rec.saved_filename,
                "storage_relpath": rec.storage_relpath,
                "file_size": rec.file_size,
                "mime_type": rec.mime_type,
                "image_dimensions": (
                    {"width": rec.image_width, "height": rec.image_height}
                    if rec.image_width is not None and rec.image_height is not None
                    else None
                ),
                "sha256": rec.sha256,
                "file_save_status": rec.file_save_status,
                "clipboard_status": rec.clipboard_status,
                "warning_code": rec.warning_code,
                "created_at": rec.created_at,
                "updated_at": rec.updated_at,
            },
        )

    @router.post("/uploads/sessions")
    async def create_or_resume_upload_session(
        payload: CreateUploadSessionRequest,
        request: Request,
    ) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            session, completed = await asyncio.to_thread(
                resumable_service.create_or_resume_session,
                device_id=device_id,
                transfer_id=payload.transfer_id,
                filename=payload.filename,
                mime_type=payload.mime_type,
                total_size=payload.total_size,
                expected_sha256=payload.sha256,
                kind=payload.kind,
                batch_id=payload.batch_id,
                requested_chunk_size=payload.chunk_size,
            )
        except ResumableUploadError as exc:
            return _resumable_error(exc)

        if completed is not None:
            return JSONResponse(
                status_code=200,
                content={
                    "status": "completed",
                    "already_completed": True,
                    "transfer": {
                        "transfer_id": completed.transfer_id,
                        "status": completed.status,
                        "saved_filename": completed.saved_filename,
                        "storage_relpath": completed.storage_relpath,
                        "file_size": completed.file_size,
                        "mime_type": completed.mime_type,
                        "sha256": completed.sha256,
                        "file_save_status": completed.file_save_status,
                        "clipboard_status": completed.clipboard_status,
                        "warning_code": completed.warning_code,
                    },
                },
            )

        assert session is not None
        return JSONResponse(
            status_code=200,
            content={
                "status": "active",
                "already_completed": False,
                "session": _session_payload(session),
            },
        )

    @router.get("/uploads/sessions/{session_id}")
    async def get_upload_session_status(session_id: str, request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            device_id = device.device_id
        else:
            device_id = "anonymous"

        try:
            sess = await asyncio.to_thread(resumable_service.get_session_status, session_id, device_id)
            return JSONResponse(status_code=200, content={"status": "ok", "session": _session_payload(sess)})
        except ResumableUploadError as exc:
            return _resumable_error(exc)

    @router.put("/uploads/sessions/{session_id}/chunks")
    async def upload_session_chunk(session_id: str, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        raw_offset = request.headers.get("x-chunk-offset", "").strip()
        if not raw_offset:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "error",
                    "error_code": "missing_chunk_offset",
                    "error_message": "X-Chunk-Offset header is required.",
                },
            )
        try:
            offset = int(raw_offset)
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "error",
                    "error_code": "invalid_chunk_offset",
                    "error_message": "X-Chunk-Offset must be a non-negative integer.",
                },
            )
        if offset < 0:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "error",
                    "error_code": "invalid_chunk_offset",
                    "error_message": "X-Chunk-Offset must be non-negative.",
                },
            )

        content_length_raw = request.headers.get("content-length")
        if content_length_raw:
            try:
                if int(content_length_raw) > MAX_RESUMABLE_CHUNK_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "status": "error",
                            "error_code": "chunk_too_large",
                            "error_message": f"Chunk exceeds maximum allowed size of {MAX_RESUMABLE_CHUNK_BYTES} bytes.",
                        },
                    )
            except ValueError:
                pass

        buf = bytearray()
        async for piece in request.stream():
            if len(buf) + len(piece) > MAX_RESUMABLE_CHUNK_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "status": "error",
                        "error_code": "chunk_too_large",
                        "error_message": f"Chunk exceeds maximum allowed size of {MAX_RESUMABLE_CHUNK_BYTES} bytes.",
                    },
                )
            buf.extend(piece)

        chunk_sha256 = request.headers.get("x-chunk-sha256")
        try:
            sess, deduplicated = await asyncio.to_thread(
                resumable_service.write_chunk,
                session_id=session_id,
                device_id=device_id,
                offset=offset,
                chunk_bytes=bytes(buf),
                chunk_sha256=chunk_sha256,
            )
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ok",
                    "deduplicated": deduplicated,
                    "acknowledged_offset": sess.acknowledged_offset,
                    "total_size": sess.total_size,
                    "session": _session_payload(sess),
                },
            )
        except ResumableUploadError as exc:
            return _resumable_error(exc)

    @router.post("/uploads/sessions/{session_id}/finalize")
    async def finalize_upload_session(session_id: str, request: Request) -> JSONResponse:
        device_id, device_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            result = await asyncio.to_thread(
                resumable_service.finalize_session,
                session_id=session_id,
                device_id=device_id,
                device_name=device_name,
            )
            return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())
        except ResumableUploadError as exc:
            return _resumable_error(exc)

    @router.delete("/uploads/sessions/{session_id}")
    async def delete_upload_session(session_id: str, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            sess = await asyncio.to_thread(resumable_service.cancel_session, session_id, device_id)
            return JSONResponse(status_code=200, content={"status": "ok", "session": _session_payload(sess)})
        except ResumableUploadError as exc:
            return _resumable_error(exc)

    @router.post("/uploads/sessions/{session_id}/cancel")
    async def cancel_upload_session(session_id: str, request: Request) -> JSONResponse:
        return await delete_upload_session(session_id, request)

    @router.get("/inbox/offers")
    async def list_inbox_offers(
        request: Request,
        include_terminal: bool = False,
    ) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            device_id = device.device_id
        else:
            device_id = "anonymous"

        offers = await asyncio.to_thread(
            outbound_service.list_inbox_offers,
            device_id,
            include_terminal=include_terminal,
        )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "offers": [_offer_payload(o) for o in offers],
            },
        )

    @router.get("/inbox/offers/{offer_id}/download")
    async def download_inbox_offer(offer_id: str, request: Request):
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=True)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            device_id = device.device_id
        else:
            device_id = "anonymous"

        range_header = request.headers.get("range")
        try:
            slice_info = await asyncio.to_thread(
                outbound_service.prepare_offer_download,
                offer_id,
                device_id,
                range_header,
            )
        except OutboundShareError as exc:
            headers = {"Content-Range": "bytes */*"} if exc.status_code == 416 else None
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
                headers=headers,
            )

        content_len = (slice_info.end - slice_info.start) + 1
        resp_headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": build_content_disposition(slice_info.filename),
            "Content-Length": str(content_len),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        if slice_info.sha256:
            resp_headers["X-SnapLink-Offer-Sha256"] = slice_info.sha256
        if slice_info.is_partial:
            resp_headers["Content-Range"] = (
                f"bytes {slice_info.start}-{slice_info.end}/{slice_info.total_size}"
            )

        async def _stream_body():
            sent = 0
            reached_eof = False
            try:
                if slice_info.inline_bytes is not None:
                    piece = slice_info.inline_bytes[slice_info.start : slice_info.end + 1]
                    sent = len(piece)
                    reached_eof = (slice_info.end + 1) >= slice_info.total_size
                    yield piece
                    return

                assert slice_info.source_path is not None
                with open(slice_info.source_path, "rb") as handle:
                    handle.seek(slice_info.start)
                    remaining = content_len
                    while remaining > 0:
                        to_read = min(256 * 1024, remaining)
                        chunk = handle.read(to_read)
                        if not chunk:
                            break
                        sent += len(chunk)
                        remaining -= len(chunk)
                        yield chunk
                if remaining == 0 and (slice_info.end + 1) >= slice_info.total_size:
                    reached_eof = True
            finally:
                await asyncio.to_thread(
                    outbound_service.complete_offer_stream,
                    offer_id,
                    slice_info.start + sent,
                    reached_eof,
                )

        return StreamingResponse(
            _stream_body(),
            status_code=206 if slice_info.is_partial else 200,
            media_type=slice_info.mime_type,
            headers=resp_headers,
        )

    @router.post("/inbox/offers/{offer_id}/ack")
    async def ack_inbox_offer(
        offer_id: str,
        payload: AckOfferRequest,
        request: Request,
    ) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        try:
            updated = await asyncio.to_thread(
                outbound_service.acknowledge_offer,
                offer_id,
                device_id,
                payload.action,
            )
            return JSONResponse(status_code=200, content={"status": "ok", "offer": _offer_payload(updated)})
        except OutboundShareError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/history")
    async def get_device_history(
        request: Request,
        direction: str | None = None,
        kind: str | None = None,
        q: str | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            device_id = device.device_id
        else:
            device_id = "anonymous"

        records = await asyncio.to_thread(
            history_service.search,
            device_id=device_id,
            direction=direction,
            kind=kind,
            query=q,
            limit=limit,
            offset=offset,
        )
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "items": [
                    {
                        "transfer_id": r.transfer_id,
                        "direction": r.direction,
                        "kind": r.kind,
                        "status": r.status,
                        "title": r.saved_filename or r.original_filename or f"{r.kind.upper()} ({r.file_size or 0} B)",
                        "storage_relpath": r.storage_relpath,
                        "file_size": r.file_size,
                        "mime_type": r.mime_type,
                        "clipboard_status": r.clipboard_status,
                        "warning_code": r.warning_code,
                        "text_content": r.text_content if r.text_preview_optin else None,
                        "total_ms": r.total_ms,
                        "created_at": r.created_at,
                    }
                    for r in records
                ],
            },
        )

    @router.delete("/history/{transfer_id}")
    async def delete_device_history_record(
        transfer_id: str,
        request: Request,
        direction: str = "inbound",
    ) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        if direction not in {"inbound", "outbound"}:
            return JSONResponse(
                status_code=400,
                content={"status": "error", "error_code": "invalid_direction", "error_message": "direction must be inbound or outbound."},
            )

        deleted, _ = await asyncio.to_thread(
            history_service.delete_entry,
            device_id,
            transfer_id.strip(),
            direction,
            delete_file=False,
        )
        if not deleted:
            return JSONResponse(
                status_code=404,
                content={"status": "error", "error_code": "not_found", "error_message": "History entry not found."},
            )
        return JSONResponse(status_code=200, content={"status": "ok", "deleted": True})

    @router.post("/studio/scan")
    async def studio_scan_preview(
        request: Request,
        file: UploadFile = File(...),
        corners_json: str | None = Form(None),
        mode: str = Form("enhanced"),
        rotation_deg: int = Form(0),
    ):
        _device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            await file.close()
            return err_resp

        chunks: list[bytes] = []
        total_read = 0
        try:
            while True:
                piece = await file.read(1024 * 1024)
                if not piece:
                    break
                total_read += len(piece)
                if total_read > coordinator.max_upload_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"status": "error", "error_code": "payload_too_large", "error_message": "Image exceeds upload limit."},
                    )
                chunks.append(piece)
        finally:
            await file.close()

        parsed_corners = None
        if corners_json:
            try:
                parsed_corners = json.loads(corners_json)
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "error_code": "invalid_corners", "error_message": "Malformed corners_json."},
                )

        try:
            out_bytes, detected, dims = await asyncio.to_thread(
                process_scan_bytes,
                b"".join(chunks),
                corners_norm=parsed_corners,
                mode=mode,
                rotation_deg=rotation_deg,
                max_upload_bytes=coordinator.max_upload_bytes,
            )
            return Response(
                content=out_bytes,
                status_code=200,
                media_type="image/jpeg",
                headers={
                    "Cache-Control": "no-store",
                    "X-SnapLink-Scan-Method": detected.method,
                    "X-SnapLink-Scan-Confidence": str(detected.confidence),
                    "X-SnapLink-Output-Width": str(dims[0]),
                    "X-SnapLink-Output-Height": str(dims[1]),
                },
            )
        except ScannerError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/studio/ocr/status")
    async def studio_ocr_status(request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={"status": "error", "error_code": "unauthorized_or_revoked", "error_message": "Device authentication required."},
                )
        caps = await asyncio.to_thread(ocr_service.get_capabilities)
        return JSONResponse(status_code=200, content={"status": "ok", **caps})

    @router.post("/studio/ocr")
    async def studio_run_ocr(
        request: Request,
        file: UploadFile = File(...),
        language: str = Form("en"),
    ) -> JSONResponse:
        _device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            await file.close()
            return err_resp

        chunks: list[bytes] = []
        total_read = 0
        try:
            while True:
                piece = await file.read(1024 * 1024)
                if not piece:
                    break
                total_read += len(piece)
                if total_read > coordinator.max_upload_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"status": "error", "error_code": "payload_too_large", "error_message": "Image exceeds upload limit."},
                    )
                chunks.append(piece)
        finally:
            await file.close()

        try:
            ocr_res = await asyncio.to_thread(
                ocr_service.recognize_bytes,
                b"".join(chunks),
                language=language,
                max_upload_bytes=coordinator.max_upload_bytes,
            )
            return JSONResponse(status_code=200, content={"status": "ok", **asdict(ocr_res)})
        except OcrError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/studio/pdf")
    async def studio_create_pdf(
        request: Request,
        files: list[UploadFile] = File(...),
        transfer_id: str = Form(...),
        filename: str = Form("SnapLink_Scan.pdf"),
        page_size: str = Form("fit"),
        rotations_json: str | None = Form(None),
        copy_file_ref: bool = Form(False),
    ) -> JSONResponse:
        device_id, device_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            for up in files:
                await up.close()
            return err_resp

        if len(files) > MAX_PDF_PAGES:
            for up in files:
                await up.close()
            return JSONResponse(
                status_code=400,
                content={"status": "error", "error_code": "too_many_pages", "error_message": f"Maximum {MAX_PDF_PAGES} pages allowed."},
            )

        rotations: list[int] = []
        if rotations_json:
            try:
                raw_rot = json.loads(rotations_json)
                if isinstance(raw_rot, list):
                    rotations = [int(x) for x in raw_rot]
            except (ValueError, TypeError):
                rotations = []

        pages: list[PdfPageInput] = []
        total_bytes = 0
        try:
            for idx, up in enumerate(files):
                buf: list[bytes] = []
                item_bytes = 0
                while True:
                    piece = await up.read(1024 * 1024)
                    if not piece:
                        break
                    item_bytes += len(piece)
                    total_bytes += len(piece)
                    if item_bytes > coordinator.max_upload_bytes or total_bytes > coordinator.max_batch_bytes:
                        return JSONResponse(
                            status_code=413,
                            content={"status": "error", "error_code": "payload_too_large", "error_message": "PDF pages exceed configured size limit."},
                        )
                    buf.append(piece)
                rot = rotations[idx] if idx < len(rotations) else 0
                pages.append(PdfPageInput(raw_bytes=b"".join(buf), rotation_deg=rot))
        finally:
            for up in files:
                await up.close()

        try:
            result = await asyncio.to_thread(
                pdf_service.create_and_save_pdf,
                pages=pages,
                transfer_id=transfer_id,
                filename=filename,
                page_size=page_size,
                copy_file_ref=copy_file_ref,
                device_id=device_id,
                device_name=device_name,
            )
            return JSONResponse(status_code=result.http_status_code(), content=result.to_response_dict())
        except PdfServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/discovery")
    async def get_local_discovery(request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )

        host = socket.gethostname().strip() or "snaplink-pc"
        scheme = "https" if is_https else "http"
        port = request.url.port or 5050
        endpoints = discover_local_endpoints()
        ca_fingerprint: str | None = None
        if is_https and cert_manager is not None:
            try:
                bundle = cert_manager.ensure_server_cert(ip_addresses=[e.ip_address for e in endpoints])
                ca_fingerprint = bundle.ca_fingerprint_sha256
            except Exception:
                ca_fingerprint = None

        return JSONResponse(
            status_code=200,
            headers={"Cache-Control": "no-store"},
            content={
                "status": "ok",
                "hostname": host,
                "mdns_host": f"{host}.local",
                "mdns_service": MDNS_SERVICE_TYPE,
                "https": is_https,
                "supported_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
                "ca_fingerprint_sha256": ca_fingerprint,
                "endpoints": [
                    {
                        "category": ep.category,
                        "interface_name": ep.interface_name,
                        "ip_address": ep.ip_address,
                        "url": f"{ep.url(port, scheme=scheme)}/",
                    }
                    for ep in endpoints
                ],
            },
        )

    @router.post("/studio/barcode")
    async def studio_decode_barcode(
        request: Request,
        file: UploadFile = File(...),
    ) -> JSONResponse:
        _device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            await file.close()
            return err_resp

        chunks: list[bytes] = []
        total_read = 0
        try:
            while True:
                piece = await file.read(1024 * 1024)
                if not piece:
                    break
                total_read += len(piece)
                if total_read > coordinator.max_upload_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"status": "error", "error_code": "payload_too_large", "error_message": "Image exceeds upload limit."},
                    )
                chunks.append(piece)
        finally:
            await file.close()

        try:
            decoded = await asyncio.to_thread(
                decode_barcodes_from_bytes,
                b"".join(chunks),
                max_upload_bytes=coordinator.max_upload_bytes,
            )
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ok",
                    "found": len(decoded) > 0,
                    "engine": "snaplink_local",
                    "supported_symbologies": list(SUPPORTED_SYMBOLOGIES),
                    "results": [{"format": d.format, "raw_value": d.raw_value} for d in decoded],
                },
            )
        except BarcodeError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.get("/clipboard/latest")
    async def get_clipboard_sync_latest(request: Request) -> JSONResponse:
        if require_auth:
            device = _authenticate_request(request, pairing_coordinator, touch_last_seen=False)
            if device is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "status": "error",
                        "error_code": "unauthorized_or_revoked",
                        "error_message": "Device authentication required.",
                    },
                )
            device_id = device.device_id
        else:
            device_id = "anonymous"

        if clipboard_sync_service is None:
            return JSONResponse(
                status_code=200,
                headers={"Cache-Control": "no-store"},
                content={
                    "status": "ok",
                    "enabled": False,
                    "paused": False,
                    "eligible": False,
                    "direction": "none",
                    "reason": "Clipboard sync is disabled on Windows.",
                    "latest": None,
                },
            )

        state = await asyncio.to_thread(clipboard_sync_service.status_for_device, device_id)
        return JSONResponse(status_code=200, headers={"Cache-Control": "no-store"}, content={"status": "ok", **state})

    @router.post("/clipboard/push")
    async def push_clipboard_from_phone(
        payload: PushClipboardRequest,
        request: Request,
    ) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp

        if clipboard_sync_service is None:
            return JSONResponse(
                status_code=403,
                content={
                    "status": "error",
                    "error_code": "sync_not_allowed",
                    "error_message": "Clipboard sync is disabled on Windows.",
                },
            )

        try:
            dedup, sha = await asyncio.to_thread(
                clipboard_sync_service.apply_phone_text,
                device_id,
                payload.text,
                event_id=payload.event_id,
            )
            return JSONResponse(
                status_code=200,
                content={"status": "ok", "deduplicated": dedup, "sha256": sha},
            )
        except ClipboardSyncError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"status": "error", "error_code": exc.code, "error_message": exc.message},
            )

    @router.post("/device/rename")
    async def rename_self_device(payload: RenameDeviceRequest, request: Request) -> JSONResponse:
        device_id, _dev_name, err_resp = _authorize_write(request, pairing_coordinator, require_auth)
        if err_resp is not None:
            return err_resp
        if device_store is None or not require_auth:
            return JSONResponse(status_code=400, content={"status": "error", "error_message": "Device store unavailable."})
        from windows.app.security.device_store import sanitize_device_name

        cleaned = sanitize_device_name(payload.device_name)
        ok = device_store.rename_device(device_id, cleaned)
        if not ok:
            return JSONResponse(status_code=404, content={"status": "error", "error_message": "Device not found."})
        if on_offer_changed is not None:
            try:
                on_offer_changed()
            except Exception:
                pass
        return JSONResponse(status_code=200, content={"status": "ok", "device_id": device_id, "device_name": cleaned})

    return router
