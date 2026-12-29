# SnapLink — Testing & Benchmark Report

**Last Updated:** Milestone 9 (v2.0)  
**Python Environment:** Python 3.14.7 (`.venv`), Windows 11 (`NT 10.0.26300.0`)

---

## 1. Automated Test Summary

| Suite | Scope | Status |
| :--- | :--- | :--- |
| `tests/unit/test_network_discovery.py` | IPv4 usability, virtual/VPN filtering, USB tethering/Wi-Fi/Ethernet sorting | Passed (5/5) |
| `tests/unit/test_storage_files.py` | Traversal sanitization, reserved Windows names, atomic write, collision prevention | Passed (3/3) |
| `tests/unit/test_image_validator.py` | JPEG/PNG/WEBP decode, size/SHA-256/MIME checks, dimension & bomb caps | Passed (5/5) |
| `tests/unit/test_transfer_coordinator.py` | Idempotency, `207` partial-success retry without duplicate files, threaded concurrency | Passed (3/3) |
| `tests/unit/test_config.py` | JSON settings persistence, corrupt JSON fallback, clamping, secret redaction | Passed (3/3) |
| `tests/unit/test_server_manager.py` | Background Uvicorn start/stop & occupied port conflict detection | Passed (1/1) |
| `tests/unit/test_security_pairing.py` | Single-use/expiring tokens, SQLite restart persistence, revocation, DPAPI CA & SAN certs | Passed (4/4) |
| `tests/unit/test_mobile_editor_logic.py` | Node `editor.js` rotation, crop, pixel fallback, undo/redo, annotations & privacy blur | Passed (3/3) |
| `tests/unit/test_v2_migrations_and_idempotency.py` | v1→v5 SQLite migration, disk-verified restart idempotency, cross-device isolation | Passed (4/4) |
| `tests/unit/test_v2_sharing_and_storage.py` | General filename sanitization, symlink containment, smart folders, v3 schema | Passed (4/4) |
| `tests/unit/test_v2_scanner.py` | Corner detection, perspective warp, grayscale/contrast modes, degenerate fallbacks | Passed (3/3) |
| `tests/unit/test_v2_barcode.py` | Offline QR (rotated/alphanumeric/byte), Code128, and EAN-13 decoding | Passed (2/2) |
| `tests/integration/test_poc_api.py` | Health, test-message validation, real localhost TCP round-trip | Passed (3/3) |
| `tests/integration/test_transfer_api_and_clipboard.py` | Multipart upload byte preservation, error codes, `207→200` retry + live `CF_DIB` clipboard | Passed (4/4) |
| `tests/integration/test_desktop_ui.py` | PySide6 `MainWindow` transfer signal updates, QR & device card rendering, settings save | Passed (2/2) |
| `tests/integration/test_pairing_and_auth_api.py` | Live Uvicorn HTTPS verified against `SnapLink-CA.crt`, multi-device pairing, CSRF guard, revocation | Passed (1/1) |
| `tests/integration/test_mobile_client_assets.py` | Mobile routes, `Cache-Control: no-store`, zero CDN links, `node --check` JS syntax | Passed (3/3) |
| `tests/integration/test_reliability_and_concurrency.py` | 4 concurrent HTTPS phones, clipboard lock mutual exclusion, stop/restart recovery, UI burst | Passed (2/2) |
| `tests/integration/test_v2_core_upgrade.py` | v1/v2 API coexistence, `device_id` isolation, fail-closed auth probe | Passed (2/2) |
| `tests/integration/test_v2_sharing_api.py` | Streamed files, smart folders, text/link `CF_UNICODETEXT`, gallery single & batch isolation | Passed (4/4) |
| `tests/integration/test_v2_outbound_and_history.py` | Scoped Range downloads, inbox text offers, history search, re-copy & separate deletion | Passed (3/3) |
| `tests/integration/test_v2_ocr_and_pdf.py` | Offline Windows 11 OCR (`Windows.Media.Ocr`), multi-page PDF (`QtPdf`), studio scan/barcode | Passed (3/3) |
| `tests/integration/test_v2_pwa_and_discovery.py` | PWA manifest/SW shell rules, authenticated `/api/v2/discovery`, DNS-SD mDNS response | Passed (3/3) |
| `tests/integration/test_v2_resumable_uploads.py` | `.part` chunk resume across restart, conflict, ownership/revocation, quota & expiry | Passed (4/4) |
| `tests/integration/test_v2_clipboard_sync_and_shortcuts.py` | Peer-scoped opt-in clipboard sync loop suppression & global/local shortcut validation | Passed (2/2) |
| `android/.../QrPairingPayloadTest.kt` | QR trust-bootstrap parsing, HTTPS enforcement, fingerprint formatting | JVM Unit Tests |

**Latest Python Suite (`v2` post-USB removal):** **78 passed, 0 failed** (unit + integration tests including QR bootstrap metadata and obsolete `config.json` backward compatibility).

---

## 2. Measured Localhost HTTPS Benchmark (Real Windows `CF_DIB` Clipboard)

Executed on `2026-12-25` via `.\.venv\Scripts\python.exe .\scripts\benchmark_receiver.py --real-clipboard` over `https://127.0.0.1` (Uvicorn TLS + `SnapLink-CA.crt` verification + atomic disk write + live `win32clipboard` `CF_DIB` write):

| Case | Payload Size | End-to-End (ms) | Validate (ms) | Save (ms) | Clipboard (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Small (`640×480`) | 0.28 MB | 30.5 ms | 4.8 ms | 5.8 ms | 10.0 ms |
| Medium (`1280×960`) | 1.14 MB | 82.9 ms | 16.6 ms | 5.2 ms | 41.0 ms |
| Large (`1920×1440`) | 2.56 MB | 207.5 ms | 36.8 ms | 7.2 ms | 133.4 ms |
| XL (`2800×2100`) | 5.45 MB | 370.1 ms | 79.5 ms | 12.3 ms | 224.1 ms |

---

## 3. Deferred & Manual Physical-Device Checks

- **Direct USB (AOA):** Deferred and removed from active `v2` (recoverable at Git tag `checkpoint/v2-before-usb-removal`). USB Tethering over ordinary HTTPS remains supported.
- **Physical Android Phone Checks:** Live QR pairing scan, CameraX capture, offline ML Kit OCR, PDF creation, annotation blur flattening, Wi-Fi/Hotspot/USB tethering switching, and real phone-to-laptop transfer timings remain owner-executed on target hardware (see [ACCEPTANCE_CHECKLIST_v2.md](ACCEPTANCE_CHECKLIST_v2.md)).
