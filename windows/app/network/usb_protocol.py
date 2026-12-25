"""Framed binary protocol (SLU2) for direct USB / non-TCP transport with CRC32 and bounded memory."""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from typing import BinaryIO

USB_FRAME_MAGIC = b"SLU2"
USB_PROTOCOL_VERSION = 2
USB_HEADER_STRUCT = struct.Struct(">4sBBHIIII")  # 24 bytes
MAX_USB_META_BYTES = 64 * 1024  # 64 KiB JSON header limit
MAX_USB_PAYLOAD_BYTES = 2 * 1024 * 1024  # 2 MiB max frame payload

MSG_HELLO = 0x01
MSG_HELLO_ACK = 0x02
MSG_PING = 0x03
MSG_PONG = 0x04
MSG_SEND_IMAGE = 0x10
MSG_SEND_FILE_CHUNK = 0x11
MSG_SEND_TEXT = 0x12
MSG_TRANSFER_ACK = 0x13
MSG_CANCEL = 0x14
MSG_UPLOAD_INIT = 0x15
MSG_UPLOAD_ACK = 0x16
MSG_UPLOAD_COMMIT = 0x17
MSG_UPLOAD_STATUS = 0x18
MSG_ERROR = 0x7F

DEFAULT_USB_CHUNK_BYTES = 512 * 1024  # 512 KiB safe streaming chunk (well under 2 MiB frame limit)


class UsbFrameError(RuntimeError):
    """Raised when a USB frame violates framing, version, bounds, or CRC integrity."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class UsbFrame:
    """Decoded binary SLU2 transport frame."""

    msg_type: int
    flags: int
    seq_id: int
    meta: dict[str, object]
    payload: bytes


def read_exact(stream: BinaryIO, length: int) -> bytes:
    """Read exactly `length` bytes handling short reads cleanly; raise UsbFrameError on EOF."""
    if length == 0:
        return b""
    chunks: list[bytes] = []
    remaining = length
    while remaining > 0:
        piece = stream.read(remaining)
        if not piece:
            raise UsbFrameError("stream_eof", f"Unexpected end of USB stream ({remaining} bytes short).")
        chunks.append(piece)
        remaining -= len(piece)
    return b"".join(chunks)


def write_all(stream: BinaryIO, data: bytes) -> None:
    """Write all bytes handling partial writes cleanly."""
    view = memoryview(data)
    written = 0
    while written < len(data):
        n = stream.write(view[written:])
        if n is None:
            # Some BufferedIO/BytesIO implementations may return int; guard None defensively
            written = len(data)
            break
        if n <= 0:
            raise UsbFrameError("stream_write_failed", "USB stream write returned 0 bytes.")
        written += n
    if hasattr(stream, "flush"):
        stream.flush()


def encode_frame(
    msg_type: int,
    *,
    seq_id: int = 0,
    flags: int = 0,
    meta: dict[str, object] | None = None,
    payload: bytes = b"",
) -> bytes:
    """Encode an SLU2 framed message with CRC32 checksum."""
    meta_bytes = json.dumps(meta or {}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(meta_bytes) > MAX_USB_META_BYTES:
        raise UsbFrameError("meta_too_large", "Frame metadata exceeds 64 KiB limit.")
    if len(payload) > MAX_USB_PAYLOAD_BYTES:
        raise UsbFrameError("payload_too_large", "Frame payload exceeds 2 MiB limit.")

    body = meta_bytes + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    header = USB_HEADER_STRUCT.pack(
        USB_FRAME_MAGIC,
        USB_PROTOCOL_VERSION,
        msg_type & 0xFF,
        flags & 0xFFFF,
        seq_id & 0xFFFFFFFF,
        len(meta_bytes),
        len(payload),
        crc,
    )
    return header + body


def decode_frame(stream: BinaryIO) -> UsbFrame:
    """Read and validate one complete SLU2 frame from a reliable byte stream."""
    header_bytes = read_exact(stream, USB_HEADER_STRUCT.size)
    magic, version, msg_type, flags, seq_id, meta_len, payload_len, expected_crc = USB_HEADER_STRUCT.unpack(
        header_bytes
    )

    if magic != USB_FRAME_MAGIC:
        raise UsbFrameError("invalid_magic", "Malformed USB frame magic header.")
    if version != USB_PROTOCOL_VERSION:
        raise UsbFrameError("unsupported_version", f"Unsupported USB protocol version {version}.")
    if meta_len > MAX_USB_META_BYTES:
        raise UsbFrameError("meta_too_large", f"Frame metadata length {meta_len} exceeds limit.")
    if payload_len > MAX_USB_PAYLOAD_BYTES:
        raise UsbFrameError("payload_too_large", f"Frame payload length {payload_len} exceeds limit.")

    body = read_exact(stream, meta_len + payload_len)
    actual_crc = zlib.crc32(body) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise UsbFrameError("crc_mismatch", "USB frame CRC32 integrity check failed.")

    meta_bytes = body[:meta_len]
    payload = body[meta_len:]
    if meta_bytes:
        try:
            parsed_meta = json.loads(meta_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UsbFrameError("invalid_metadata_json", f"Corrupt frame metadata JSON: {exc}") from exc
        if not isinstance(parsed_meta, dict):
            raise UsbFrameError("invalid_metadata_json", "Frame metadata must be a JSON object.")
    else:
        parsed_meta = {}

    return UsbFrame(
        msg_type=msg_type,
        flags=flags,
        seq_id=seq_id,
        meta=parsed_meta,
        payload=payload,
    )
