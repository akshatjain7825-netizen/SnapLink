"""Managed background Uvicorn server lifecycle controller for the desktop UI."""

from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Callable

import uvicorn
from fastapi import FastAPI

from windows.app.network.discovery import discover_local_endpoints
from windows.app.network.mdns_advertiser import MdnsAdvertiser

logger = logging.getLogger("snaplink.server_manager")


class ReceiverServerManager:
    """Runs and cleanly stops FastAPI/Uvicorn on a background thread without blocking Qt."""

    def __init__(
        self,
        app_factory: Callable[[], FastAPI],
        on_state_changed: Callable[[str, str], None] | None = None,
        *,
        enable_mdns: bool = True,
    ) -> None:
        self._app_factory = app_factory
        self._on_state_changed = on_state_changed
        self._enable_mdns = enable_mdns
        self._mdns = MdnsAdvertiser()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._server: uvicorn.Server | None = None
        self._host: str = "0.0.0.0"
        self._port: int = 5050
        self._state: str = "stopped"

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive() and self._state == "running"

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def host(self) -> str:
        with self._lock:
            return self._host

    @property
    def port(self) -> int:
        with self._lock:
            return self._port

    def start(
        self,
        host: str,
        port: int,
        *,
        ssl_certfile: str | None = None,
        ssl_keyfile: str | None = None,
    ) -> tuple[bool, str]:
        """Start the local receiver on host:port (HTTP or HTTPS). Returns (ok, status_message)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True, f"Receiver already running on {self._host}:{self._port}"

            # Pre-flight bind check gives immediate clear error if port is occupied.
            if not self._can_bind(host, port):
                msg = f"Port {port} on {host} is already in use or cannot be bound."
                self._emit_state("error", msg)
                return False, msg

            self._host = host
            self._port = port
            app = self._app_factory()
            config = uvicorn.Config(
                app,
                host=host,
                port=port,
                log_level="warning",
                log_config=None,
                access_log=False,
                timeout_keep_alive=15,
                limit_concurrency=32,
                ssl_certfile=ssl_certfile,
                ssl_keyfile=ssl_keyfile,
            )
            server = uvicorn.Server(config)
            self._server = server
            self._state = "starting"

            thread = threading.Thread(
                target=self._run_server,
                args=(server, host, port),
                name="snaplink-uvicorn",
                daemon=True,
            )
            self._thread = thread
            thread.start()

        deadline = time.perf_counter() + 5.0
        while time.perf_counter() < deadline:
            if server.started:
                with self._lock:
                    self._state = "running"
                if self._enable_mdns and host != "127.0.0.1":
                    primary_ip = host
                    if host == "0.0.0.0":
                        eps = discover_local_endpoints()
                        primary_ip = eps[0].ip_address if eps else "127.0.0.1"
                    self._mdns.start(
                        port=port,
                        ipv4_address=primary_ip,
                        is_https=bool(ssl_certfile),
                    )
                msg = f"Listening on {host}:{port}"
                self._emit_state("running", msg)
                return True, msg
            if not thread.is_alive():
                break
            time.sleep(0.03)

        self.stop()
        msg = f"Receiver failed to start on {host}:{port}."
        self._emit_state("error", msg)
        return False, msg

    def stop(self) -> None:
        """Signal Uvicorn to shut down gracefully and wait for the background thread."""
        self._mdns.stop()
        with self._lock:
            server = self._server
            thread = self._thread

        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)
            if thread.is_alive() and server is not None:
                # Escalate graceful shutdown to force_exit on lingering keep-alive sockets
                server.force_exit = True
                thread.join(timeout=2.0)

        with self._lock:
            self._server = None
            self._thread = None
            self._state = "stopped"
        self._emit_state("stopped", "Receiver stopped")

    def restart(
        self,
        host: str,
        port: int,
        *,
        ssl_certfile: str | None = None,
        ssl_keyfile: str | None = None,
    ) -> tuple[bool, str]:
        """Stop the active receiver if running and start on the new host:port."""
        self.stop()
        return self.start(host, port, ssl_certfile=ssl_certfile, ssl_keyfile=ssl_keyfile)

    def _run_server(self, server: uvicorn.Server, host: str, port: int) -> None:
        try:
            server.run()
        except Exception as exc:
            logger.exception("Uvicorn server crashed on %s:%s: %s", host, port, exc)
            with self._lock:
                self._state = "error"
            self._emit_state("error", f"Receiver stopped unexpectedly: {exc}")

    def _emit_state(self, state: str, message: str) -> None:
        if self._on_state_changed is not None:
            try:
                self._on_state_changed(state, message)
            except Exception:
                logger.exception("State listener raised an exception")

    @staticmethod
    def _can_bind(host: str, port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return True
            except OSError:
                return False
