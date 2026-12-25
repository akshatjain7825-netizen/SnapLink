"""Shared USB transport adapter routing authenticated SLU2 frames to core SnapLink services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO

from shared.protocol.constants import (
    DIRECTION_INBOUND,
    PROTOCOL_V2_VERSION,
    PROTOCOL_VERSION,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.network.usb_protocol import (
    MSG_ERROR,
    MSG_HELLO,
    MSG_HELLO_ACK,
    MSG_PING,
    MSG_PONG,
    MSG_SEND_IMAGE,
    MSG_SEND_TEXT,
    MSG_TRANSFER_ACK,
    UsbFrame,
    UsbFrameError,
    decode_frame,
    encode_frame,
    write_all,
)
from windows.app.security.device_store import DeviceRecord, DeviceStore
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
    ) -> None:
        self.coordinator = coordinator
        self.device_store = device_store
        self.share_service = share_service or ShareService(coordinator)

    def handle_frame(self, frame: UsbFrame, state: UsbSessionState) -> bytes:
        """Process one validated SLU2 frame and return an encoded SLU2 response frame."""
        if frame.msg_type == MSG_PING:
            return encode_frame(MSG_PONG, seq_id=frame.seq_id, meta={"status": "ok"})

        if frame.msg_type == MSG_HELLO:
            cred = str(frame.meta.get("credential") or "").strip()
            device = self.device_store.verify_credential(cred, client_ip="usb-aoa", touch_last_seen=True)
            if device is None:
                state.device = None
                return encode_frame(
                    MSG_ERROR,
                    seq_id=frame.seq_id,
                    meta={"error_code": "unauthorized_or_revoked", "error_message": "Device credential invalid or revoked."},
                )
            state.device = device
            return encode_frame(
                MSG_HELLO_ACK,
                seq_id=frame.seq_id,
                meta={
                    "status": "ok",
                    "device_id": device.device_id,
                    "device_name": device.name,
                    "api_version": PROTOCOL_V2_VERSION,
                },
            )

        # Every data transfer frame requires active non-revoked session authentication
        if state.device is None:
            return encode_frame(
                MSG_ERROR,
                seq_id=frame.seq_id,
                meta={"error_code": "unauthenticated", "error_message": "Send HELLO with valid device credential first."},
            )
        # Re-verify revocation before processing any sensitive payload
        fresh_device = self.device_store.get_device(state.device.device_id)
        if fresh_device is None or fresh_device.is_revoked:
            state.device = None
            return encode_frame(
                MSG_ERROR,
                seq_id=frame.seq_id,
                meta={"error_code": "unauthorized_or_revoked", "error_message": "Device has been revoked."},
            )

        if frame.msg_type == MSG_SEND_IMAGE:
            transfer_id = str(frame.meta.get("transfer_id") or "").strip()
            if not transfer_id:
                return encode_frame(
                    MSG_ERROR,
                    seq_id=frame.seq_id,
                    meta={"error_code": "invalid_transfer_id", "error_message": "transfer_id is required."},
                )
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

        if frame.msg_type == MSG_SEND_TEXT:
            transfer_id = str(frame.meta.get("transfer_id") or "").strip()
            try:
                text = frame.payload.decode("utf-8")
            except UnicodeDecodeError:
                return encode_frame(
                    MSG_ERROR,
                    seq_id=frame.seq_id,
                    meta={"error_code": "invalid_utf8", "error_message": "Text payload must be valid UTF-8."},
                )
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
                return encode_frame(
                    MSG_ERROR,
                    seq_id=frame.seq_id,
                    meta={"error_code": exc.code, "error_message": exc.message},
                )

        return encode_frame(
            MSG_ERROR,
            seq_id=frame.seq_id,
            meta={"error_code": "unsupported_message_type", "error_message": f"Unknown msg_type {frame.msg_type}."},
        )

    def serve_stream(self, rx_stream: BinaryIO, tx_stream: BinaryIO) -> None:
        """Process frames sequentially on a reliable bidirectional USB stream until EOF or fatal error."""
        state = UsbSessionState()
        while True:
            try:
                frame = decode_frame(rx_stream)
            except UsbFrameError as exc:
                if exc.code == "stream_eof":
                    break
                err_pkt = encode_frame(
                    MSG_ERROR,
                    meta={"error_code": exc.code, "error_message": exc.message},
                )
                try:
                    write_all(tx_stream, err_pkt)
                except UsbFrameError:
                    pass
                break
            resp_pkt = self.handle_frame(frame, state)
            write_all(tx_stream, resp_pkt)
