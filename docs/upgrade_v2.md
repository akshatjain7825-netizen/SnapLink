# SnapLink v2.0 Upgrade, Architecture, Migration & Rollback Guide

## 1. Overview
SnapLink v2.0 extends the v1.0 local-first camera-to-clipboard utility into a multi-mode local productivity bridge while keeping `/api/v1/*` and the one-tap **Camera → Save → Clipboard** fast path intact.

### Capability Matrix
| Capability | Mobile Web / PWA | Native Android Companion (`android/` source) | Notes |
| :--- | :--- | :--- | :--- |
| Camera → Save → Clipboard (v1) | Yes (HTTPS CA required for live preview) | Ready in source (not compiled) | Original bytes preserved when unedited |
| Gallery, Files, Text/Links, Batch | Yes | Planned / modular adapter ready | Smart folders + executable policy |
| Resumable Large Files (`>= 4 MiB`) | Yes (`upload_sessions` v4) | Compatible with `/api/v2/uploads/sessions` | Survives receiver restart |
| Laptop → Phone & History | Yes (`Inbox` + `History`) | Compatible | Strictly scoped by paired `device_id` |
| Scanner, PDF, OCR, Annotate, QR | Yes (on-device Canvas + Windows studio) | Native entry points started | 100% offline / zero paid APIs |
| PWA Install & Reconnect | Yes (static shell cache only) | N/A | Origin-scoped per network IP |
| Discovery (mDNS `_snaplink._tcp`) | Windows advertises; PWA reads `/api/v2/discovery` | `NsdManager` implemented (uncompiled) | Browsers cannot browse raw UDP mDNS |
| Clipboard Sync | Foreground gesture / Chrome permission | Foreground Android 10+ rules | Off by default, single selected peer |
| Direct USB AOA (No TCP/IP) | **Blocked (OS limit)** | **Blocked** (SDK & WinUSB driver setup pending) | USB Tethering over TCP works today |

---

## 2. Database Schema & Safe Migrations
All runtime state lives in `%LOCALAPPDATA%\SnapLink\snaplink.db` (separate from OneDrive sync folders) with transactional SQLite migrations (`windows/app/storage/migrations.py`):
- **v1:** `devices` (existing paired devices, HMAC verifiers, and revocations preserved untouched)
- **v2:** `transfers` (`UNIQUE(device_id, transfer_id, direction)`)
- **v3:** `batches` + `transfers` columns (`original_filename`, `text_preview_optin`, `text_content`, `warning_code`)
- **v4:** `upload_sessions` (resumable `.part` staging checkpoints)
- **v5:** `outbound_offers` (scoped Laptop → Phone offers)

---

## 3. Pre-Upgrade Backup & Manual Rollback Instructions
1. Before v2.0 migration, a timestamped backup of v1.0 runtime config, SQLite DB, and CA certificates was saved under:
   `%LOCALAPPDATA%\SnapLink\backups\v1.0-20261220_140913\`
2. **To roll back to v1.0 without losing received files:**
   - Stop SnapLink cleanly.
   - Switch Git branch to `v1.0-stable` (`git checkout v1.0-stable`).
   - Do **NOT** delete your `Pictures\SnapLink` folder — all received photographs and files remain intact on disk.
   - Optionally restore `config.json`, `snaplink.db`, and `certs/` from `%LOCALAPPDATA%\SnapLink\backups\v1.0-20261220_140913\` back into `%LOCALAPPDATA%\SnapLink\`.

---

## 4. Known Platform & Security Constraints
- **HTTPS Origin Isolation:** Mobile browsers bind `HttpOnly` session cookies and PWA storage per `https://<ip>:<port>` origin. When switching between Home Wi-Fi, Hotspot, and USB Tethering, scan the updated QR code on Windows Overview to authenticate the new origin.
- **Direct USB (AOA) Prerequisites:** Direct USB without TCP/IP is blocked until **Android Studio / Android SDK** (to compile `android/`) and **`pyusb` + `libusb`/WinUSB** binding for the phone's Google AOA accessory PID (`0x18D1:0x2D00`–`0x2D01`) are explicitly installed and verified on hardware.
- **Offline OCR Languages:** Windows 11 built-in `Windows.Media.Ocr` currently runs offline with `en-US` and `en-GB`; additional languages (e.g., Hindi) require installing a Windows OCR language pack or open-source Tesseract `.traineddata`.
- **Unsigned Executables:** Personal-use PyInstaller builds (`SnapLink.exe`) are unsigned and may show a Windows SmartScreen prompt on first launch; do not disable OS security features.
