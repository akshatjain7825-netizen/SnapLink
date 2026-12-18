"""CLI runner for the SnapLink Milestone 1/2 local receiver."""

from __future__ import annotations

import argparse
import socket
from pathlib import Path

import uvicorn

from shared.protocol.constants import APP_NAME, DEFAULT_PORT, PROTOCOL_VERSION
from windows.app.network.discovery import discover_local_endpoints
from windows.app.network.server import create_app
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService, default_received_folder


def _print_banner(host: str, port: int, destination_dir: Path) -> None:
    endpoints = discover_local_endpoints()
    hostname = socket.gethostname()

    print(f"=== {APP_NAME} Local Receiver (Protocol v{PROTOCOL_VERSION}) ===")
    print(f"Listening on:    {host}:{port}")
    print(f"Save Folder:     {destination_dir}")
    print(f"Localhost:       http://127.0.0.1:{port}/")
    print(f"mDNS (if OK):    http://{hostname}.local:{port}/")

    if endpoints:
        print("\nActive Network Interfaces (open one of these on your Android phone):")
        for ep in endpoints:
            print(f"  - [{ep.category}] {ep.interface_name}: {ep.url(port)}/")
    else:
        print("\nNo active non-virtual IPv4 interfaces detected (check Wi-Fi/Hotspot/USB Tethering).")

    print(
        "\nNote: If your phone cannot reach the URL, Windows Defender Firewall may be "
        f"blocking TCP port {port} on a Public network profile (common for hotspots & USB tethering)."
    )
    print("Press Ctrl+C to stop.\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run SnapLink local receiver (Milestone 2 CLI).")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Bind port (default: {DEFAULT_PORT})")
    parser.add_argument(
        "--dest",
        type=Path,
        default=default_received_folder(),
        help="Destination folder for received photographs",
    )
    args = parser.parse_args(argv)

    storage = StorageService(destination_dir=args.dest)
    coordinator = TransferCoordinator(storage_service=storage)
    _print_banner(args.host, args.port, storage.destination_dir)
    app = create_app(coordinator=coordinator)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
