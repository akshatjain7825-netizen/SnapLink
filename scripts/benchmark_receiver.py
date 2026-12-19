"""Reproducible localhost HTTPS transfer latency benchmark for SnapLink."""

from __future__ import annotations

import argparse
import io
import os
import random
import socket
import ssl
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from PIL import Image

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _generate_realistic_jpeg(width: int, height: int, seed: int) -> bytes:
    """Create a noisy high-detail JPEG representative of real camera entropy."""
    rng = random.Random(seed)
    raw_rgb = rng.randbytes(width * height * 3)
    img = Image.frombytes("RGB", (width, height), raw_rgb)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def run_benchmark(use_real_clipboard: bool) -> None:
    with tempfile.TemporaryDirectory(prefix="snaplink_bench_") as tmp_str:
        tmp = Path(tmp_str)
        cert_mgr = CertManager(tmp / "certs")
        bundle = cert_mgr.ensure_server_cert(ip_addresses=["127.0.0.1"])
        ssl_ctx = ssl.create_default_context(cafile=str(bundle.ca_cert_path))

        store = DeviceStore(db_path=tmp / "bench.db", hmac_key=os.urandom(32))
        pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
        clipboard = ClipboardService() if use_real_clipboard else ClipboardService(writer=lambda _b: None)
        coordinator = TransferCoordinator(
            storage_service=StorageService(tmp / "received"),
            clipboard_service=clipboard,
            max_upload_bytes=40 * 1024 * 1024,
        )

        port = _find_free_port()
        manager = ReceiverServerManager(
            app_factory=lambda: create_app(
                coordinator=coordinator,
                pairing_coordinator=pairing,
                cert_manager=cert_mgr,
                require_auth=True,
                is_https=True,
            )
        )
        ok, msg = manager.start(
            "127.0.0.1",
            port,
            ssl_certfile=str(bundle.server_cert_path),
            ssl_keyfile=str(bundle.server_key_path),
        )
        if not ok:
            raise RuntimeError(msg)

        base_url = f"https://127.0.0.1:{port}"
        cases = [
            ("Small (640x480)", 640, 480),
            ("Medium (1280x960)", 1280, 960),
            ("Large (1920x1440)", 1920, 1440),
            ("XL (2800x2100)", 2800, 2100),
        ]

        try:
            with httpx.Client(base_url=base_url, verify=ssl_ctx, timeout=30.0) as client:
                info, _u, _qr = pairing.issue_pairing_session(base_url)
                pair_resp = client.post(
                    "/api/v1/pair/complete",
                    headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                    json={"token": info.token, "device_name": "BenchmarkClient"},
                )
                pair_resp.raise_for_status()

                print(f"Benchmark mode: {'REAL Windows CF_DIB clipboard' if use_real_clipboard else 'No-op clipboard writer'}")
                print("| Case | Actual Bytes | End-to-End (ms) | Validate (ms) | Save (ms) | Clipboard (ms) |")
                print("| :--- | ---: | ---: | ---: | ---: | ---: |")

                for idx, (label, w, h) in enumerate(cases):
                    payload = _generate_realistic_jpeg(w, h, seed=100 + idx)
                    t0 = time.perf_counter()
                    resp = client.post(
                        "/api/v1/transfers",
                        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
                        data={"protocol_version": PROTOCOL_VERSION, "transfer_id": f"bench-{idx}"},
                        files={"file": (f"bench_{idx}.jpg", payload, "image/jpeg")},
                    )
                    e2e_ms = (time.perf_counter() - t0) * 1000.0
                    resp.raise_for_status()
                    timing = resp.json()["server_timing_ms"]
                    size_mb = len(payload) / (1024 * 1024)
                    print(
                        f"| {label} | {size_mb:.2f} MB | {e2e_ms:.1f} | "
                        f"{timing['validate_ms']:.1f} | {timing['save_ms']:.1f} | {timing['clipboard_ms']:.1f} |"
                    )
        finally:
            manager.stop()
            store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark SnapLink HTTPS transfer pipeline.")
    parser.add_argument("--real-clipboard", action="store_true", help="Write to live Windows CF_DIB clipboard")
    args = parser.parse_args()
    run_benchmark(use_real_clipboard=args.real_clipboard)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
