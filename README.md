# SnapLink v2.0

**Zero-cloud, local-first Android ↔ Windows 11 productivity bridge, document studio, and instant clipboard utility.**

Capture a photograph on your phone, send gallery batches, general files, text/links, or scanned multi-page PDFs directly to Windows 11 (`CF_DIB`, `CF_UNICODETEXT`, `CF_HDROP`), or push files and text back from your laptop to your paired phone—100% locally over Wi-Fi, Mobile Hotspot, or USB Tethering.

```text
Capture / Select / Scan → Preview & Edit (Optional) → Approve (Send) → Auto-Save → Windows Clipboard → Ctrl+V
```

---

## Key Features

- **Core Fast Path Preserved (`/api/v1/*` + Camera Tab):** One-tap camera capture, original-byte upload preservation when unedited, atomic disk writes, automatic Windows `CF_DIB` clipboard copy, and instant return to camera.
- **Bidirectional Sharing (`/api/v2/*`):**
  - **Phone → Windows:** Multi-select gallery uploads, universal streamed file sharing with smart folder organization (`Images/`, `Documents/`, `Videos/`, `Archives/`, `Other/`) and executable policy warnings, plus text/URL sharing straight to `CF_UNICODETEXT`.
  - **Laptop → Phone Inbox:** Send selected PC files (`Range` download support) or text snippets directly to a specific paired phone with automatic phone clipboard attempt on arrival.
  - **Resumable Large Transfers (`>= 4 MiB`):** Chunked `.part` staging in SQLite (`upload_sessions`) that resumes cleanly across mobile drops or receiver restarts.
- **Offline Document Studio:** Document edge detection and perspective warp, built-in offline Windows 11 OCR (`Windows.Media.Ocr` + Tesseract adapter), multi-page PDF creation (verified with `PySide6.QtPdf`), non-destructive Canvas annotations & privacy blur/redaction, and offline QR / Code128 / EAN-13 barcode decoding.
- **History, Discovery, PWA & Controls:** Searchable transfer history with one-click Windows re-copy (`CF_DIB` / `CF_UNICODETEXT` / `CF_HDROP`), installable PWA shell, local Windows mDNS (`_snaplink._tcp.local.`), opt-in single-peer bidirectional clipboard sync (off by default), and customizable local/global keyboard shortcuts.
- **Security & Trust Model:** Pure-Python ECDSA Local Root CA (`SnapLink-CA.crt`) with dynamic SAN certificates, DPAPI-protected server secrets, single-use QR pairing with desktop approval, `HttpOnly` SameSite cookies, strict per-`device_id` authorization & revocation, zero telemetry, and zero paid/cloud services.

---

## Transport & Capability Matrix

| Capability | Mobile Web / PWA | Native Android (`android/` Source) | Current Status |
| :--- | :--- | :--- | :--- |
| Camera → Save → Clipboard (`v1`) | Supported (Trusted HTTPS) | Modular Kotlin source implemented | **Working** (Web/PWA) |
| Gallery, Files, Text, Batch, Resumable | Supported (`v2`) | Compatible protocol & endpoints | **Working** (Web/PWA) |
| Laptop → Phone Inbox & History | Supported (`device_id`-scoped) | Compatible | **Working** (Web/PWA) |
| Document Studio (Scan, PDF, OCR, QR) | Supported (100% offline) | Entry points started | **Working** (Web/PWA) |
| Discovery (mDNS `_snaplink._tcp`) | `/api/v2/discovery` fallback | `NsdDiscoveryClient.kt` implemented | **Partial** (Windows mDNS verified; APK uncompiled) |
| Direct USB AOA (`SLU2`, no TCP/IP) | Not supported by browsers | `UsbAccessoryTransport.kt` + `usb_aoa_host.py` | **Blocked** (Android SDK & WinUSB/`pyusb` hardware setup required) |

*Note:* **USB Tethering** over TCP/IP works out of the box alongside Wi-Fi and Mobile Hotspot. Direct raw USB (Android Open Accessory `SLU2`) is implemented in Windows protocol/adapter code and Android Kotlin source, and remains clearly surfaced as blocked until Android Studio/SDK and WinUSB drivers are installed and tested on physical hardware.

---

## Quick Start (From Source)

```powershell
# 1. Create and activate isolated Python virtual environment (Python 3.13+)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch the SnapLink Windows desktop application
python -m windows.app.main
```

## Building Standalone `SnapLink.exe`

```powershell
.\.venv\Scripts\Activate.ps1
.\scripts\build_windows.ps1
```

Outputs a self-contained `--onedir` distribution at `dist/SnapLink/SnapLink.exe` (bundled via `PyInstaller`, no Python runtime required on target Windows 11 PCs). Personal-use builds are unsigned and may trigger a Windows SmartScreen prompt on first launch; do not disable OS security features. See [Deployment & HTTPS Setup Guide](docs/deployment.md) for Android `SnapLink-CA.crt` installation.

---

## Measured Performance (Localhost HTTPS + Real Windows `CF_DIB` Clipboard)

Measured on Windows 11 (`2026-12-25`) via [`scripts/benchmark_receiver.py`](scripts/benchmark_receiver.py) (`--real-clipboard`):

| Payload | End-to-End | Validate | Atomic Save | Clipboard (`CF_DIB`) |
| :--- | ---: | ---: | ---: | ---: |
| `640×480` (`0.28 MB` JPEG) | **30.5 ms** | 4.8 ms | 5.8 ms | 10.0 ms |
| `1280×960` (`1.14 MB` JPEG) | **82.9 ms** | 16.6 ms | 5.2 ms | 41.0 ms |
| `1920×1440` (`2.56 MB` JPEG) | **207.5 ms** | 36.8 ms | 7.2 ms | 133.4 ms |
| `2800×2100` (`5.45 MB` JPEG) | **370.1 ms** | 79.5 ms | 12.3 ms | 224.1 ms |

---

## Documentation

- [SnapLink v2.0 Upgrade, Migration & Rollback Guide](docs/upgrade_v2.md)
- [SnapLink v2.0 Acceptance Checklist](docs/ACCEPTANCE_CHECKLIST_v2.md)
- [Transfer & Pairing Protocol (`v1.0`, `v2.0`, `SLU2`)](docs/protocol.md)
- [Testing & Benchmark Report](docs/testing.md)
- [Product Requirements](docs/requirements.md)
- [System Architecture](docs/architecture.md)
- [Security & Privacy Plan](docs/security.md)
- [Deployment & Local HTTPS Setup](docs/deployment.md)
- [Troubleshooting Guide](docs/troubleshooting.md)
- [Third-Party Licenses](docs/THIRD_PARTY_NOTICES.md)

## Automated Tests

```powershell
# Run sandboxed unit + integration suites (78 tests)
.\.venv\Scripts\python.exe -m pytest -m "not windows_clipboard" -v

# Run live Windows CF_DIB / CF_UNICODETEXT / CF_HDROP clipboard tests (2 tests, interactive session)
.\.venv\Scripts\python.exe -m pytest -m windows_clipboard -v
```

**Latest Verified Total:** **80 passed, 0 failed** (`78` unit/integration + `2` live Windows clipboard tests).

## License

[MIT License](LICENSE)
