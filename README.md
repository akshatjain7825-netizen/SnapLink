# SnapLink v2.0

**Zero-cloud, local-first Android ↔ Windows 11 productivity bridge, document studio, and instant clipboard utility.**

SnapLink v2.0 unites a **native Kotlin + Jetpack Compose + Material 3 Android app** (primary mobile experience), a **Python + PySide6 Windows 11 desktop receiver**, and an **optional Web/PWA alternative** — 100% locally over Wi-Fi, Mobile Hotspot, local Ethernet/Wi-Fi LAN, or USB Tethering (ordinary HTTPS networking).

```text
Scan Laptop QR → Verify & Approve on Windows → Connected Native App → Capture / Share / Scan → Auto-Save & Clipboard
```

---

## Key Features

- **Unified Native Android App (`android/`):**
  - Jetpack Compose + Material 3 dark-first UI with 5 bottom-navigation tabs (**Home**, **Transfers**, **Tools**, **History**, **Settings**).
  - **Seamless 1-Scan QR Pairing:** Integrated CameraX + offline ML Kit QR scanner reads the laptop's pairing URL and certificate fingerprints directly — no external scanner, no URL pasting, no routine manual CA import.
  - **Automatic Discovery & Reconnection:** Android `NsdManager` (`_snaplink._tcp.`) + `ConnectivityManager` callbacks handle changing local IPs and Wi-Fi ↔ hotspot switches.
  - **Original-Quality Sharing:** CameraX capture (preview, retake, rotate, auto-return), Android photo picker (single/multi), universal SAF file sharing, text/link sharing, Android system Share-sheet integration, laptop-to-phone inbox, batch transfers, and chunked resumable uploads (`>= 4 MiB`).
  - **On-Device Document Studio:** Perspective-correcting Document Scanner (4-corner drag + filters), bundled offline English OCR (ML Kit), multi-page PDF Creator (`PdfDocument`), Image Annotator with flattened irreversible pixelation/blur redactions, and general QR/barcode scanner.
- **Windows 11 Desktop Receiver (`windows/`):**
  - Preserves existing FastAPI/Uvicorn HTTPS receiver, atomic storage, smart folder organization, `CF_DIB` / `CF_UNICODETEXT` / `CF_HDROP` clipboard actions, opt-in clipboard sync, transfer history & re-copy, custom keyboard shortcuts, system tray notifications, SQLite persistence, and standalone PyInstaller executable packaging.
- **Optional Web/PWA (`mobile/`):** Retained as an alternative browser client reusing the same `/api/v1/*` and `/api/v2/*` backend endpoints.
- **Security & Trust Model:** Pure-Python ECDSA Local Root CA (`SnapLink-CA.crt`) with dynamic SAN certificates, QR-bootstrapped leaf & CA SHA-256 fingerprint pinning, AndroidKeyStore AES-256-GCM encrypted credentials, DPAPI-protected Windows secrets, expiring single-use pairing tokens, desktop approval dialog, strict per-`device_id` revocation, zero telemetry, and zero paid/cloud services.

---

## Supported Connectivity & Scope

| Mode | Status |
| :--- | :--- |
| Same Wi-Fi network (HTTPS) | **Supported** |
| Mobile hotspot (HTTPS) | **Supported** |
| Local Ethernet / Wi-Fi LAN (HTTPS) | **Supported** |
| USB tethering (ordinary HTTPS over TCP/IP) | **Supported** |
| Direct USB AOA (without TCP/IP) | **Deferred** (removed from active `v2`; recoverable at Git tag `checkpoint/v2-before-usb-removal`) |
| Live webcam / internet-wide remote transfers | **Deferred** (out of scope for v2.0) |

---

## Quick Start

### Windows Desktop Receiver (From Source)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m windows.app.main
```

### Standalone Windows Executable (`SnapLink.exe`)

```powershell
pyinstaller --clean --noconfirm windows/packaging/SnapLink.spec
```

Outputs a self-contained `--onedir` distribution at `dist/SnapLink/SnapLink.exe`. Personal-use builds are unsigned and may show a Windows SmartScreen prompt on first launch; do not disable OS security features.

### Native Android App (`android/`)

Requires **JDK 17** and **Android SDK 35** (uses bundled Gradle Wrapper `8.7`, AGP `8.6.1`, Kotlin `1.9.24`, `android.useAndroidX=true`).

```powershell
cd android
$env:JAVA_HOME = "<path-to-jdk-17>"
.\gradlew.bat testDebugUnitTest assembleDebug --no-daemon
```

APK output: `android/app/build/outputs/apk/debug/app-debug.apk`.

---

## Seamless QR Pairing

1. Start **SnapLink** on Windows 11.
2. Open **SnapLink** on Android and tap **Connect Device**.
3. Scan the QR code displayed on Windows **Overview**.
4. Approve the pairing prompt on Windows.
5. Android verifies the certificate fingerprints, saves the credential in Android Keystore, and returns to the connected **Home** screen.

---

## Documentation

- [SnapLink v2.0 Acceptance Checklist](docs/ACCEPTANCE_CHECKLIST_v2.md)
- [System Architecture](docs/architecture.md)
- [Transfer & Pairing Protocol (`v1.0`, `v2.0`)](docs/protocol.md)
- [Security & Privacy Plan](docs/security.md)
- [Deployment & Local HTTPS Setup](docs/deployment.md)
- [Testing & Benchmark Report](docs/testing.md)
- [Troubleshooting Guide](docs/troubleshooting.md)
- [Third-Party Licenses & Notices](docs/THIRD_PARTY_NOTICES.md)

## Automated Tests

```powershell
# Windows Python suite
python -m pytest -q

# Android JVM unit tests
cd android; .\gradlew.bat testDebugUnitTest --no-daemon
```

## License

[MIT License](LICENSE)
