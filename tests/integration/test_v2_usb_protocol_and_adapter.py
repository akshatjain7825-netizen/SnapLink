"""Integration & unit tests for Milestone 8: SLU2 USB framed protocol, shared adapter, and AOA probe."""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image

from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.usb_adapter import UsbSessionAdapter, UsbSessionState
from windows.app.network.usb_aoa_host import probe_direct_usb_capability
from windows.app.network.usb_protocol import (
    MSG_ERROR,
    MSG_HELLO,
    MSG_HELLO_ACK,
    MSG_PING,
    MSG_PONG,
    MSG_SEND_IMAGE,
    MSG_SEND_TEXT,
    MSG_TRANSFER_ACK,
    USB_HEADER_STRUCT,
    UsbFrameError,
    decode_frame,
    encode_frame,
)
from windows.app.security.device_store import DeviceStore
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


class _ShortReadStream:
    """Simulates a fragmented USB bulk endpoint returning 1–3 bytes per read()."""

    def __init__(self, data: bytes, max_chunk: int = 3) -> None:
        self._data = data
        self._pos = 0
        self._max_chunk = max_chunk

    def read(self, n: int = -1) -> bytes:
        if self._pos >= len(self._data):
            return b""
        take = self._max_chunk if n < 0 else min(n, self._max_chunk)
        out = self._data[self._pos : self._pos + take]
        self._pos += len(out)
        return out


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (99, 102, 241)).save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_slu2_framing_handles_short_reads_and_rejects_corrupt_or_bad_frames() -> None:
    pkt = encode_frame(
        MSG_SEND_TEXT,
        seq_id=7,
        meta={"transfer_id": "usb-1", "kind": "text"},
        payload="Hello AOA — café".encode("utf-8"),
    )
    frame = decode_frame(_ShortReadStream(pkt, max_chunk=2))
    assert frame.msg_type == MSG_SEND_TEXT
    assert frame.seq_id == 7
    assert frame.meta["transfer_id"] == "usb-1"
    assert frame.payload.decode("utf-8") == "Hello AOA — café"

    # Bad magic
    bad_magic = b"NOPE" + pkt[4:]
    try:
        decode_frame(io.BytesIO(bad_magic))
        raise AssertionError("Expected invalid_magic")
    except UsbFrameError as exc:
        assert exc.code == "invalid_magic"

    # Unsupported version
    bad_ver = b"SLU2" + bytes([99]) + pkt[5:]
    try:
        decode_frame(io.BytesIO(bad_ver))
        raise AssertionError("Expected unsupported_version")
    except UsbFrameError as exc:
        assert exc.code == "unsupported_version"

    # Oversized payload length header rejected before allocating RAM
    huge_hdr = USB_HEADER_STRUCT.pack(b"SLU2", 2, MSG_SEND_IMAGE, 0, 1, 0, 50 * 1024 * 1024, 0)
    try:
        decode_frame(io.BytesIO(huge_hdr))
        raise AssertionError("Expected payload_too_large")
    except UsbFrameError as exc:
        assert exc.code == "payload_too_large"

    # Corrupt payload triggers CRC32 mismatch
    corrupted = pkt[:-1] + bytes([pkt[-1] ^ 0xFF])
    try:
        decode_frame(io.BytesIO(corrupted))
        raise AssertionError("Expected crc_mismatch")
    except UsbFrameError as exc:
        assert exc.code == "crc_mismatch"


def test_usb_session_adapter_auth_transfer_idempotency_and_revocation(tmp_path: Path) -> None:
    db_path = tmp_path / "snaplink.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"u" * 32)
    reg = TransferRegistry(db_path=db_path)
    copied_images: list[bytes] = []
    copied_typed: list[tuple[int, object]] = []
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(
            writer=copied_images.append,
            typed_writer=lambda fmt, val: copied_typed.append((fmt, val)),
        ),
        transfer_registry=reg,
    )
    adapter = UsbSessionAdapter(coordinator=coord, device_store=store)
    dev_rec, raw_cred = store.create_device("Pixel USB", client_ip="10.0.0.2")

    try:
        # Unauthenticated data frame rejected before touching storage/clipboard
        state = UsbSessionState()
        img_bytes = _jpeg_bytes()
        unauth_pkt = encode_frame(
            MSG_SEND_IMAGE,
            seq_id=1,
            meta={"transfer_id": "u-1"},
            payload=img_bytes,
        )
        unauth_resp = decode_frame(io.BytesIO(adapter.handle_frame(decode_frame(io.BytesIO(unauth_pkt)), state)))
        assert unauth_resp.msg_type == MSG_ERROR
        assert unauth_resp.meta["error_code"] == "unauthenticated"
        assert copied_images == []

        # Wrong credential rejected
        bad_hello = decode_frame(
            io.BytesIO(encode_frame(MSG_HELLO, seq_id=2, meta={"credential": f"{dev_rec.device_id}.wrong"}))
        )
        bad_hello_resp = decode_frame(io.BytesIO(adapter.handle_frame(bad_hello, state)))
        assert bad_hello_resp.msg_type == MSG_ERROR
        assert bad_hello_resp.meta["error_code"] == "unauthorized_or_revoked"

        # Valid stream: PING -> HELLO -> SEND_IMAGE -> duplicate SEND_IMAGE -> SEND_TEXT -> disconnect EOF
        tx_stream = io.BytesIO()
        stream_bytes = b"".join(
            [
                encode_frame(MSG_PING, seq_id=3),
                encode_frame(MSG_HELLO, seq_id=4, meta={"credential": raw_cred}),
                encode_frame(
                    MSG_SEND_IMAGE,
                    seq_id=5,
                    meta={"transfer_id": "usb-img-1", "filename": "cable.jpg"},
                    payload=img_bytes,
                ),
                encode_frame(
                    MSG_SEND_IMAGE,
                    seq_id=6,
                    meta={"transfer_id": "usb-img-1", "filename": "cable.jpg"},
                    payload=img_bytes,
                ),
                encode_frame(
                    MSG_SEND_TEXT,
                    seq_id=7,
                    meta={"transfer_id": "usb-txt-1", "kind": "text", "copy_to_clipboard": True},
                    payload="USB Non-TCP Text".encode("utf-8"),
                ),
            ]
        )
        adapter.serve_stream(_ShortReadStream(stream_bytes, max_chunk=64), tx_stream)
        tx_stream.seek(0)

        r_ping = decode_frame(tx_stream)
        r_hello = decode_frame(tx_stream)
        r_img1 = decode_frame(tx_stream)
        r_img2 = decode_frame(tx_stream)
        r_txt = decode_frame(tx_stream)

        assert r_ping.msg_type == MSG_PONG
        assert r_hello.msg_type == MSG_HELLO_ACK
        assert r_hello.meta["device_id"] == dev_rec.device_id
        assert r_img1.msg_type == MSG_TRANSFER_ACK
        assert r_img1.meta["status"] == "success"
        assert r_img1.meta["deduplicated"] is False
        assert Path(str(r_img1.meta["saved_path"])).read_bytes() == img_bytes
        assert r_img2.meta["deduplicated"] is True
        assert r_txt.msg_type == MSG_TRANSFER_ACK
        assert r_txt.meta["status"] == "success"
        assert copied_typed[-1] == (13, "USB Non-TCP Text")

        # Revoking the paired device rejects subsequent USB frames even on an open session
        assert store.revoke_device(dev_rec.device_id) is True
        rev_frame = decode_frame(
            io.BytesIO(encode_frame(MSG_SEND_TEXT, seq_id=8, meta={"transfer_id": "usb-txt-2"}, payload=b"denied"))
        )
        rev_resp = decode_frame(io.BytesIO(adapter.handle_frame(rev_frame, UsbSessionState(device=dev_rec))))
        assert rev_resp.msg_type == MSG_ERROR
        assert rev_resp.meta["error_code"] == "unauthorized_or_revoked"
    finally:
        store.close()
        reg.close()


def test_direct_usb_probe_reports_honestly_when_tooling_missing() -> None:
    status = probe_direct_usb_capability()
    if not status.pyusb_installed:
        assert status.available is False
        assert status.status == "blocked_missing_tooling"
