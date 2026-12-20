"""Integration & unit tests for Milestone 7: Clipboard Sync (Feature 20) & Shortcuts (Feature 17)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from PySide6.QtWidgets import QApplication

from shared.protocol.constants import PROTOCOL_VERSION
from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.clipboard_sync import ClipboardSyncService
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.ui.shortcuts import DEFAULT_SHORTCUTS, ShortcutManager, validate_shortcut_map


def test_clipboard_sync_off_by_default_peer_scoped_loop_suppressed_and_revoked(tmp_path: Path) -> None:
    store = DeviceStore(db_path=tmp_path / "snaplink.db", hmac_key=b"m7" * 16)
    pairing = PairingCoordinator(store, approval_handler=lambda _n, _i: True)
    typed_writes: list[tuple[int, object]] = []
    clipboard = ClipboardService(
        writer=lambda _b: None,
        typed_writer=lambda fmt, val: typed_writes.append((fmt, val)),
    )
    sync_svc = ClipboardSyncService(clipboard, store)
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "received"),
        clipboard_service=clipboard,
    )
    app = create_app(
        coordinator=coord,
        pairing_coordinator=pairing,
        clipboard_sync_service=sync_svc,
        require_auth=True,
        is_https=False,
    )

    p1 = TestClient(app)
    i1, _, _ = pairing.issue_pairing_session("http://testserver")
    dev1 = p1.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": i1.token, "device_name": "Phone One"},
    ).json()["device_id"]

    p2 = TestClient(app)
    i2, _, _ = pairing.issue_pairing_session("http://testserver")
    p2.post(
        "/api/v1/pair/complete",
        headers={"X-SnapLink-Protocol": PROTOCOL_VERSION},
        json={"token": i2.token, "device_name": "Phone Two"},
    )

    try:
        cap = p1.get("/api/v2/capabilities").json()
        assert cap["features"]["clipboard_sync"] is True

        # Off by default -> cannot read or push
        st_off = p1.get("/api/v2/clipboard/latest").json()
        assert st_off["enabled"] is False
        assert st_off["latest"] is None
        assert p1.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "blocked"},
        ).status_code == 403

        # Enable specifically for Phone One (bidirectional)
        sync_svc.configure(enabled=True, direction="both", selected_device_id=dev1)

        # Phone Two is NOT selected -> isolated
        st_p2 = p2.get("/api/v2/clipboard/latest").json()
        assert st_p2["eligible"] is False
        assert p2.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "unauthorized phone"},
        ).status_code == 403

        # PC -> Phone One Unicode sync
        sync_svc.publish_pc_text("From PC — café\nLine 2")
        st_p1 = p1.get("/api/v2/clipboard/latest").json()
        assert st_p1["eligible"] is True
        assert st_p1["latest"]["text"] == "From PC — café\nLine 2"
        assert p2.get("/api/v2/clipboard/latest").json()["latest"] is None

        # Phone One -> PC push + echo/loop suppression + duplicate suppression
        push_r = p1.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "From Android 📱", "event_id": "ev-1"},
        )
        assert push_r.status_code == 200
        assert push_r.json()["deduplicated"] is False
        assert typed_writes[-1] == (13, "From Android 📱")

        # Loop suppression: Windows clipboard observer seeing the just-written text MUST NOT re-publish to phone
        assert sync_svc.publish_pc_text("From Android 📱") is None

        # Duplicate retry with same event_id returns deduplicated=True without re-writing
        prev_writes = len(typed_writes)
        push_dup = p1.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "From Android 📱", "event_id": "ev-1"},
        )
        assert push_dup.status_code == 200
        assert push_dup.json()["deduplicated"] is True
        assert len(typed_writes) == prev_writes

        # Pause pauses sync immediately; resume restores
        sync_svc.set_paused(True)
        assert p1.get("/api/v2/clipboard/latest").json()["eligible"] is False
        assert p1.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "while paused"},
        ).status_code == 403
        sync_svc.set_paused(False)
        assert p1.get("/api/v2/clipboard/latest").json()["eligible"] is True

        # Revocation disables sync and rejects requests with 401
        assert store.revoke_device(dev1) is True
        sync_svc.revoke_device(dev1)
        assert p1.get("/api/v2/clipboard/latest").status_code == 401
        assert p1.post(
            "/api/v2/clipboard/push",
            headers={"X-SnapLink-Protocol": "2.0"},
            json={"text": "after revoke"},
        ).status_code == 401
    finally:
        p1.close()
        p2.close()
        store.close()


def test_shortcut_validation_rejects_reserved_and_duplicates_and_applies_to_widget() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    from PySide6.QtWidgets import QWidget

    clean = validate_shortcut_map({**DEFAULT_SHORTCUTS, "open_restore": "ctrl+shift+o"})
    assert clean["open_restore"] == "Ctrl+Shift+O"

    # Rejects Ctrl+C / Ctrl+V
    for forbidden in ("Ctrl+C", "Ctrl+V", "Alt+F4"):
        try:
            validate_shortcut_map({**DEFAULT_SHORTCUTS, "copy_latest": forbidden})
            raise AssertionError(f"Expected ValueError for {forbidden}")
        except ValueError as exc:
            assert "reserved" in str(exc).lower()

    # Rejects duplicates
    try:
        validate_shortcut_map({**DEFAULT_SHORTCUTS, "show_history": "Ctrl+Shift+S"})
        raise AssertionError("Expected duplicate conflict")
    except ValueError as exc:
        assert "conflicts" in str(exc).lower()

    # Allows empty/disabled and cleans up QShortcuts cleanly
    widget = QWidget()
    mgr = ShortcutManager(widget, {"open_restore": lambda: None})
    mgr.apply({**DEFAULT_SHORTCUTS, "show_history": ""}, enable_global=False)
    assert len(mgr._qshortcuts) == 1
    mgr.clear()
    assert len(mgr._qshortcuts) == 0
    widget.close()
    app.processEvents()
