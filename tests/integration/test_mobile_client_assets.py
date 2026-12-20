"""Integration and static-contract tests for the Milestone 5 mobile camera client."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from windows.app.network.server import create_app


def test_mobile_camera_routes_and_offline_assets() -> None:
    client = TestClient(create_app(require_auth=False))

    for route in (
        "/",
        "/pair",
        "/manifest.webmanifest",
        "/sw.js",
        "/css/styles.css",
        "/js/app.js",
        "/js/camera.js",
        "/js/editor.js",
        "/js/share.js",
        "/js/inbox.js",
        "/js/history.js",
        "/js/scanner.js",
        "/js/studio.js",
        "/js/uploader.js",
        "/js/pair.js",
    ):
        resp = client.get(route)
        assert resp.status_code == 200, f"Expected 200 for {route}"
        assert resp.headers.get("cache-control") == "no-store"
        # Ensure zero external CDN dependencies in served HTML/CSS/JS
        assert "https://" not in resp.text and "http://" not in resp.text

    for icon_route in ("/assets/icon-192.png", "/assets/icon-512.png"):
        icon_resp = client.get(icon_route)
        assert icon_resp.status_code == 200
        assert icon_resp.headers["content-type"].startswith("image/png")


def test_mobile_html_enforces_camera_first_and_fallback_contract() -> None:
    client = TestClient(create_app(require_auth=False))
    html = client.get("/").text

    assert 'id="camera-screen"' in html
    assert 'id="preview-screen"' in html
    assert 'capture="environment"' in html
    assert 'accept="image/*"' in html
    assert 'id="send-btn"' in html
    assert 'id="retake-btn"' in html
    assert 'id="rotate-btn"' in html
    assert 'id="crop-btn"' in html
    assert 'id="adjust-btn"' in html
    assert 'id="reset-edits-btn"' in html
    assert 'id="mode-tabs"' in html
    assert 'id="gallery-screen"' in html
    assert 'id="files-screen"' in html
    assert 'id="text-screen"' in html
    assert 'id="inbox-screen"' in html
    assert 'id="history-screen"' in html
    assert 'id="studio-screen"' in html
    assert 'id="annotate-panel"' in html
    assert 'id="inbox-auto-copy"' in html
    assert 'id="sync-push-phone-btn"' in html


def test_mobile_es_modules_pass_js_syntax_check() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        return

    js_dir = Path(__file__).resolve().parents[2] / "mobile" / "js"
    sw_file = Path(__file__).resolve().parents[2] / "mobile" / "sw.js"
    for js_file in [*sorted(js_dir.glob("*.js")), sw_file]:
        proc = subprocess.run(
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {js_file.name}: {proc.stderr}"
