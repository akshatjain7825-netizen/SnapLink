"""Regression tests verifying camera resumable header contract, device rename, and auto-text offers."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from windows.app.clipboard.windows_clipboard import ClipboardService
from windows.app.network.server import create_app
from windows.app.security.device_store import DeviceStore
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.outbound_service import OutboundShareService
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.files import StorageService
from windows.app.storage.transfer_registry import TransferRegistry


def test_resumable_chunk_header_contract_and_device_rename(tmp_path: Path) -> None:
    db_path = tmp_path / "snap.db"
    store = DeviceStore(db_path=db_path, hmac_key=b"c" * 32)
    reg = TransferRegistry(db_path=db_path)
    coord = TransferCoordinator(
        storage_service=StorageService(tmp_path / "rx"),
        clipboard_service=ClipboardService(writer=lambda _b: None, typed_writer=lambda _f, _v: None),
        transfer_registry=reg,
    )
    pairing = PairingCoordinator(store, approval_handler=lambda *_: True)
    app = create_app(coordinator=coord, pairing_coordinator=pairing, require_auth=True, is_https=False)

    dev_a, cred_a = store.create_device("User", client_ip="127.0.0.1")
    dev_b, cred_b = store.create_device("User", client_ip="127.0.0.2")
    # Duplicate friendly names allowed with unique internal IDs
    assert dev_a.device_id != dev_b.device_id
    assert dev_a.name == "User" and dev_b.name == "User"

    try:
        client = TestClient(app)
        hdrs = {"Authorization": f"Bearer {cred_a}", "X-SnapLink-Protocol": "2.0"}

        # Device rename API works & rejects unauthorized callers
        assert client.post("/api/v2/device/rename", json={"device_name": "Nope"}).status_code == 401
        ren = client.post("/api/v2/device/rename", headers=hdrs, json={"device_name": "  Work Phone  "})
        assert ren.status_code == 200
        assert ren.json()["device_name"] == "Work Phone"
        assert store.get_device(dev_a.device_id).name == "Work Phone"  # type: ignore[union-attr]
        assert store.get_device(dev_b.device_id).name == "User"  # type: ignore[union-attr]

        # Build valid JPEG bytes for resumable upload contract check
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), (124, 106, 247)).save(buf, format="JPEG", quality=95)
        raw_img = buf.getvalue()
        img_sha = hashlib.sha256(raw_img).hexdigest()

        init = client.post(
            "/api/v2/uploads/sessions",
            headers=hdrs,
            json={
                "transfer_id": "cam-resumable-1",
                "filename": "snap_test.jpg",
                "mime_type": "image/jpeg",
                "total_size": len(raw_img),
                "sha256": img_sha,
                "kind": "image",
                "chunk_size": 65536,
            },
        )
        assert init.status_code == 200
        body = init.json()
        assert body["status"] == "active"
        assert "session" in body  # Android must read nested session object
        sid = body["session"]["session_id"]

        # Old wrong header X-Upload-Offset rejected loudly
        bad = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={**hdrs, "X-Upload-Offset": "0"},
            content=raw_img,
        )
        assert bad.status_code == 400
        assert bad.json()["error_code"] == "missing_chunk_offset"

        # Correct header X-Chunk-Offset succeeds and preserves original bytes
        ok = client.put(
            f"/api/v2/uploads/sessions/{sid}/chunks",
            headers={**hdrs, "X-Chunk-Offset": "0", "X-Chunk-SHA256": img_sha},
            content=raw_img,
        )
        assert ok.status_code == 200
        fin = client.post(f"/api/v2/uploads/sessions/{sid}/finalize", headers=hdrs)
        assert fin.status_code == 200
        assert Path(fin.json()["saved_path"]).read_bytes() == raw_img

        # Outbound text offer returns title + text_content and accepts "acknowledged"
        outbound = OutboundShareService(coord, store)
        outbound.create_text_offers("Hello from laptop", [dev_a.device_id])
        offers = client.get("/api/v2/inbox/offers", headers=hdrs).json()["offers"]
        assert len(offers) == 1
        assert offers[0]["kind"] == "text"
        assert offers[0]["text_content"] == "Hello from laptop"
        ack = client.post(
            f"/api/v2/inbox/offers/{offers[0]['offer_id']}/ack",
            headers=hdrs,
            json={"action": "acknowledged"},
        )
        assert ack.status_code == 200
        assert ack.json()["offer"]["status"] == "acknowledged"
    finally:
        store.close()
        reg.close()
