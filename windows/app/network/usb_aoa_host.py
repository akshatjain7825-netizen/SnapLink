"""Android Open Accessory (AOA 2.0) Windows USB host availability probe and constants."""

from __future__ import annotations

from dataclasses import dataclass

# Standard Android Open Accessory 2.0 control requests & Google AOA USB IDs
GOOGLE_AOA_VENDOR_ID = 0x18D1
GOOGLE_AOA_PRODUCT_IDS = frozenset({0x2D00, 0x2D01, 0x2D02, 0x2D03, 0x2D04, 0x2D05})

AOA_CONTROL_GET_PROTOCOL = 51
AOA_CONTROL_SEND_STRING = 52
AOA_CONTROL_START = 53

SNAPLINK_AOA_MANUFACTURER = "SnapLink"
SNAPLINK_AOA_MODEL = "SnapLinkBridge"
SNAPLINK_AOA_DESCRIPTION = "SnapLink Direct USB Bridge"
SNAPLINK_AOA_VERSION = "2.0"


@dataclass(frozen=True, slots=True)
class DirectUsbCapabilityStatus:
    """Honest runtime readiness status for Direct USB (AOA without TCP/IP)."""

    available: bool
    status: str  # "ready" | "blocked_missing_tooling" | "blocked_no_device"
    reason: str
    pyusb_installed: bool
    libusb_backend_ready: bool


def probe_direct_usb_capability() -> DirectUsbCapabilityStatus:
    """Report honest Direct USB AOA readiness without installing or modifying system USB drivers."""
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
        )

    try:
        devices = list(usb.core.find(find_all=True))
    except Exception as exc:
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_missing_tooling",
            reason=f"libusb backend unavailable on Windows: {exc}",
            pyusb_installed=True,
            libusb_backend_ready=False,
        )

    aoa_devs = [
        d for d in devices
        if getattr(d, "idVendor", None) == GOOGLE_AOA_VENDOR_ID
        and getattr(d, "idProduct", None) in GOOGLE_AOA_PRODUCT_IDS
    ]
    if not aoa_devs:
        return DirectUsbCapabilityStatus(
            available=False,
            status="blocked_no_device",
            reason="No Android device in AOA accessory mode detected on WinUSB.",
            pyusb_installed=True,
            libusb_backend_ready=True,
        )

    return DirectUsbCapabilityStatus(
        available=True,
        status="ready",
        reason=f"Detected {len(aoa_devs)} AOA accessory endpoint(s).",
        pyusb_installed=True,
        libusb_backend_ready=True,
    )
