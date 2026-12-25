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
| `tests/integration/test_v2_usb_protocol_and_adapter.py` | `SLU2` framing, `UsbSessionAdapter` transfer/idempotency, honest missing-tooling probe | Passed (3/3) |

**Total Automated:** **80 passed, 0 failed** (`78` unit/integration tests in sandbox + `2` live interactive-session `windows_clipboard` tests: `CF_DIB`, `CF_UNICODETEXT`, and `CF_HDROP`).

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

## 3. Packaged Standalone Smoke Test (`SnapLink.exe`)

Built via `.\scripts\build_windows.ps1` (`PyInstaller 6.22.3`, `--onedir`) producing `dist\SnapLink\SnapLink.exe` (`8,696,994` bytes) with bundled `mobile\manifest.webmanifest`. Launching `SnapLink.exe` directly on Windows 11 bound HTTPS on `0.0.0.0:5050` and returned **HTTP 200** from `https://127.0.0.1:5050/api/v2/capabilities` (`api_version: "2.0"`, `direct_usb: false`).

---

## 4. Blocked & Manual Physical-Device Checks

- **Direct USB (AOA) Hardware & APK Build (`BLOCKED`):** Android Studio / Android SDK, `gradle`, `adb`, `pyusb`, and `libusb`/WinUSB drivers are not installed on this workstation and no Android phone was bound via WinUSB; live phone-over-AOA verification awaits SDK + hardware tooling.
- **Physical Android Phone Checks (`tests/manual/`):** Live camera capture, PWA install, physical Wi-Fi/Hotspot/USB tethering switching, MS Paint `Ctrl+V`, and global hotkey UX remain owner-executed on target hardware (see [ACCEPTANCE_CHECKLIST_v2.md](ACCEPTANCE_CHECKLIST_v2.md)).
