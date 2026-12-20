"""Zero-dependency stdlib mDNS / DNS-SD responder advertising SnapLink on local networks."""

from __future__ import annotations

import logging
import socket
import struct
import threading
import uuid
from dataclasses import dataclass

from shared.protocol.constants import APP_NAME, PROTOCOL_V2_VERSION, SUPPORTED_PROTOCOL_VERSIONS

logger = logging.getLogger("snaplink.mdns")

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
SERVICE_TYPE = "_snaplink._tcp.local."
DNS_SD_META = "_services._dns-sd._udp.local."


@dataclass(frozen=True, slots=True)
class MdnsServiceInfo:
    """Public, non-secret local receiver advertisement payload."""

    instance_id: str
    service_name: str
    hostname: str
    port: int
    ipv4_address: str
    is_https: bool

    @property
    def fqdn_instance(self) -> str:
        safe_name = self.service_name.replace(".", "-")
        return f"{safe_name}.{SERVICE_TYPE}"

    @property
    def fqdn_host(self) -> str:
        safe_host = self.hostname.split(".")[0].strip() or "snaplink-pc"
        return f"{safe_host}.local."


def encode_dns_name(name: str) -> bytes:
    """Encode a dot-separated DNS domain name into length-prefixed labels."""
    cleaned = name.strip(".")
    if not cleaned:
        return b"\x00"
    out = bytearray()
    for label in cleaned.split("."):
        encoded = label.encode("utf-8")[:63]
        out.append(len(encoded))
        out.extend(encoded)
    out.append(0)
    return bytes(out)


def _read_dns_name(packet: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    orig_offset = offset
    seen_offsets: set[int] = set()

    while offset < len(packet):
        if offset in seen_offsets:
            break
        seen_offsets.add(offset)
        length = packet[offset]
        if length == 0:
            offset += 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                break
            ptr = ((length & 0x3F) << 8) | packet[offset + 1]
            if not jumped:
                orig_offset = offset + 2
            offset = ptr
            jumped = True
            continue
        offset += 1
        labels.append(packet[offset : offset + length].decode("utf-8", errors="ignore"))
        offset += length

    return ".".join(labels) + (". "[:-1] if labels else ""), (orig_offset if jumped else offset)


def extract_dns_questions(packet: bytes) -> list[tuple[str, int]]:
    """Parse question (qname, qtype) pairs from a DNS/mDNS UDP datagram."""
    if len(packet) < 12:
        return []
    flags, qdcount = struct.unpack("!HH", packet[2:6])
    # Only process queries (QR bit == 0)
    if (flags & 0x8000) != 0 or qdcount == 0 or qdcount > 32:
        return []

    questions: list[tuple[str, int]] = []
    offset = 12
    for _ in range(qdcount):
        if offset >= len(packet):
            break
        qname, offset = _read_dns_name(packet, offset)
        if offset + 4 > len(packet):
            break
        qtype, _qclass = struct.unpack("!HH", packet[offset : offset + 4])
        offset += 4
        if qname:
            questions.append((qname.lower(), qtype))
    return questions


def _rr(name: str, rtype: int, rdata: bytes, ttl: int = 120, cache_flush: bool = False) -> bytes:
    rclass = 0x8001 if cache_flush else 0x0001
    return encode_dns_name(name) + struct.pack("!HHIH", rtype, rclass, ttl, len(rdata)) + rdata


def build_dns_sd_response_packet(info: MdnsServiceInfo, *, ttl: int = 120) -> bytes:
    """Build an mDNS response packet containing PTR, SRV, TXT, and A records (no secrets)."""
    txt_entries = [
        f"id={info.instance_id}",
        f"name={info.hostname}",
        f"port={info.port}",
        f"https={'1' if info.is_https else '0'}",
        f"api={PROTOCOL_V2_VERSION}",
        f"versions={','.join(SUPPORTED_PROTOCOL_VERSIONS)}",
    ]
    txt_rdata = b"".join(bytes([len(s.encode("utf-8"))]) + s.encode("utf-8") for s in txt_entries)
    srv_rdata = struct.pack("!HHH", 0, 0, info.port) + encode_dns_name(info.fqdn_host)

    try:
        ip_rdata = socket.inet_aton(info.ipv4_address)
    except OSError:
        ip_rdata = socket.inet_aton("127.0.0.1")

    answers = [
        _rr(DNS_SD_META, 12, encode_dns_name(SERVICE_TYPE), ttl=ttl),  # PTR
        _rr(SERVICE_TYPE, 12, encode_dns_name(info.fqdn_instance), ttl=ttl),  # PTR
        _rr(info.fqdn_instance, 33, srv_rdata, ttl=ttl, cache_flush=True),  # SRV
        _rr(info.fqdn_instance, 16, txt_rdata, ttl=ttl, cache_flush=True),  # TXT
        _rr(info.fqdn_host, 1, ip_rdata, ttl=ttl, cache_flush=True),  # A
    ]
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, len(answers), 0, 0)
    return header + b"".join(answers)


class MdnsAdvertiser:
    """Background UDP mDNS responder advertising SnapLink availability on LAN interfaces."""

    def __init__(self, instance_id: str | None = None) -> None:
        self.instance_id = instance_id or uuid.uuid4().hex[:12]
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self._info: MdnsServiceInfo | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, *, port: int, ipv4_address: str, is_https: bool, hostname: str | None = None) -> bool:
        host = (hostname or socket.gethostname()).strip() or "snaplink-pc"
        svc_name = f"{APP_NAME}-{host}"
        info = MdnsServiceInfo(
            instance_id=self.instance_id,
            service_name=svc_name,
            hostname=host,
            port=port,
            ipv4_address=ipv4_address,
            is_https=is_https,
        )
        self.stop()

        sock: socket.socket | None = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", MDNS_PORT))
            mreq = struct.pack("4s4s", socket.inet_aton(MDNS_GROUP), socket.inet_aton("0.0.0.0"))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.settimeout(0.5)
        except OSError as exc:
            logger.info("mDNS advertiser unavailable on this adapter/session: %s", exc)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            return False

        with self._lock:
            self._info = info
            self._sock = sock
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._serve_loop, name="snaplink-mdns", daemon=True)
            self._thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            sock = self._sock
            info = self._info
            self._stop_event.set()

        if sock is not None and info is not None:
            try:
                goodbye = build_dns_sd_response_packet(info, ttl=0)
                sock.sendto(goodbye, (MDNS_GROUP, MDNS_PORT))
            except OSError:
                pass
        if thread is not None:
            thread.join(timeout=1.5)
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        with self._lock:
            self._thread = None
            self._sock = None

    def _serve_loop(self) -> None:
        sock = self._sock
        info = self._info
        if sock is None or info is None:
            return

        # Send unsolicited announcement at startup
        try:
            pkt = build_dns_sd_response_packet(info, ttl=120)
            sock.sendto(pkt, (MDNS_GROUP, MDNS_PORT))
        except OSError:
            pass

        watched_names = {
            SERVICE_TYPE,
            DNS_SD_META,
            info.fqdn_instance.lower(),
            info.fqdn_host.lower(),
        }
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            questions = extract_dns_questions(data)
            if any(qname in watched_names for qname, _qtype in questions):
                try:
                    resp = build_dns_sd_response_packet(info, ttl=120)
                    sock.sendto(resp, (MDNS_GROUP, MDNS_PORT))
                except OSError:
                    pass
