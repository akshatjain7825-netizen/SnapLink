# SnapLink — Testing & Benchmark Report

**Last Updated:** Milestone 7  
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
| `tests/unit/test_mobile_editor_logic.py` | Node execution of `editor.js` rotation, crop geometry, filter & pixel fallback math | Passed (2/2) |
| `tests/integration/test_poc_api.py` | Health, test-message validation, real localhost TCP round-trip | Passed (3/3) |
| `tests/integration/test_transfer_api_and_clipboard.py` | Multipart upload byte preservation, error codes, `207→200` retry + **live `win32clipboard` `CF_DIB` round-trip** | Passed (4/4) |
| `tests/integration/test_desktop_ui.py` | PySide6 `MainWindow` transfer signal updates, QR & device card rendering, settings save | Passed (2/2) |
| `tests/integration/test_pairing_and_auth_api.py` | Live Uvicorn HTTPS verified against `SnapLink-CA.crt`, multi-device pairing, CSRF guard, revocation | Passed (1/1) |
| `tests/integration/test_mobile_client_assets.py` | Mobile routes, `Cache-Control: no-store`, zero CDN links, `node --check` JS syntax | Passed (3/3) |
| `tests/integration/test_reliability_and_concurrency.py` | 4 concurrent HTTPS phones, clipboard lock mutual exclusion, stop/restart recovery, UI burst | Passed (2/2) |

**Total Automated:** **41 passed, 0 failed** (40 sandboxed + 1 interactive-session Windows `CF_DIB` clipboard test).

---

## 2. Measured Localhost HTTPS Benchmark (Real Windows `CF_DIB` Clipboard)

Executed on `2026-12-19` via `python .\scripts\benchmark_receiver.py --real-clipboard` over `https://127.0.0.1` (Uvicorn TLS + `SnapLink-CA.crt` verification + atomic disk write with `os.fsync` + live `win32clipboard` `CF_DIB` write):

| Case | Payload Size | End-to-End (ms) | Validate (ms) | Save (ms) | Clipboard (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Small (`640×480`) | 0.28 MB | 36.6 ms | 5.5 ms | 7.5 ms | 9.6 ms |
| Medium (`1280×960`) | 1.14 MB | 78.8 ms | 17.7 ms | 4.3 ms | 34.3 ms |
| Large (`1920×1440`) | 2.56 MB | 193.8 ms | 38.5 ms | 7.0 ms | 106.6 ms |
| XL (`2800×2100`) | 5.45 MB | 456.1 ms | 98.8 ms | 11.4 ms | 263.8 ms |

*Note:* These figures measure local loopback transport plus real server processing and Windows clipboard writes; physical Wi-Fi, Hotspot, and USB tethering link latencies depend on radio/cable conditions and must be observed directly on the target Android phone using [milestone7_reliability_benchmarks.md](../tests/manual/milestone7_reliability_benchmarks.md).

---

## 3. Manual Physical-Device Tests Pending User Execution

- Physical Android camera & editing checks (`tests/manual/milestone5_mobile_camera.md`, `tests/manual/milestone6_image_editing.md`).
- Physical Wi-Fi / Hotspot / USB tethering latency, network drop retry, and MS Paint `Ctrl+V` checks (`tests/manual/milestone7_reliability_benchmarks.md`).
