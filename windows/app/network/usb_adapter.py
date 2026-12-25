"""Shared USB transport adapter routing authenticated SLU2 frames to core SnapLink services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Callable

from shared.protocol.constants import (
    DIRECTION_INBOUND,
    PROTOCOL_V2_VERSION,
    PROTOCOL_VERSION,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.network.usb_protocol import (
    DEFAULT_USB_CHUNK_BYTES,
    MAX_USB_PAYLOAD_BYTES,
    MSG_CANCEL,
    MSG_ERROR,
    MSG_HELLO,
    MSG_HELLO_ACK,
    MSG_PING,
    MSG_PONG,
    MSG_SEND_FILE_CHUNK,
    MSG_SEND_IMAGE,
    MSG_SEND_TEXT,
    MSG_TRANSFER_ACK,
    MSG_UPLOAD_ACK,
    MSG_UPLOAD_COMMIT,
    MSG_UPLOAD_INIT,
    MSG_UPLOAD_STATUS,
    UsbFrame,
    UsbFrameError,
    decode_frame,
    encode_frame,
    write_all,
)
from windows.app.security.device_store import DeviceRecord, DeviceStore
from windows.app.services.resumable_service import ResumableUploadError, ResumableUploadService
from windows.app.services.share_service import ShareService, ShareServiceError
from windows.app.services.transfer_coordinator import TransferCoordinator, TransferMetadata


@dataclass
class UsbSessionState:
    device: DeviceRecord | None = None


class UsbSessionAdapter:
    """Handles an authenticated USB accessory byte stream without duplicating business logic."""

    def __init__(
        self,
        *,
        coordinator: TransferCoordinator,
        device_store: DeviceStore,
        share_service: ShareService | None = None,
        resumable_service: ResumableUploadService | None = None,
        on_auth_changed: Callable[[DeviceRecord | None], None] | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.device_store = device_store
        self.share_service = share_service or ShareService(coordinator)
        self.resumable_service = resumable_service or ResumableUploadService(coordinator)
        self._on_auth_changed = on_auth_changed

    def _notify_auth(self, device: DeviceRecord | None) -> None:
        if self._on_auth_changed is not None:
            try:
                self._on_auth_changed(device)
            except Exception:
                pass

    def _error_frame(
        self,
        seq_id: int,
        code: str,
        message: str,
        *,
        expected_offset: int | None = None,
    ) -> bytes:
        meta: dict[str, object] = {"error_code": code, "error_message": message}
        if expected_offset is not None:
            meta["expected_offset"] = expected_offset
        return encode_frame(MSG_ERROR, seq_id=seq_id, meta=meta)

    def handle_frame(self, frame: UsbFrame, state: UsbSessionState) -> bytes:
        """Process one validated SLU2 frame and return an encoded SLU2 response frame."""
        if frame.msg_type == MSG_PING:
            return encode_frame(MSG_PONG, seq_id=frame.seq_id, meta={"status": "ok"})

        if frame.msg_type == MSG_HELLO:
            cred = str(frame.meta.get("credential") or "").strip()
            device = self.device_store.verify_credential(cred, client_ip="usb-aoa", touch_last_seen=True)
            if device is None:
                state.device = None
                self._notify_auth(None)
                return self._error_frame(
                    frame.seq_id,
                    "unauthorized_or_revoked",
                    "Device credential invalid or revoked.",
                )
            state.device = device
            self._notify_auth(device)
            return encode_frame(
                MSG_HELLO_ACK,
                seq_id=frame.seq_id,
                meta={
                    "status": "ok",
                    "device_id": device.device_id,
                    "device_name": device.name,
                    "api_version": PROTOCOL_V2_VERSION,
                    "max_frame_payload_bytes": MAX_USB_PAYLOAD_BYTES,
                    "recommended_chunk_bytes": DEFAULT_USB_CHUNK_BYTES,
                    "chunked_uploads": self.coordinator.transfer_registry is not None,
                    "max_image_bytes": self.coordinator.max_upload_bytes,
                    "max_file_bytes": self.coordinator.max_file_bytes,
                },
            )

        # Every data transfer frame requires active non-revoked session authentication
        if state.device is None:
            return self._error_frame(
                frame.seq_id,
                "unauthenticated",
                "Send HELLO with valid device credential first.",
            )
        # Re-verify revocation before processing any sensitive payload
        fresh_device = self.device_store.get_device(state.device.device_id)
        if fresh_device is None or fresh_device.is_revoked:
            state.device = None
            self._notify_auth(None)
            return self._error_frame(
                frame.seq_id,
                "unauthorized_or_revoked",
                "Device has been revoked.",
            )

        if frame.msg_type == MSG_SEND_IMAGE:
            transfer_id = str(frame.meta.get("transfer_id") or "").strip()
            if not transfer_id:
                return self._error_frame(frame.seq_id, "invalid_transfer_id", "transfer_id is required.")
            meta = TransferMetadata(
                protocol_version=PROTOCOL_VERSION,
                transfer_id=transfer_id,
                filename=str(frame.meta.get("filename") or "usb_capture.jpg"),
                mime_type=str(frame.meta.get("mime_type") or "image/jpeg"),
                declared_size=len(frame.payload),
                declared_sha256=(str(frame.meta["sha256"]) if frame.meta.get("sha256") else None),
                edited=bool(frame.meta.get("edited", False)),
                device_id=fresh_device.device_id,
                device_name=fresh_device.name,
                direction=DIRECTION_INBOUND,
                kind=TRANSFER_KIND_IMAGE,
            )
            result = self.coordinator.process_transfer(frame.payload, meta)
            return encode_frame(
                MSG_TRANSFER_ACK,
                seq_id=frame.seq_id,
                meta=result.to_response_dict(),
            )

        if frame.msg_type == MSG_UPLOAD_INIT:
            return self._handle_upload_init(frame, fresh_device)

        if frame.msg_type == MSG_SEND_FILE_CHUNK:
            return self._handle_upload_chunk(frame, fresh_device)

        if frame.msg_type == MSG_UPLOAD_STATUS:
            return self._handle_upload_status(frame, fresh_device)

        if frame.msg_type == MSG_UPLOAD_COMMIT:
            return self._handle_upload_commit(frame, fresh_device)

        if frame.msg_type == MSG_CANCEL:
            return self._handle_upload_cancel(frame, fresh_device)

        if frame.msg_type == MSG_SEND_TEXT:
            transfer_id = str(frame.meta.get("transfer_id") or "").strip()
            try:
                text = frame.payload.decode("utf-8")
            except UnicodeDecodeError:
                return self._error_frame(frame.seq_id, "invalid_utf8", "Text payload must be valid UTF-8.")
            kind = str(frame.meta.get("kind") or TRANSFER_KIND_TEXT)
            if kind not in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
                kind = TRANSFER_KIND_TEXT
            try:
                result = self.share_service.process_text_transfer(
                    transfer_id=transfer_id,
                    text=text,
                    kind=kind,
                    copy_to_clipboard=bool(frame.meta.get("copy_to_clipboard", True)),
                    save_to_file=bool(frame.meta.get("save_to_file", False)),
                    device_id=fresh_device.device_id,
                    device_name=fresh_device.name,
                )
                return encode_frame(
                    MSG_TRANSFER_ACK,
                    seq_id=frame.seq_id,
                    meta=result.to_response_dict(),
                )
            except ShareServiceError as exc:
                return self._error_frame(frame.seq_id, exc.code, exc.message)

        return self._error_frame(
            frame.seq_id,
            "unsupported_message_type",
            f"Unknown msg_type {frame.msg_type}.",
        )

    def _handle_upload_init(self, frame: UsbFrame, device: DeviceRecord) -> bytes:
        transfer_id = str(frame.meta.get("transfer_id") or "").strip()
        kind = str(frame.meta.get("kind") or TRANSFER_KIND_FILE)
        if kind not in {TRANSFER_KIND_FILE, TRANSFER_KIND_IMAGE}:
            return self._error_frame(frame.seq_id, "invalid_kind", "Upload kind must be 'file' or 'image'.")
        try:
            total_size = int(frame.meta.get("total_size", 0))
        except (TypeError, ValueError):
            return self._error_frame(frame.seq_id, "invalid_total_size", "total_size must be an integer.")
        raw_chunk_size = frame.meta.get("chunk_size")
        requested_chunk = DEFAULT_USB_CHUNK_BYTES
        if raw_chunk_size is not None:
            try:
                requested_chunk = max(64 * 1024, min(MAX_USB_PAYLOAD_BYTES, int(raw_chunk_size)))
            except (TypeError, ValueError):
                return self._error_frame(frame.seq_id, "invalid_chunk_size", "chunk_size must be an integer.")

        try:
            session, completed = self.resumable_service.create_or_resume_session(
                device_id=device.device_id,
                transfer_id=transfer_id,
                filename=(str(frame.meta["filename"]) if frame.meta.get("filename") else None),
                mime_type=(str(frame.meta["mime_type"]) if frame.meta.get("mime_type") else None),
                total_size=total_size,
                expected_sha256=(str(frame.meta["sha256"]) if frame.meta.get("sha256") else None),
                kind=kind,
                requested_chunk_size=requested_chunk,
            )
        except ResumableUploadError as exc:
            return self._error_frame(frame.seq_id, exc.code, exc.message, expected_offset=exc.expected_offset)

        if completed is not None:
            return encode_frame(
                MSG_UPLOAD_ACK,
                seq_id=frame.seq_id,
                meta={
                    "status": "completed",
                    "deduplicated": True,
                    "transfer_id": completed.transfer_id,
                    "saved_filename": completed.saved_filename,
                    "saved_path": completed.saved_path,
                    "file_size": completed.file_size,
                    "sha256": completed.sha256,
                },
            )

        assert session is not None
        return encode_frame(
            MSG_UPLOAD_ACK,
            seq_id=frame.seq_id,
            meta={
                "status": "active",
                "deduplicated": False,
                "session_id": session.session_id,
                "transfer_id": session.transfer_id,
                "acknowledged_offset": session.acknowledged_offset,
                "chunk_size": min(session.chunk_size, MAX_USB_PAYLOAD_BYTES),
                "total_size": session.total_size,
            },
        )

    def _handle_upload_chunk(self, frame: UsbFrame, device: DeviceRecord) -> bytes:
        session_id = str(frame.meta.get("session_id") or "").strip()
        if not session_id:
            return self._error_frame(frame.seq_id, "invalid_session_id", "session_id is required.")
        try:
            offset = int(frame.meta.get("offset", -1))
        except (TypeError, ValueError):
            return self._error_frame(frame.seq_id, "invalid_offset", "offset must be an integer.")
        chunk_sha = str(frame.meta["chunk_sha256"]) if frame.meta.get("chunk_sha256") else None

        try:
            session, deduplicated = self.resumable_service.write_chunk(
                session_id=session_id,
                device_id=device.device_id,
                offset=offset,
                chunk_bytes=frame.payload,
                chunk_sha256=chunk_sha,
            )
        except ResumableUploadError as exc:
            return self._error_frame(frame.seq_id, exc.code, exc.message, expected_offset=exc.expected_offset)

        return encode_frame(
            MSG_UPLOAD_ACK,
            seq_id=frame.seq_id,
            meta={
                "status": "ok",
                "session_id": session.session_id,
                "acknowledged_offset": session.acknowledged_offset,
                "total_size": session.total_size,
                "deduplicated": deduplicated,
            },
        )

    def _handle_upload_status(self, frame: UsbFrame, device: DeviceRecord) -> bytes:
        session_id = str(frame.meta.get("session_id") or "").strip()
        if not session_id:
            return self._error_frame(frame.seq_id, "invalid_session_id", "session_id is required.")
        try:
            session = self.resumable_service.get_session_status(session_id, device.device_id)
        except ResumableUploadError as exc:
            return self._error_frame(frame.seq_id, exc.code, exc.message, expected_offset=exc.expected_offset)
        return encode_frame(
            MSG_UPLOAD_ACK,
            seq_id=frame.seq_id,
            meta={
                "status": session.status,
                "session_id": session.session_id,
                "transfer_id": session.transfer_id,
                "acknowledged_offset": session.acknowledged_offset,
                "total_size": session.total_size,
                "chunk_size": min(session.chunk_size, MAX_USB_PAYLOAD_BYTES),
            },
        )

    def _handle_upload_commit(self, frame: UsbFrame, device: DeviceRecord) -> bytes:
        session_id = str(frame.meta.get("session_id") or "").strip()
        if not session_id:
            return self._error_frame(frame.seq_id, "invalid_session_id", "session_id is required.")
        try:
            result = self.resumable_service.finalize_session(
                session_id=session_id,
                device_id=device.device_id,
                device_name=device.name,
            )
        except ResumableUploadError as exc:
            return self._error_frame(frame.seq_id, exc.code, exc.message, expected_offset=exc.expected_offset)
        return encode_frame(
            MSG_TRANSFER_ACK,
            seq_id=frame.seq_id,
            meta=result.to_response_dict(),
        )

    def _handle_upload_cancel(self, frame: UsbFrame, device: DeviceRecord) -> bytes:
        session_id = str(frame.meta.get("session_id") or "").strip()
        if not session_id:
            return self._error_frame(frame.seq_id, "invalid_session_id", "session_id is required.")
        try:
            session = self.resumable_service.cancel_session(session_id, device.device_id)
        except ResumableUploadError as exc:
            return self._error_frame(frame.seq_id, exc.code, exc.message, expected_offset=exc.expected_offset)
        return encode_frame(
            MSG_TRANSFER_ACK,
            seq_id=frame.seq_id,
            meta={
                "status": "canceled",
                "session_id": session.session_id,
                "transfer_id": session.transfer_id,
            },
        )

    def serve_stream(self, rx_stream: BinaryIO, tx_stream: BinaryIO) -> None:
        """Process frames sequentially on a reliable bidirectional USB stream until EOF or fatal error."""
        state = UsbSessionState()
        try:
            while True:
                try:
                    frame = decode_frame(rx_stream)
                except UsbFrameError as exc:
                    if exc.code == "stream_eof":
                        break
                    err_pkt = self._error_frame(0, exc.code, exc.message)
                    try:
                        write_all(tx_stream, err_pkt)
                    except UsbFrameError:
                        pass
                    break
                resp_pkt = self.handle_frame(frame, state)
                write_all(tx_stream, resp_pkt)
        finally:
            if state.device is not None:
                state.device = None
                self._notify_auth(None)
