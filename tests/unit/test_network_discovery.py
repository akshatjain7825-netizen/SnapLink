"""Unit tests for local IPv4 network interface discovery and filtering."""

from windows.app.network.discovery import (
    classify_interface,
    discover_local_endpoints,
    filter_interfaces,
    is_usable_ipv4,
    is_virtual_or_ignored_interface,
)


def test_is_usable_ipv4_filters_special_addresses() -> None:
    assert is_usable_ipv4("192.168.1.42") is True
    assert is_usable_ipv4("10.35.183.35") is True
    assert is_usable_ipv4("172.20.10.2") is True

    assert is_usable_ipv4("127.0.0.1") is False
    assert is_usable_ipv4("169.254.12.34") is False
    assert is_usable_ipv4("0.0.0.0") is False
    assert is_usable_ipv4("224.0.0.1") is False
    assert is_usable_ipv4("not-an-ip") is False


def test_virtual_and_vpn_interfaces_are_ignored() -> None:
    assert is_virtual_or_ignored_interface("x-ovpn-tap") is True
    assert is_virtual_or_ignored_interface("vEthernet (WSL)") is True
    assert is_virtual_or_ignored_interface("VMware Network Adapter VMnet8") is True
    assert is_virtual_or_ignored_interface("Bluetooth Network Connection") is True

    assert is_virtual_or_ignored_interface("Wi-Fi") is False
    assert is_virtual_or_ignored_interface("Remote NDIS based Internet Sharing Device") is False
    assert is_virtual_or_ignored_interface("Ethernet 2") is False


def test_classify_interface_prioritizes_usb_tethering_then_wifi_then_ethernet() -> None:
    assert classify_interface("Remote NDIS USB Device")[0] == "usb_tethering"
    assert classify_interface("Wi-Fi")[0] == "wifi"
    assert classify_interface("Ethernet")[0] == "ethernet"
    assert (
        classify_interface("Remote NDIS USB Device")[1]
        < classify_interface("Wi-Fi")[1]
        < classify_interface("Ethernet")[1]
    )


def test_filter_interfaces_orders_and_filters_down_or_virtual_adapters() -> None:
    addresses = {
        "Wi-Fi": [("10.35.183.35", "255.255.255.0")],
        "Remote NDIS based Internet Sharing Device": [("192.168.42.129", "255.255.255.0")],
        "x-ovpn-tap": [("10.8.0.2", "255.255.255.0")],
        "Ethernet": [("192.168.1.50", "255.255.255.0")],
        "Loopback Pseudo-Interface 1": [("127.0.0.1", "255.0.0.0")],
        "Disconnected Wi-Fi": [("192.168.0.99", "255.255.255.0")],
    }
    up_map = {
        "Wi-Fi": True,
        "Remote NDIS based Internet Sharing Device": True,
        "x-ovpn-tap": True,
        "Ethernet": True,
        "Loopback Pseudo-Interface 1": True,
        "Disconnected Wi-Fi": False,
    }

    endpoints = filter_interfaces(addresses, up_map)
    assert [ep.ip_address for ep in endpoints] == [
        "192.168.42.129",
        "10.35.183.35",
        "192.168.1.50",
    ]
    assert [ep.category for ep in endpoints] == ["usb_tethering", "wifi", "ethernet"]
    assert endpoints[0].url(5050) == "http://192.168.42.129:5050"


def test_discover_local_endpoints_smoke() -> None:
    endpoints = discover_local_endpoints()
    assert isinstance(endpoints, list)
    for ep in endpoints:
        assert is_usable_ipv4(ep.ip_address)
