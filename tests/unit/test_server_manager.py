"""Unit/integration tests for ReceiverServerManager background lifecycle."""

import socket

import httpx

from windows.app.network.server import create_app
from windows.app.services.server_manager import ReceiverServerManager


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_server_manager_start_stop_and_port_conflict() -> None:
    states: list[tuple[str, str]] = []
    manager = ReceiverServerManager(
        app_factory=create_app,
        on_state_changed=lambda s, m: states.append((s, m)),
    )
    port = _find_free_port()

    ok, _msg = manager.start("127.0.0.1", port)
    assert ok is True
    assert manager.is_running is True

    resp = httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=2.0)
    assert resp.status_code == 200

    # Trying to start a second manager on the same occupied port fails gracefully
    conflict_manager = ReceiverServerManager(app_factory=create_app)
    ok_conflict, conflict_msg = conflict_manager.start("127.0.0.1", port)
    assert ok_conflict is False
    assert "already in use" in conflict_msg

    manager.stop()
    assert manager.is_running is False
    assert any(s == "running" for s, _ in states)
    assert states[-1][0] == "stopped"
