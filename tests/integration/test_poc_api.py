"""Integration tests for the Milestone 1 PoC FastAPI receiver and localhost TCP loop."""

from __future__ import annotations

import socket
import threading
import time

import httpx
import uvicorn
from fastapi.testclient import TestClient

from shared.protocol.constants import MAX_TEST_MESSAGE_LENGTH, PROTOCOL_VERSION
from windows.app.network.server import create_poc_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_poc_health_and_static_mobile_page() -> None:
    app = create_poc_app()
    client = TestClient(app)

    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code == 200
    assert health_resp.headers["X-SnapLink-Protocol"] == PROTOCOL_VERSION
    body = health_resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "snaplink-receiver"
    assert body["protocol_version"] == PROTOCOL_VERSION
    assert body["uptime_ms"] >= 0

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "SnapLink" in index_resp.text

    css_resp = client.get("/css/styles.css")
    assert css_resp.status_code == 200
    js_resp = client.get("/js/poc.js")
    assert js_resp.status_code == 200


def test_poc_test_message_echo_and_validation() -> None:
    app = create_poc_app()
    client = TestClient(app)

    ok_resp = client.post(
        "/api/v1/test-message",
        json={"message": "Ping from unit test", "client_id": "test-device"},
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert data["status"] == "ok"
    assert data["protocol_version"] == PROTOCOL_VERSION
    assert data["echo"] == "Ping from unit test"
    assert data["received_chars"] == len("Ping from unit test")
    assert data["client_id"] == "test-device"
    assert isinstance(data["message_id"], str) and len(data["message_id"]) == 32
    assert data["server_processing_ms"] >= 0

    blank_resp = client.post("/api/v1/test-message", json={"message": "   "})
    assert blank_resp.status_code == 422

    too_long_resp = client.post(
        "/api/v1/test-message",
        json={"message": "x" * (MAX_TEST_MESSAGE_LENGTH + 1)},
    )
    assert too_long_resp.status_code == 422


def test_real_uvicorn_localhost_round_trip_latency() -> None:
    port = _find_free_port()
    app = create_poc_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.perf_counter() + 5.0
        ready = False
        while time.perf_counter() < deadline:
            try:
                r = httpx.get(f"{base_url}/api/v1/health", timeout=0.5)
                if r.status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                time.sleep(0.05)

        assert ready, "Uvicorn PoC server did not become ready in time"

        with httpx.Client(base_url=base_url, timeout=2.0) as http_client:
            t0 = time.perf_counter()
            resp = http_client.post(
                "/api/v1/test-message",
                json={"message": "localhost tcp latency check", "client_id": "win-localhost"},
            )
            rtt_ms = (time.perf_counter() - t0) * 1000.0

        assert resp.status_code == 200
        payload = resp.json()
        assert payload["echo"] == "localhost tcp latency check"
        assert rtt_ms > 0
        assert rtt_ms < 1000.0
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
