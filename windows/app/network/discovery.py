"""Local IPv4 network interface discovery for Wi-Fi, hotspot, and USB tethering."""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Iterable, Mapping

import psutil

from shared.protocol.constants import DEFAULT_PORT

_VIRTUAL_ADAPTER_PATTERN = re.compile(
    r"(?:^|[\s\-_().])("
    r"loopback|tap|tun|vpn|ovpn|wireguard|tailscale|zerotier|"
    r"vmware|virtualbox|vbox|hyper-v|vethernet|wsl|docker|bluetooth"
    r")(?:$|[\s\-_().0-9])",
    re.IGNORECASE,
)

_USB_TETHER_TOKENS = ("remote ndis", "rndis", "ncm", "usb", "tether", "android")
_WIFI_TOKENS = ("wi-fi", "wifi", "wlan", "wireless")


@dataclass(frozen=True, slots=True)
class NetworkEndpoint:
    """Represents a reachable local IPv4 interface for SnapLink connections."""

    interface_name: str
    ip_address: str
    netmask: str | None
    category: str
    priority: int

    def url(self, port: int = DEFAULT_PORT, scheme: str = "http") -> str:
        """Return the base URL for this endpoint."""
        return f"{scheme}://{self.ip_address}:{port}"


def is_virtual_or_ignored_interface(interface_name: str) -> bool:
    """Return True if the adapter name matches known virtual, VPN, or Bluetooth adapters."""
    return bool(_VIRTUAL_ADAPTER_PATTERN.search(interface_name.strip()))


def is_usable_ipv4(ip_address: str) -> bool:
    """Return True for valid non-loopback, non-link-local IPv4 addresses."""
    try:
        parsed = ipaddress.IPv4Address(ip_address)
    except ipaddress.AddressValueError:
        return False

    if parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_unspecified:
        return False
    return True


def classify_interface(interface_name: str) -> tuple[str, int]:
    """Classify an adapter and return (category, sort_priority)."""
    normalized = interface_name.strip().lower()
    if any(token in normalized for token in _USB_TETHER_TOKENS):
        return ("usb_tethering", 10)
    if any(token in normalized for token in _WIFI_TOKENS):
        return ("wifi", 20)
    if "ethernet" in normalized:
        return ("ethernet", 30)
    return ("other", 40)


def filter_interfaces(
    addresses_by_iface: Mapping[str, Iterable[tuple[str, str | None]]],
    up_by_iface: Mapping[str, bool],
    include_virtual: bool = False,
) -> list[NetworkEndpoint]:
    """Filter raw interface address mappings into prioritized NetworkEndpoint entries."""
    endpoints: list[NetworkEndpoint] = []
    seen_ips: set[str] = set()

    for iface_name, addr_entries in addresses_by_iface.items():
        if not up_by_iface.get(iface_name, False):
            continue
        if not include_virtual and is_virtual_or_ignored_interface(iface_name):
            continue

        category, priority = classify_interface(iface_name)
        for ip_addr, netmask in addr_entries:
            if not is_usable_ipv4(ip_addr) or ip_addr in seen_ips:
                continue
            seen_ips.add(ip_addr)
            endpoints.append(
                NetworkEndpoint(
                    interface_name=iface_name,
                    ip_address=ip_addr,
                    netmask=netmask,
                    category=category,
                    priority=priority,
                )
            )

    endpoints.sort(key=lambda item: (item.priority, item.interface_name.lower(), item.ip_address))
    return endpoints


def discover_local_endpoints(include_virtual: bool = False) -> list[NetworkEndpoint]:
    """Discover active local IPv4 network endpoints on the current Windows host."""
    raw_addrs = psutil.net_if_addrs()
    raw_stats = psutil.net_if_stats()

    addresses_by_iface: dict[str, list[tuple[str, str | None]]] = {}
    for iface_name, snic_list in raw_addrs.items():
        ipv4_list = [
            (snic.address, snic.netmask)
            for snic in snic_list
            if snic.family == socket.AF_INET
        ]
        if ipv4_list:
            addresses_by_iface[iface_name] = ipv4_list

    up_by_iface = {iface_name: bool(stat.isup) for iface_name, stat in raw_stats.items()}
    return filter_interfaces(addresses_by_iface, up_by_iface, include_virtual=include_virtual)
