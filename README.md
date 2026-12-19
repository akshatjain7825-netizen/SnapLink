# SnapLink

**Local-first Android-to-Windows 11 camera-to-clipboard utility.**

Capture a photograph on your phone, review or apply quick edits, tap **Send to Windows**, and immediately paste (`Ctrl+V`) into Paint, Word, or browser apps—while automatically saving the original-quality file to your PC.

```text
Capture → Preview → Edit (optional) → Approve (Send) → Auto-Save → Windows Clipboard (CF_DIB) → Ctrl+V
```

---

## Key Features

- **Zero-Cloud, Offline-First:** Both the local receiver API and mobile camera web app run locally on your Windows 11 laptop over Wi-Fi, Android Mobile Hotspot, or USB Tethering.
- **Native Windows 11 Desktop Utility (PySide6):** Dark-mode dashboard (`Overview`, `Devices`, `Received Photos`, `Settings`), system tray background operation, non-intrusive tray notifications, and rotating redacted logs.
- **Automatic Windows Clipboard (`CF_DIB`):** Normalizes EXIF orientation and commits bitmap image data directly to the interactive Windows clipboard behind a serialized lock—never simulating `Ctrl+V` or stealing focus.
- **Original-Quality Preservation:** Unedited captures upload exact original bytes without re-encoding; edited photos (freeform crop, 90° rotate, brightness, contrast, reset) export at full edited resolution.
- **Trusted Local HTTPS & QR Pairing:** Pure-Python ECDSA Local Root CA (`SnapLink-CA.crt`) with dynamic SAN leaf certificates, DPAPI-protected server secrets, short-lived single-use QR tokens, Windows approval dialog, and SQLite device revocation.
- **Multi-Phone Concurrency & Idempotency:** Supports multiple paired phones concurrently with unique atomic file writes (`os.replace`), `transfer_id` deduplication, and `HTTP 207` partial-success clipboard retry.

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

Outputs a self-contained `--onedir` distribution at `dist/SnapLink/SnapLink.exe` (no Python installation required on target Windows 11 PCs). See [Deployment & HTTPS Setup Guide](docs/deployment.md) for Android `SnapLink-CA.crt` installation and Windows SmartScreen notes.

---

## Measured Performance (Localhost HTTPS + Real Windows `CF_DIB` Clipboard)

Measured on Windows 11 via [`scripts/benchmark_receiver.py`](scripts/benchmark_receiver.py) (`--real-clipboard`):

| Payload | End-to-End | Validate | Atomic Save | Clipboard (`CF_DIB`) |
| :--- | ---: | ---: | ---: | ---: |
| `640×480` (`0.28 MB` JPEG) | **36.6 ms** | 5.5 ms | 7.5 ms | 9.6 ms |
| `1280×960` (`1.14 MB` JPEG) | **78.8 ms** | 17.7 ms | 4.3 ms | 34.3 ms |
| `1920×1440` (`2.56 MB` JPEG) | **193.8 ms** | 38.5 ms | 7.0 ms | 106.6 ms |
| `2800×2100` (`5.45 MB` JPEG) | **456.1 ms** | 98.8 ms | 11.4 ms | 263.8 ms |

---

## Documentation

- [Product Requirements](docs/requirements.md)
- [System Architecture](docs/architecture.md)
- [Transfer & Pairing Protocol (`v1.0`)](docs/protocol.md)
- [Security & Privacy Plan](docs/security.md)
- [Deployment & Local HTTPS Setup](docs/deployment.md)
- [Troubleshooting Guide](docs/troubleshooting.md)
- [Testing & Benchmark Report](docs/testing.md)
- [Third-Party Licenses](docs/THIRD_PARTY_NOTICES.md)
- [Final Acceptance Audit](tests/manual/milestone8_acceptance.md)

## Automated Tests

```powershell
# Run full suite in interactive Windows session (41 tests including live CF_DIB clipboard)
.\.venv\Scripts\python.exe -m pytest
```

## License

[MIT License](LICENSE)
