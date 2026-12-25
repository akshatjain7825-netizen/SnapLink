"""Integration & unit tests for Milestone 8: SLU2 USB framed protocol, shared adapter, and AOA probe."""

from __future__ import annotations

import hashlib
import io
import struct
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.usb_adapter import UsbSessionAdapter, UsbSessionState
from windows.app.network.usb_aoa_host import (
    AOA_CONTROL_GET_PROTOCOL,
    AOA_CONTROL_SEND_STRING,
    AOA_CONTROL_START,
    CTRL_IN_VENDOR_DEVICE,
    CTRL_OUT_VENDOR_DEVICE,
    SNAPLINK_AOA_DESCRIPTION,
    SNAPLINK_AOA_MANUFACTURER,
    SNAPLINK_AOA_MODEL,
    SNAPLINK_AOA_VERSION,
    AoaHostError,
    UsbAoaHost,
    UsbBulkStream,
    UsbHostState,
    find_aoa_bulk_endpoints,
    is_usbdk_installed,
    load_libusb_backend,
    negotiate_aoa_switch,
    probe_direct_usb_capability,
    wait_for_aoa_device,
)
from windows.app.network.usb_protocol import (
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
    else:
        backend, source = load_libusb_backend()
        assert backend is not None
        assert "libusb" in source
        assert status.libusb_backend_ready is True


class _FakeControlDevice:
    def __init__(self, proto_bytes: bytes = b"\x02\x00", error: Exception | None = None) -> None:
        self.calls: list[tuple[int, int, int, int, object]] = []
        self._proto_bytes = proto_bytes
        self._error = error

    def ctrl_transfer(self, bm_req_type: int, b_req: int, w_val: int, w_idx: int, data_or_len: object, timeout: int = 0):
        self.calls.append((bm_req_type, b_req, w_val, w_idx, data_or_len))
        if self._error is not None:
            raise self._error
        if b_req == AOA_CONTROL_GET_PROTOCOL:
            return self._proto_bytes
        return len(data_or_len) if isinstance(data_or_len, (bytes, bytearray)) else 0


class _FakeEndpoint:
    def __init__(self, addr: int, attr: int = 0x02, mps: int = 512) -> None:
        self.bEndpointAddress = addr
        self.bmAttributes = attr
        self.wMaxPacketSize = mps


class _FakeInterface:
    def __init__(self, num: int, cls: int, sub: int, proto: int, eps: list[_FakeEndpoint]) -> None:
        self.bInterfaceNumber = num
        self.bAlternateSetting = 0
        self.bInterfaceClass = cls
        self.bInterfaceSubClass = sub
        self.bInterfaceProtocol = proto
        self._eps = eps

    def __iter__(self):
        return iter(self._eps)


def test_aoa_negotiation_sends_exact_control_sequence_and_handles_errors() -> None:
    dev = _FakeControlDevice(proto_bytes=struct.pack("<H", 2))
    proto = negotiate_aoa_switch(dev)
    assert proto == 2
    assert dev.calls == [
        (CTRL_IN_VENDOR_DEVICE, AOA_CONTROL_GET_PROTOCOL, 0, 0, 2),
        (CTRL_OUT_VENDOR_DEVICE, AOA_CONTROL_SEND_STRING, 0, 0, SNAPLINK_AOA_MANUFACTURER.encode("utf-8") + b"\x00"),
        (CTRL_OUT_VENDOR_DEVICE, AOA_CONTROL_SEND_STRING, 0, 1, SNAPLINK_AOA_MODEL.encode("utf-8") + b"\x00"),
        (CTRL_OUT_VENDOR_DEVICE, AOA_CONTROL_SEND_STRING, 0, 2, SNAPLINK_AOA_DESCRIPTION.encode("utf-8") + b"\x00"),
        (CTRL_OUT_VENDOR_DEVICE, AOA_CONTROL_SEND_STRING, 0, 3, SNAPLINK_AOA_VERSION.encode("utf-8") + b"\x00"),
        (CTRL_OUT_VENDOR_DEVICE, AOA_CONTROL_START, 0, 0, b""),
    ]

    # Unsupported version 0 rejected before sending strings
    zero_dev = _FakeControlDevice(proto_bytes=struct.pack("<H", 0))
    try:
        negotiate_aoa_switch(zero_dev)
        raise AssertionError("Expected aoa_unsupported")
    except AoaHostError as exc:
        assert exc.code == "aoa_unsupported"
    assert len(zero_dev.calls) == 1

    # Windows non-WinUSB LIBUSB_ERROR_NOT_FOUND (-5) mapped cleanly
    class _NotFoundUsbError(Exception):
        backend_error_code = -5

    blocked_dev = _FakeControlDevice(error=_NotFoundUsbError("Entity not found"))
    try:
        negotiate_aoa_switch(blocked_dev)
        raise AssertionError("Expected driver_not_winusb")
    except AoaHostError as exc:
        assert exc.code == "driver_not_winusb"


def test_find_aoa_bulk_endpoints_prefers_accessory_over_adb_interface() -> None:
    adb_if = _FakeInterface(0, 0xFF, 0x42, 0x01, [_FakeEndpoint(0x81), _FakeEndpoint(0x01)])
    aoa_if = _FakeInterface(1, 0xFF, 0xFF, 0x00, [_FakeEndpoint(0x82), _FakeEndpoint(0x02)])
    fake_composite_dev = [[adb_if, aoa_if]]

    intf_num, ep_in, ep_out = find_aoa_bulk_endpoints(fake_composite_dev)
    assert intf_num == 1
    assert ep_in.bEndpointAddress == 0x82
    assert ep_out.bEndpointAddress == 0x02


def test_usb_bulk_stream_retries_timeouts_buffers_short_reads_and_serves_slu2(tmp_path: Path) -> None:
    class _FakeBulkTimeout(Exception):
        backend_error_code = -7

    class _FakeDisconnect(Exception):
        backend_error_code = -4

    class _FakeEpIn:
        def __init__(self, events: list[object]) -> None:
            self._events = list(events)

        def read(self, _size: int, timeout: int = 0) -> bytes:
            if not self._events:
                raise _FakeDisconnect("No such device")
            item = self._events.pop(0)
            if isinstance(item, Exception):
                raise item
            return item  # type: ignore[return-value]

    class _FakeEpOut:
        def __init__(self) -> None:
            self.written = bytearray()

        def write(self, data: bytes | bytearray, timeout: int = 0) -> int:
            self.written.extend(data)
            return len(data)

    db_path = tmp_path / "bulk.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"b" * 32)
    reg = TransferRegistry(db_path=db_path)
    copied_typed: list[tuple[int, object]] = []
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(typed_writer=lambda fmt, val: copied_typed.append((fmt, val))),
        transfer_registry=reg,
    )
    adapter = UsbSessionAdapter(coordinator=coord, device_store=store)
    _, raw_cred = store.create_device("Xiaomi USB", client_ip="127.0.0.1")

    try:
        hello_pkt = encode_frame(MSG_HELLO, seq_id=1, meta={"credential": raw_cred})
        txt_pkt = encode_frame(
            MSG_SEND_TEXT,
            seq_id=2,
            meta={"transfer_id": "bulk-txt-1", "kind": "text", "copy_to_clipboard": True},
            payload=b"AOA Bulk OK",
        )
        ep_in = _FakeEpIn([_FakeBulkTimeout("idle"), hello_pkt[:7], hello_pkt[7:], _FakeBulkTimeout("idle"), txt_pkt])
        ep_out = _FakeEpOut()
        stream = UsbBulkStream(ep_in, ep_out, stop_event=threading.Event())
        adapter.serve_stream(stream, stream)

        resp_buf = io.BytesIO(bytes(ep_out.written))
        r1 = decode_frame(resp_buf)
        r2 = decode_frame(resp_buf)
        assert r1.msg_type == MSG_HELLO_ACK
        assert r2.msg_type == MSG_TRANSFER_ACK
        assert r2.meta["status"] == "success"
        assert copied_typed[-1] == (13, "AOA Bulk OK")
    finally:
        store.close()
        reg.close()


def test_wait_for_aoa_device_polls_until_reenumerated(monkeypatch) -> None:
    import usb.core  # type: ignore[import-not-found]

    calls = 0
    aoa_dev = SimpleNamespace(idVendor=0x18D1, idProduct=0x2D00)

    def _fake_find(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return [] if calls < 3 else [aoa_dev]

    monkeypatch.setattr(usb.core, "find", _fake_find)
    now = [0.0]

    def _sleep(dt: float) -> None:
        now[0] += dt

    found = wait_for_aoa_device(
        timeout_s=2.0,
        poll_interval_s=0.1,
        backend=object(),
        sleep_fn=_sleep,
        clock_fn=lambda: now[0],
    )
    assert found is aoa_dev
    assert calls == 3


@pytest.mark.parametrize("size_mb", [1, 5, 25, 100])
def test_slu2_chunked_streaming_file_transfers_and_integrity(tmp_path: Path, size_mb: int) -> None:
    """Verify original-quality chunked SLU2 streaming transfers at 1, 5, 25, and 100 MB."""
    total_size = size_mb * 1024 * 1024
    chunk_size = 1024 * 1024  # 1 MiB chunks — safely under 2 MiB SLU2 frame limit
    block_pattern = (bytes(range(256)) * 4096)  # 1 MiB deterministic pattern

    # Stream-compute expected SHA-256 without buffering 100 MB in RAM
    hasher = hashlib.sha256()
    for _ in range(size_mb):
        hasher.update(block_pattern)
    expected_sha256 = hasher.hexdigest()

    db_path = tmp_path / f"stream_{size_mb}mb.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"s" * 32)
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(typed_writer=lambda _f, _v: None),
        transfer_registry=reg,
        max_file_bytes=256 * 1024 * 1024,
    )
    adapter = UsbSessionAdapter(coordinator=coord, device_store=store)
    _, raw_cred = store.create_device("Xiaomi Stream", client_ip="usb-aoa")
    state = UsbSessionState()

    try:
        # Authenticate
        r_hello = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(io.BytesIO(encode_frame(MSG_HELLO, seq_id=1, meta={"credential": raw_cred}))),
                    state,
                )
            )
        )
        assert r_hello.msg_type == MSG_HELLO_ACK
        assert r_hello.meta["chunked_uploads"] is True

        # Init chunked session
        init_pkt = encode_frame(
            MSG_UPLOAD_INIT,
            seq_id=2,
            meta={
                "transfer_id": f"chunked-{size_mb}mb",
                "filename": f"sample_{size_mb}mb.bin",
                "mime_type": "application/octet-stream",
                "total_size": total_size,
                "sha256": expected_sha256,
                "kind": "file",
                "chunk_size": chunk_size,
            },
        )
        r_init = decode_frame(io.BytesIO(adapter.handle_frame(decode_frame(io.BytesIO(init_pkt)), state)))
        assert r_init.msg_type == MSG_UPLOAD_ACK
        assert r_init.meta["status"] == "active"
        session_id = str(r_init.meta["session_id"])

        # Stream chunks one frame at a time
        offset = 0
        seq = 3
        for _ in range(size_mb):
            chunk_pkt = encode_frame(
                MSG_SEND_FILE_CHUNK,
                seq_id=seq,
                meta={"session_id": session_id, "offset": offset},
                payload=block_pattern,
            )
            r_chunk = decode_frame(io.BytesIO(adapter.handle_frame(decode_frame(io.BytesIO(chunk_pkt)), state)))
            assert r_chunk.msg_type == MSG_UPLOAD_ACK
            offset += len(block_pattern)
            assert r_chunk.meta["acknowledged_offset"] == offset
            seq += 1

        # Commit and verify bit-for-bit integrity via SHA-256
        commit_pkt = encode_frame(MSG_UPLOAD_COMMIT, seq_id=seq, meta={"session_id": session_id})
        r_commit = decode_frame(io.BytesIO(adapter.handle_frame(decode_frame(io.BytesIO(commit_pkt)), state)))
        assert r_commit.msg_type == MSG_TRANSFER_ACK
        assert r_commit.meta["status"] == "success"
        assert r_commit.meta["file_size"] == total_size
        assert r_commit.meta["sha256"] == expected_sha256
        saved_path = Path(str(r_commit.meta["saved_path"]))
        assert saved_path.stat().st_size == total_size
    finally:
        store.close()
        reg.close()


def test_slu2_chunked_resume_status_and_cancel(tmp_path: Path) -> None:
    db_path = tmp_path / "resume.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"r" * 32)
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(typed_writer=lambda _f, _v: None),
        transfer_registry=reg,
    )
    adapter = UsbSessionAdapter(coordinator=coord, device_store=store)
    _, raw_cred = store.create_device("Resume Phone", client_ip="usb-aoa")
    state = UsbSessionState()

    try:
        adapter.handle_frame(
            decode_frame(io.BytesIO(encode_frame(MSG_HELLO, seq_id=1, meta={"credential": raw_cred}))),
            state,
        )
        part1 = b"A" * 65536
        part2 = b"B" * 65536
        total = len(part1) + len(part2)
        expected_sha = hashlib.sha256(part1 + part2).hexdigest()

        # Init & send first chunk
        r_init = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(
                        io.BytesIO(
                            encode_frame(
                                MSG_UPLOAD_INIT,
                                seq_id=2,
                                meta={
                                    "transfer_id": "resume-1",
                                    "filename": "photo.bin",
                                    "total_size": total,
                                    "sha256": expected_sha,
                                    "kind": "file",
                                    "chunk_size": 65536,
                                },
                            )
                        )
                    ),
                    state,
                )
            )
        )
        sid = str(r_init.meta["session_id"])
        adapter.handle_frame(
            decode_frame(
                io.BytesIO(
                    encode_frame(MSG_SEND_FILE_CHUNK, seq_id=3, meta={"session_id": sid, "offset": 0}, payload=part1)
                )
            ),
            state,
        )

        # Out-of-order chunk rejected with expected_offset
        r_ooo = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(
                        io.BytesIO(
                            encode_frame(
                                MSG_SEND_FILE_CHUNK,
                                seq_id=4,
                                meta={"session_id": sid, "offset": 12345},
                                payload=part2,
                            )
                        )
                    ),
                    state,
                )
            )
        )
        assert r_ooo.msg_type == MSG_ERROR
        assert r_ooo.meta["expected_offset"] == len(part1)

        # Status reports exact acknowledged offset
        r_stat = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(io.BytesIO(encode_frame(MSG_UPLOAD_STATUS, seq_id=5, meta={"session_id": sid}))),
                    state,
                )
            )
        )
        assert r_stat.msg_type == MSG_UPLOAD_ACK
        assert r_stat.meta["acknowledged_offset"] == len(part1)

        # Cancel cleans staging file cleanly
        r_cancel = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(io.BytesIO(encode_frame(MSG_CANCEL, seq_id=6, meta={"session_id": sid}))),
                    state,
                )
            )
        )
        assert r_cancel.msg_type == MSG_TRANSFER_ACK
        assert r_cancel.meta["status"] == "canceled"

        # Original-quality image transfer preserves bytes bit-for-bit over chunked SLU2
        raw_img = _jpeg_bytes()
        img_sha = hashlib.sha256(raw_img).hexdigest()
        r_img_init = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(
                        io.BytesIO(
                            encode_frame(
                                MSG_UPLOAD_INIT,
                                seq_id=7,
                                meta={
                                    "transfer_id": "orig-img-1",
                                    "filename": "original.jpg",
                                    "mime_type": "image/jpeg",
                                    "total_size": len(raw_img),
                                    "sha256": img_sha,
                                    "kind": "image",
                                    "chunk_size": 65536,
                                },
                            )
                        )
                    ),
                    state,
                )
            )
        )
        img_sid = str(r_img_init.meta["session_id"])
        adapter.handle_frame(
            decode_frame(
                io.BytesIO(
                    encode_frame(
                        MSG_SEND_FILE_CHUNK,
                        seq_id=8,
                        meta={"session_id": img_sid, "offset": 0, "chunk_sha256": img_sha},
                        payload=raw_img,
                    )
                )
            ),
            state,
        )
        r_img_done = decode_frame(
            io.BytesIO(
                adapter.handle_frame(
                    decode_frame(io.BytesIO(encode_frame(MSG_UPLOAD_COMMIT, seq_id=9, meta={"session_id": img_sid}))),
                    state,
                )
            )
        )
        assert r_img_done.msg_type == MSG_TRANSFER_ACK
        assert r_img_done.meta["status"] == "success"
        assert Path(str(r_img_done.meta["saved_path"])).read_bytes() == raw_img
    finally:
        store.close()
        reg.close()


def test_usbdk_backend_mode_reports_honestly_when_not_installed(tmp_path: Path) -> None:
    if not is_usbdk_installed():
        backend, source = load_libusb_backend(backend_mode="usbdk")
        assert backend is None
        assert source == "usbdk_not_installed"
        cap = probe_direct_usb_capability(backend_mode="usbdk")
        assert cap.available is False
        assert cap.status == "blocked_missing_tooling"
        assert cap.usbdk_detected is False

    # Host state tracking works cleanly even without hardware
    states: list[UsbHostState] = []
    db_path = tmp_path / "host_state.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"h" * 32)
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=ClipboardService(typed_writer=lambda _f, _v: None),
        transfer_registry=reg,
    )
    adapter = UsbSessionAdapter(coordinator=coord, device_store=store)
    host = UsbAoaHost(adapter=adapter, backend_mode="usbdk", on_state_changed=states.append)
    try:
        assert host.state.status == "disabled"
        host.set_authenticated_device("Xiaomi 14 Civi (dev1)")
        assert host.state.status == "authenticated"
        assert host.state.authenticated_device == "Xiaomi 14 Civi (dev1)"
        host.set_authenticated_device(None)
        assert host.state.authenticated_device is None
        assert len(states) >= 2
    finally:
        host.stop()
        store.close()
        reg.close()
