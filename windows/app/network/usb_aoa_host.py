"""Android Open Accessory (AOA 2.0) Windows USB host, probe, negotiation, and bulk transport."""

from __future__ import annotations

import logging
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from windows.app.network.usb_adapter import UsbSessionAdapter
from windows.app.network.usb_protocol import UsbFrameError

logger = logging.getLogger("snaplink.usb_aoa_host")

# Standard Android Open Accessory 2.0 control requests & Google AOA USB IDs
GOOGLE_AOA_VENDOR_ID = 0x18D1
GOOGLE_AOA_ACCESSORY_PRODUCT_IDS = frozenset({0x2D00, 0x2D01, 0x2D04, 0x2D05})
GOOGLE_AOA_PRODUCT_IDS = frozenset({0x2D00, 0x2D01, 0x2D02, 0x2D03, 0x2D04, 0x2D05})

AOA_CONTROL_GET_PROTOCOL = 51
AOA_CONTROL_SEND_STRING = 52
AOA_CONTROL_START = 53

CTRL_IN_VENDOR_DEVICE = 0xC0
CTRL_OUT_VENDOR_DEVICE = 0x40

AOA_STRING_MANUFACTURER = 0
AOA_STRING_MODEL = 1
AOA_STRING_DESCRIPTION = 2
AOA_STRING_VERSION = 3
AOA_STRING_URI = 4
AOA_STRING_SERIAL = 5

SNAPLINK_AOA_MANUFACTURER = "SnapLink"
SNAPLINK_AOA_MODEL = "SnapLinkBridge"
SNAPLINK_AOA_DESCRIPTION = "SnapLink Direct USB Bridge"
SNAPLINK_AOA_VERSION = "2.0"

# Known Android handset USB vendor IDs used only as diagnostic hints (never binds drivers).
KNOWN_ANDROID_VENDOR_IDS: dict[int, str] = {
    0x04E8: "Samsung",
    0x18D1: "Google",
    0x22B8: "Motorola",
    0x2717: "Xiaomi",
    0x2A70: "OnePlus",
    0x2D95: "Vivo",
    0x22D9: "OPPO/Realme",
    0x12D1: "Huawei",
    0x0FCE: "Sony",
    0x1004: "LG",
    0x0BB4: "HTC",
    0x0B05: "ASUS",
    0x1782: "Spreadtrum/Unisoc",
    0x0E8D: "MediaTek",
    0x05C6: "Qualcomm",
    0x339B: "Honor",
    0x2B4C: "Nothing",
}

# libusb error codes returned via USBError.backend_error_code
_LIBUSB_ERROR_IO = -1
_LIBUSB_ERROR_NO_DEVICE = -4
_LIBUSB_ERROR_NOT_FOUND = -5
_LIBUSB_ERROR_TIMEOUT = -7
_LIBUSB_ERROR_PIPE = -9
_LIBUSB_OPTION_USE_USBDK = 1

_ERRNO_TIMEOUT_VALUES = frozenset({110, 10060})
_ERRNO_DISCONNECT_VALUES = frozenset({19, 5, 1167})


@dataclass(frozen=True, slots=True)
class UsbHostState:
    """Thread-safe snapshot of live Direct USB (AOA) host state for UI & diagnostics."""

    enabled: bool
    status: str  # "disabled" | "searching" | "connected" | "authenticated" | "error"
    message: str
    connected_device: str | None = None
    authenticated_device: str | None = None
    backend_mode: str = "auto"
    backend_source: str = ""
    usbdk_detected: bool = False
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class DirectUsbCapabilityStatus:
    """Honest runtime readiness status for Direct USB (AOA without TCP/IP)."""

    available: bool
    status: str  # "ready" | "blocked_missing_tooling" | "blocked_no_device"
    reason: str
    pyusb_installed: bool
    libusb_backend_ready: bool
    backend_source: str = ""
    aoa_devices: tuple[str, ...] = ()
    usbdk_detected: bool = False


@dataclass(frozen=True, slots=True)
class UsbInterfaceSummary:
    """Read-only descriptor summary for one USB interface."""

    interface_number: int
    alternate_setting: int
    interface_class: int
    interface_subclass: int
    interface_protocol: int
    endpoints: tuple[tuple[int, int, int], ...]  # (address, bmAttributes, wMaxPacketSize)


@dataclass(frozen=True, slots=True)
class UsbDeviceSummary:
    """Read-only descriptor summary for one enumerated USB device."""

    vid: int
    pid: int
    bus: int | None
    address: int | None
    device_class: int
    device_subclass: int
    device_protocol: int
    is_aoa_accessory: bool
    vendor_hint: str | None
    interfaces: tuple[UsbInterfaceSummary, ...]

    @property
    def vid_pid(self) -> str:
        return f"0x{self.vid:04X}:0x{self.pid:04X}"


class AoaHostError(RuntimeError):
    """Raised when AOA negotiation, endpoint discovery, or host transport fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _frozen_libusb_finder(candidate: str) -> str | None:
    """Locate bundled libusb-1.0.dll inside a PyInstaller frozen build."""
    if not getattr(sys, "frozen", False):
        return None
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return None
    base = Path(meipass)
    lib_name = f"{candidate}.dll" if sys.platform == "win32" and not candidate.endswith(".dll") else candidate
    for rel in (Path("libusb_package") / lib_name, Path(lib_name)):
        path = base / rel
        if path.is_file():
            return str(path)
    return None


def is_usbdk_installed() -> bool:
    """Read-only check for UsbDk runtime presence on Windows (never installs or modifies drivers)."""
    if sys.platform != "win32":
        return False
    import ctypes.util
    import os

    if ctypes.util.find_library("UsbDkHelper"):
        return True
    sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    for candidate in (
        sys_root / "System32" / "drivers" / "UsbDk.sys",
        sys_root / "System32" / "UsbDkHelper.dll",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "UsbDk Runtime Library" / "UsbDkHelper.dll",
    ):
        if candidate.is_file():
            return True
    return False


def _try_enable_usbdk(backend: Any) -> bool:
    """Call libusb_set_option(ctx, LIBUSB_OPTION_USE_USBDK) when supported by the loaded libusb DLL."""
    lib = getattr(backend, "lib", None)
    ctx = getattr(backend, "ctx", None)
    if lib is None or ctx is None:
        return False
    set_opt = getattr(lib, "libusb_set_option", None)
    if set_opt is None:
        return False
    try:
        rc = int(set_opt(ctx, _LIBUSB_OPTION_USE_USBDK))
        return rc == 0
    except Exception as exc:
        logger.debug("libusb_set_option(LIBUSB_OPTION_USE_USBDK) failed: %s", exc)
        return False


def load_libusb_backend(*, backend_mode: str = "auto") -> tuple[Any | None, str]:
    """Explicitly load a working libusb-1.0 backend (libusb-package -> PyInstaller -> system).

    backend_mode:
      - "auto": use UsbDk if installed and supported by libusb, else WinUSB/default libusb1.
      - "usbdk": require UsbDk option on the libusb backend.
      - "winusb": use standard WinUSB/libusb1 backend without UsbDk.
    """
    try:
        import usb.backend.libusb1  # type: ignore[import-not-found]
    except ImportError:
        return None, "missing_pyusb"

    mode = (backend_mode or "auto").strip().lower()
    if mode not in {"auto", "winusb", "usbdk"}:
        mode = "auto"

    backend = None
    source = "unavailable"

    # 1. Preferred: libusb-package bundled DLL (explicitly passed to PyUSB)
    try:
        import libusb_package  # type: ignore[import-not-found]

        backend = libusb_package.get_libusb1_backend()
        if backend is not None:
            lib_path = libusb_package.get_library_path()
            source = f"libusb_package ({lib_path})" if lib_path else "libusb_package"
    except ImportError:
        pass
    except Exception as exc:
        logger.debug("libusb_package backend load failed: %s", exc)

    # 2. Frozen PyInstaller bundle fallback (_MEIPASS)
    if backend is None and getattr(sys, "frozen", False):
        backend = usb.backend.libusb1.get_backend(find_library=_frozen_libusb_finder)
        if backend is not None:
            found = _frozen_libusb_finder("libusb-1.0")
            source = f"pyinstaller_bundle ({found})" if found else "pyinstaller_bundle"

    # 3. System libusb-1.0 library
    if backend is None:
        backend = usb.backend.libusb1.get_backend()
        if backend is not None:
            source = "system_libusb1"

    if backend is None:
        return None, "unavailable"

    usbdk_present = is_usbdk_installed()
    if mode == "usbdk":
        if not usbdk_present:
            return None, "usbdk_not_installed"
        if not _try_enable_usbdk(backend):
            return None, "usbdk_option_unsupported"
        source = f"{source} [UsbDk]"
    elif mode == "auto" and usbdk_present:
        if _try_enable_usbdk(backend):
            source = f"{source} [UsbDk]"
        else:
            source = f"{source} [WinUSB]"
    else:
        source = f"{source} [WinUSB]"

    return backend, source


def is_aoa_accessory_device(dev: Any) -> bool:
    """Return True if a USB device matches Google AOA bulk accessory VID/PID."""
    vid = getattr(dev, "idVendor", None)
    pid = getattr(dev, "idProduct", None)
    return vid == GOOGLE_AOA_VENDOR_ID and pid in GOOGLE_AOA_ACCESSORY_PRODUCT_IDS


def enumerate_usb_devices(backend: Any | None = None) -> list[UsbDeviceSummary]:
    """Enumerate connected USB devices without claiming interfaces or modifying drivers."""
    import usb.core  # type: ignore[import-not-found]

    active_backend = backend
    if active_backend is None:
        active_backend, _ = load_libusb_backend()
    if active_backend is None:
        raise AoaHostError("libusb_unavailable", "No working libusb-1.0 backend available.")

    summaries: list[UsbDeviceSummary] = []
    for dev in usb.core.find(find_all=True, backend=active_backend):
        interfaces: list[UsbInterfaceSummary] = []
        try:
            for cfg in dev:
                for intf in cfg:
                    eps = tuple(
                        (
                            int(ep.bEndpointAddress),
                            int(ep.bmAttributes),
                            int(ep.wMaxPacketSize),
                        )
                        for ep in intf
                    )
                    interfaces.append(
                        UsbInterfaceSummary(
                            interface_number=int(intf.bInterfaceNumber),
                            alternate_setting=int(intf.bAlternateSetting),
                            interface_class=int(intf.bInterfaceClass),
                            interface_subclass=int(intf.bInterfaceSubClass),
                            interface_protocol=int(intf.bInterfaceProtocol),
                            endpoints=eps,
                        )
                    )
        except Exception as exc:
            logger.debug("Could not inspect descriptors for 0x%04X:0x%04X: %s", dev.idVendor, dev.idProduct, exc)

        vid = int(dev.idVendor)
        pid = int(dev.idProduct)
        summaries.append(
            UsbDeviceSummary(
                vid=vid,
                pid=pid,
                bus=getattr(dev, "bus", None),
                address=getattr(dev, "address", None),
                device_class=int(getattr(dev, "bDeviceClass", 0)),
                device_subclass=int(getattr(dev, "bDeviceSubClass", 0)),
                device_protocol=int(getattr(dev, "bDeviceProtocol", 0)),
                is_aoa_accessory=(vid == GOOGLE_AOA_VENDOR_ID and pid in GOOGLE_AOA_ACCESSORY_PRODUCT_IDS),
                vendor_hint=KNOWN_ANDROID_VENDOR_IDS.get(vid),
                interfaces=tuple(interfaces),
            )
        )
    return summaries


def probe_direct_usb_capability(
    *,
    backend: Any | None = None,
    backend_mode: str = "auto",
) -> DirectUsbCapabilityStatus:
    """Report honest Direct USB AOA readiness without installing or modifying system USB drivers."""
    usbdk_detected = is_usbdk_installed()
    try:
        import usb.core  # type: ignore[import-not-found]
    except ImportError:
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_missing_tooling",
            reason=(
                "Direct USB (AOA) requires pyusb + libusb/WinUSB driver binding and the compiled Kotlin "
                "Android companion. USB Tethering over TCP/IP remains available as the working wired mode."
            ),
            pyusb_installed=False,
            libusb_backend_ready=False,
            usbdk_detected=usbdk_detected,
        )

    if backend is not None:
        active_backend = backend
        backend_source = "injected"
    else:
        active_backend, backend_source = load_libusb_backend(backend_mode=backend_mode)

    if active_backend is None:
        if backend_source == "usbdk_not_installed":
            reason = "UsbDk backend selected, but UsbDk is not installed on this Windows machine."
        elif backend_source == "usbdk_option_unsupported":
            reason = "UsbDk detected, but the loaded libusb-1.0 library rejected LIBUSB_OPTION_USE_USBDK."
        else:
            reason = (
                "libusb-1.0 backend unavailable on Windows. Ensure libusb-package is installed "
                "(or libusb-1.0.dll is bundled with SnapLink)."
            )
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_missing_tooling",
            reason=reason,
            pyusb_installed=True,
            libusb_backend_ready=False,
            backend_source=backend_source,
            usbdk_detected=usbdk_detected,
        )

    try:
        devices = list(usb.core.find(find_all=True, backend=active_backend))
    except Exception as exc:
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_missing_tooling",
            reason=f"libusb enumeration failed: {exc}",
            pyusb_installed=True,
            libusb_backend_ready=False,
            backend_source=backend_source,
            usbdk_detected=usbdk_detected,
        )

    aoa_devs = [d for d in devices if is_aoa_accessory_device(d)]
    if not aoa_devs:
        android_candidates = [
            f"0x{d.idVendor:04X}:0x{d.idProduct:04X} ({KNOWN_ANDROID_VENDOR_IDS[d.idVendor]})"
            for d in devices
            if getattr(d, "idVendor", None) in KNOWN_ANDROID_VENDOR_IDS
        ]
        if android_candidates:
            driver_hint = "UsbDk or WinUSB" if not usbdk_detected else "UsbDk"
            reason = (
                "No Android device in AOA accessory mode detected. "
                f"Candidate USB device(s) seen (not in AOA mode / may need {driver_hint} access): "
                f"{', '.join(android_candidates)}."
            )
        else:
            reason = "No Android device in AOA accessory mode detected."
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_no_device",
            reason=reason,
            pyusb_installed=True,
            libusb_backend_ready=True,
            backend_source=backend_source,
            usbdk_detected=usbdk_detected,
        )

    aoa_ids = tuple(f"0x{d.idVendor:04X}:0x{d.idProduct:04X}" for d in aoa_devs)
    return DirectUsbCapabilityStatus(
        available=True,
        status="ready",
        reason=f"Detected {len(aoa_devs)} AOA accessory endpoint(s): {', '.join(aoa_ids)}.",
        pyusb_installed=True,
        libusb_backend_ready=True,
        backend_source=backend_source,
        aoa_devices=aoa_ids,
        usbdk_detected=usbdk_detected,
    )


def query_aoa_protocol(dev: Any, *, timeout_ms: int = 1000) -> int:
    """Send AOA GET_PROTOCOL (51) vendor control request; return protocol version (1 or 2)."""
    try:
        raw = bytes(
            dev.ctrl_transfer(
                CTRL_IN_VENDOR_DEVICE,
                AOA_CONTROL_GET_PROTOCOL,
                0,
                0,
                2,
                timeout=timeout_ms,
            )
        )
    except Exception as exc:
        backend_code = getattr(exc, "backend_error_code", None)
        if backend_code == _LIBUSB_ERROR_NOT_FOUND:
            raise AoaHostError(
                "driver_not_winusb",
                "Cannot open USB device with libusb (LIBUSB_ERROR_NOT_FOUND). "
                "A WinUSB/UsbDk-compatible Windows driver binding is required for AOA negotiation.",
            ) from exc
        raise AoaHostError("aoa_get_protocol_failed", f"AOA GET_PROTOCOL failed: {exc}") from exc

    if len(raw) != 2:
        raise AoaHostError("aoa_invalid_protocol_response", f"Expected 2 bytes from GET_PROTOCOL, got {len(raw)}.")
    return struct.unpack("<H", raw)[0]


def send_aoa_strings(
    dev: Any,
    *,
    manufacturer: str = SNAPLINK_AOA_MANUFACTURER,
    model: str = SNAPLINK_AOA_MODEL,
    description: str = SNAPLINK_AOA_DESCRIPTION,
    version: str = SNAPLINK_AOA_VERSION,
    uri: str | None = None,
    serial: str | None = None,
    timeout_ms: int = 1000,
) -> None:
    """Send AOA SEND_STRING (52) identifying metadata as null-terminated UTF-8 strings."""
    entries: list[tuple[int, str]] = [
        (AOA_STRING_MANUFACTURER, manufacturer),
        (AOA_STRING_MODEL, model),
        (AOA_STRING_DESCRIPTION, description),
        (AOA_STRING_VERSION, version),
    ]
    if uri:
        entries.append((AOA_STRING_URI, uri))
    if serial:
        entries.append((AOA_STRING_SERIAL, serial))

    for index, value in entries:
        payload = value.encode("utf-8") + b"\x00"
        try:
            dev.ctrl_transfer(
                CTRL_OUT_VENDOR_DEVICE,
                AOA_CONTROL_SEND_STRING,
                0,
                index,
                payload,
                timeout=timeout_ms,
            )
        except Exception as exc:
            raise AoaHostError("aoa_send_string_failed", f"AOA SEND_STRING index {index} failed: {exc}") from exc


def start_aoa_accessory(dev: Any, *, timeout_ms: int = 1000) -> None:
    """Send AOA START (53) requesting the Android device to re-enumerate in accessory mode."""
    try:
        dev.ctrl_transfer(
            CTRL_OUT_VENDOR_DEVICE,
            AOA_CONTROL_START,
            0,
            0,
            b"",
            timeout=timeout_ms,
        )
    except Exception as exc:
        raise AoaHostError("aoa_start_failed", f"AOA START failed: {exc}") from exc


def negotiate_aoa_switch(
    dev: Any,
    *,
    manufacturer: str = SNAPLINK_AOA_MANUFACTURER,
    model: str = SNAPLINK_AOA_MODEL,
    description: str = SNAPLINK_AOA_DESCRIPTION,
    version: str = SNAPLINK_AOA_VERSION,
    timeout_ms: int = 1000,
) -> int:
    """Run full AOA negotiation (GET_PROTOCOL -> SEND_STRING -> START). Return AOA protocol version."""
    proto = query_aoa_protocol(dev, timeout_ms=timeout_ms)
    if proto < 1:
        raise AoaHostError("aoa_unsupported", f"Device reported unsupported AOA protocol version {proto}.")
    send_aoa_strings(
        dev,
        manufacturer=manufacturer,
        model=model,
        description=description,
        version=version,
        timeout_ms=timeout_ms,
    )
    start_aoa_accessory(dev, timeout_ms=timeout_ms)
    return proto


def find_aoa_devices(*, backend: Any | None = None) -> list[Any]:
    """Return attached Google AOA accessory USB devices (VID 0x18D1, PID 0x2D00/0x2D01/0x2D04/0x2D05)."""
    import usb.core  # type: ignore[import-not-found]

    active_backend = backend
    if active_backend is None:
        active_backend, _ = load_libusb_backend()
    if active_backend is None:
        return []
    return [d for d in usb.core.find(find_all=True, backend=active_backend) if is_aoa_accessory_device(d)]


def wait_for_aoa_device(
    *,
    timeout_s: float = 8.0,
    poll_interval_s: float = 0.25,
    backend: Any | None = None,
    stop_event: threading.Event | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Any | None:
    """Poll until an Android device re-enumerates in AOA accessory mode or timeout/stop fires."""
    deadline = clock_fn() + max(0.0, timeout_s)
    while True:
        if stop_event is not None and stop_event.is_set():
            return None
        found = find_aoa_devices(backend=backend)
        if found:
            return found[0]
        if clock_fn() >= deadline:
            return None
        sleep_fn(poll_interval_s)


def _is_bulk_endpoint(ep: Any) -> bool:
    return (int(ep.bmAttributes) & 0x03) == 0x02


def _is_in_endpoint(ep: Any) -> bool:
    return (int(ep.bEndpointAddress) & 0x80) != 0


def find_aoa_bulk_endpoints(dev: Any) -> tuple[int, Any, Any]:
    """Locate the AOA accessory interface number and its (bulk_in, bulk_out) endpoints.

    Prefers the vendor-specific AOA interface (class 0xFF, subclass 0xFF, protocol 0x00)
    so ADB (0xFF/0x42/0x01) is never accidentally claimed on composite 0x18D1:0x2D01 devices.
    """
    candidates: list[tuple[int, int, Any, Any]] = []
    for cfg in dev:
        for intf in cfg:
            ep_in = None
            ep_out = None
            for ep in intf:
                if not _is_bulk_endpoint(ep):
                    continue
                if _is_in_endpoint(ep) and ep_in is None:
                    ep_in = ep
                elif not _is_in_endpoint(ep) and ep_out is None:
                    ep_out = ep
            if ep_in is not None and ep_out is not None:
                cls = int(getattr(intf, "bInterfaceClass", 0))
                sub = int(getattr(intf, "bInterfaceSubClass", 0))
                proto = int(getattr(intf, "bInterfaceProtocol", 0))
                # Score 0 = exact AOA accessory interface; 1 = vendor-specific non-ADB; 2 = fallback
                if cls == 0xFF and sub == 0xFF and proto == 0x00:
                    rank = 0
                elif cls == 0xFF and not (sub == 0x42 and proto == 0x01):
                    rank = 1
                else:
                    rank = 2
                candidates.append((rank, int(intf.bInterfaceNumber), ep_in, ep_out))

    if not candidates:
        raise AoaHostError("aoa_endpoints_missing", "No bulk IN/OUT endpoint pair found on AOA accessory device.")
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, intf_num, ep_in, ep_out = candidates[0]
    return intf_num, ep_in, ep_out


def _is_usb_timeout(exc: Exception) -> bool:
    name = type(exc).__name__
    if name == "USBTimeoutError":
        return True
    if getattr(exc, "backend_error_code", None) == _LIBUSB_ERROR_TIMEOUT:
        return True
    if getattr(exc, "errno", None) in _ERRNO_TIMEOUT_VALUES:
        return True
    return False


def _is_usb_disconnect(exc: Exception) -> bool:
    if getattr(exc, "backend_error_code", None) in {
        _LIBUSB_ERROR_NO_DEVICE,
        _LIBUSB_ERROR_NOT_FOUND,
        _LIBUSB_ERROR_IO,
        _LIBUSB_ERROR_PIPE,
    }:
        return True
    if getattr(exc, "errno", None) in _ERRNO_DISCONNECT_VALUES:
        return True
    return False


class UsbBulkStream:
    """Bidirectional byte stream wrapping PyUSB bulk IN/OUT endpoints for SLU2 framing."""

    def __init__(
        self,
        ep_in: Any,
        ep_out: Any,
        *,
        read_timeout_ms: int = 1000,
        write_timeout_ms: int = 5000,
        read_chunk_size: int = 16384,
        stop_event: threading.Event | None = None,
    ) -> None:
        self._ep_in = ep_in
        self._ep_out = ep_out
        self._read_timeout_ms = read_timeout_ms
        self._write_timeout_ms = write_timeout_ms
        self._read_chunk_size = max(512, read_chunk_size)
        self._stop_event = stop_event
        self._rx_buf = bytearray()
        self._closed = False

    def read(self, size: int = -1) -> bytes:
        """Read up to `size` bytes; wait cleanly across idle USB timeouts until stop/disconnect."""
        if self._closed or size == 0:
            return b""

        if not self._rx_buf:
            while not self._closed:
                if self._stop_event is not None and self._stop_event.is_set():
                    return b""
                read_len = self._read_chunk_size if size < 0 else max(size, self._read_chunk_size)
                try:
                    data = self._ep_in.read(read_len, timeout=self._read_timeout_ms)
                except Exception as exc:
                    if _is_usb_timeout(exc):
                        continue
                    if _is_usb_disconnect(exc):
                        logger.info("USB bulk IN disconnected: %s", exc)
                        self._closed = True
                        return b""
                    raise UsbFrameError("usb_read_failed", f"USB bulk read failed: {exc}") from exc
                if data:
                    self._rx_buf.extend(data)
                    break

        if not self._rx_buf:
            return b""

        if size < 0 or size >= len(self._rx_buf):
            out = bytes(self._rx_buf)
            self._rx_buf.clear()
            return out
        out = bytes(self._rx_buf[:size])
        del self._rx_buf[:size]
        return out

    def write(self, data: bytes | memoryview) -> int:
        """Write bytes to bulk OUT endpoint; raise UsbFrameError on fatal USB errors."""
        if self._closed:
            raise UsbFrameError("stream_closed", "USB bulk stream is closed.")
        payload = bytes(data) if not isinstance(data, (bytes, bytearray)) else data
        if not payload:
            return 0
        try:
            written = self._ep_out.write(payload, timeout=self._write_timeout_ms)
        except Exception as exc:
            if _is_usb_disconnect(exc):
                self._closed = True
                raise UsbFrameError("device_disconnected", f"USB bulk OUT disconnected: {exc}") from exc
            raise UsbFrameError("usb_write_failed", f"USB bulk write failed: {exc}") from exc
        return int(written)

    def flush(self) -> None:
        """No-op for raw USB bulk endpoints (writes dispatch synchronously)."""

    def close(self) -> None:
        self._closed = True
        self._rx_buf.clear()


class UsbAoaHost:
    """Manages AOA discovery, optional mode switching, bulk session handling, and reconnection."""

    def __init__(
        self,
        adapter: UsbSessionAdapter,
        *,
        backend: Any | None = None,
        backend_mode: str = "auto",
        candidate_vid_pids: Iterable[tuple[int, int]] | None = None,
        read_timeout_ms: int = 1000,
        write_timeout_ms: int = 5000,
        reconnect_delay_s: float = 0.5,
        on_status: Callable[[str], None] | None = None,
        on_state_changed: Callable[[UsbHostState], None] | None = None,
    ) -> None:
        self._adapter = adapter
        self._backend = backend
        self._backend_mode = backend_mode
        self._backend_source = "injected" if backend is not None else ""
        self._candidate_vid_pids = tuple(candidate_vid_pids) if candidate_vid_pids else None
        self._read_timeout_ms = read_timeout_ms
        self._write_timeout_ms = write_timeout_ms
        self._reconnect_delay_s = reconnect_delay_s
        self._on_status = on_status
        self._on_state_changed = on_state_changed
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._state = UsbHostState(
            enabled=False,
            status="disabled",
            message="Direct USB host disabled.",
            backend_mode=backend_mode,
            usbdk_detected=is_usbdk_installed(),
        )

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def state(self) -> UsbHostState:
        with self._state_lock:
            return self._state

    @property
    def backend_mode(self) -> str:
        with self._state_lock:
            return self._backend_mode

    def set_backend_mode(self, mode: str) -> None:
        cleaned = (mode or "auto").strip().lower()
        if cleaned not in {"auto", "winusb", "usbdk"}:
            cleaned = "auto"
        with self._state_lock:
            if cleaned != self._backend_mode:
                self._backend_mode = cleaned
                self._backend = None
                self._backend_source = ""

    def set_authenticated_device(self, device_label: str | None) -> None:
        """Called by UsbSessionAdapter auth hook when HELLO succeeds or session ends."""
        with self._state_lock:
            cur = self._state
            if device_label:
                next_state = UsbHostState(
                    enabled=cur.enabled,
                    status="authenticated",
                    message=f"Authenticated: {device_label}",
                    connected_device=cur.connected_device,
                    authenticated_device=device_label,
                    backend_mode=cur.backend_mode,
                    backend_source=cur.backend_source,
                    usbdk_detected=cur.usbdk_detected,
                    last_error=None,
                )
            else:
                next_status = "connected" if cur.connected_device else ("searching" if cur.enabled else "disabled")
                next_msg = (
                    f"Connected ({cur.connected_device}), waiting for HELLO authentication..."
                    if cur.connected_device
                    else cur.message
                )
                next_state = UsbHostState(
                    enabled=cur.enabled,
                    status=next_status,
                    message=next_msg,
                    connected_device=cur.connected_device,
                    authenticated_device=None,
                    backend_mode=cur.backend_mode,
                    backend_source=cur.backend_source,
                    usbdk_detected=cur.usbdk_detected,
                    last_error=cur.last_error,
                )
            self._state = next_state
        self._notify_state(next_state)

    def _update_state(
        self,
        *,
        enabled: bool | None = None,
        status: str,
        message: str,
        connected_device: str | None = None,
        authenticated_device: str | None = None,
        last_error: str | None = None,
    ) -> None:
        with self._state_lock:
            cur = self._state
            next_state = UsbHostState(
                enabled=cur.enabled if enabled is None else enabled,
                status=status,
                message=message,
                connected_device=connected_device,
                authenticated_device=authenticated_device,
                backend_mode=self._backend_mode,
                backend_source=self._backend_source,
                usbdk_detected=is_usbdk_installed(),
                last_error=last_error,
            )
            self._state = next_state
        self._notify_state(next_state)
        self._emit_status(message)

    def _notify_state(self, state: UsbHostState) -> None:
        if self._on_state_changed is not None:
            try:
                self._on_state_changed(state)
            except Exception:
                logger.exception("USB state callback raised an exception")

    def _emit_status(self, message: str) -> None:
        logger.info("%s", message)
        if self._on_status is not None:
            try:
                self._on_status(message)
            except Exception:
                logger.exception("USB status callback raised an exception")

    def _get_backend(self) -> Any:
        if self._backend is None:
            backend, source = load_libusb_backend(backend_mode=self._backend_mode)
            self._backend_source = source
            if backend is None:
                raise AoaHostError("libusb_unavailable", f"libusb backend unavailable ({source}).")
            self._backend = backend
            logger.info("Loaded USB backend: %s", source)
        return self._backend

    def _try_switch_candidates(self, backend: Any) -> Any | None:
        import usb.core  # type: ignore[import-not-found]

        devices = list(usb.core.find(find_all=True, backend=backend))
        for dev in devices:
            if is_aoa_accessory_device(dev):
                return dev
            vid = int(dev.idVendor)
            pid = int(dev.idProduct)
            if self._candidate_vid_pids is not None:
                if (vid, pid) not in self._candidate_vid_pids:
                    continue
            elif vid not in KNOWN_ANDROID_VENDOR_IDS:
                continue
            try:
                proto = negotiate_aoa_switch(dev)
                self._update_state(
                    enabled=True,
                    status="searching",
                    message=f"Sent AOA v{proto} switch to 0x{vid:04X}:0x{pid:04X}; waiting for accessory re-enumeration...",
                )
                return wait_for_aoa_device(backend=backend, stop_event=self._stop_event)
            except AoaHostError as exc:
                self._update_state(
                    enabled=True,
                    status="searching",
                    message=f"AOA switch skipped for 0x{vid:04X}:0x{pid:04X}: {exc.message}",
                    last_error=exc.message,
                )
        return None

    def serve_device_once(self, dev: Any) -> None:
        """Configure, claim the AOA bulk interface, serve SLU2 frames until disconnect, and release."""
        import usb.util  # type: ignore[import-not-found]

        try:
            dev.set_configuration()
        except Exception as exc:
            # Windows/WinUSB may already have the single configuration active.
            logger.debug("set_configuration skipped/ignored: %s", exc)

        intf_num, ep_in, ep_out = find_aoa_bulk_endpoints(dev)
        usb.util.claim_interface(dev, intf_num)
        dev_label = (
            f"0x{dev.idVendor:04X}:0x{dev.idProduct:04X} IF{intf_num} "
            f"(IN=0x{ep_in.bEndpointAddress:02X}, OUT=0x{ep_out.bEndpointAddress:02X})"
        )
        stream = UsbBulkStream(
            ep_in,
            ep_out,
            read_timeout_ms=self._read_timeout_ms,
            write_timeout_ms=self._write_timeout_ms,
            stop_event=self._stop_event,
        )
        self._update_state(
            enabled=True,
            status="connected",
            message=f"AOA accessory connected ({dev_label}); awaiting HELLO auth...",
            connected_device=dev_label,
        )
        try:
            self._adapter.serve_stream(stream, stream)
        finally:
            stream.close()
            try:
                usb.util.release_interface(dev, intf_num)
            except Exception:
                pass
            try:
                usb.util.dispose_resources(dev)
            except Exception:
                pass
            self._update_state(
                enabled=not self._stop_event.is_set(),
                status="searching" if not self._stop_event.is_set() else "disabled",
                message="AOA accessory disconnected; watching for reconnection..."
                if not self._stop_event.is_set()
                else "Direct USB host stopped.",
            )

    def run_forever(self, *, attempt_switch: bool = False) -> None:
        """Continuously watch for AOA accessories (and optionally negotiate switching) until stopped."""
        try:
            backend = self._get_backend()
        except AoaHostError as exc:
            self._update_state(
                enabled=True,
                status="error",
                message=exc.message,
                last_error=exc.message,
            )
            return

        self._update_state(
            enabled=True,
            status="searching",
            message=f"Watching for AOA USB accessory ({self._backend_source})...",
        )
        last_reported_err: str | None = None
        while not self._stop_event.is_set():
            try:
                aoa_devs = find_aoa_devices(backend=backend)
                dev = aoa_devs[0] if aoa_devs else None
                if dev is None and attempt_switch:
                    dev = self._try_switch_candidates(backend)
                if dev is None:
                    self._stop_event.wait(self._reconnect_delay_s)
                    continue
                last_reported_err = None
                self.serve_device_once(dev)
            except Exception as exc:
                err_msg = str(exc)
                if err_msg != last_reported_err:
                    last_reported_err = err_msg
                    self._update_state(
                        enabled=True,
                        status="error",
                        message=f"AOA host error: {err_msg}",
                        last_error=err_msg,
                    )
                self._stop_event.wait(self._reconnect_delay_s)

    def start_background(self, *, attempt_switch: bool = False) -> None:
        """Start the AOA host loop on a daemon thread without raising into the Qt/server loop."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._update_state(
            enabled=True,
            status="searching",
            message="Starting Direct USB (AOA) host...",
        )
        self._thread = threading.Thread(
            target=self.run_forever,
            kwargs={"attempt_switch": attempt_switch},
            name="snaplink-usb-aoa-host",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the background AOA host loop to stop and wait briefly for clean exit."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
        self._update_state(
            enabled=False,
            status="disabled",
            message="Direct USB host disabled.",
        )


def _main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="SnapLink Direct USB (AOA 2.0) diagnostic host.")
    parser.add_argument("--probe", action="store_true", help="Print Direct USB capability status JSON.")
    parser.add_argument("--list", action="store_true", help="List connected USB devices (read-only).")
    parser.add_argument(
        "--backend",
        choices=("auto", "winusb", "usbdk"),
        default="auto",
        help="libusb backend preference (read-only diagnostic; never installs drivers).",
    )
    args = parser.parse_args(argv)

    if args.list:
        backend, source = load_libusb_backend(backend_mode=args.backend)
        print(f"Backend: {source} (UsbDk installed: {is_usbdk_installed()})")
        if backend is None:
            return 1
        for dev in enumerate_usb_devices(backend=backend):
            tag = " [AOA]" if dev.is_aoa_accessory else (f" [{dev.vendor_hint}]" if dev.vendor_hint else "")
            print(f"  {dev.vid_pid} bus={dev.bus} addr={dev.address}{tag}")
            for intf in dev.interfaces:
                eps = ", ".join(f"0x{addr:02X}(attr=0x{attr:02X},mps={mps})" for addr, attr, mps in intf.endpoints)
                print(
                    f"    IF {intf.interface_number} alt={intf.alternate_setting} "
                    f"cls=0x{intf.interface_class:02X} sub=0x{intf.interface_subclass:02X} "
                    f"proto=0x{intf.interface_protocol:02X} [{eps}]"
                )
        return 0

    status = probe_direct_usb_capability(backend_mode=args.backend)
    print(
        json.dumps(
            {
                "available": status.available,
                "status": status.status,
                "reason": status.reason,
                "pyusb_installed": status.pyusb_installed,
                "libusb_backend_ready": status.libusb_backend_ready,
                "backend_source": status.backend_source,
                "usbdk_detected": status.usbdk_detected,
                "aoa_devices": list(status.aoa_devices),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
