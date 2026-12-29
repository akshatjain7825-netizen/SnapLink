# SnapLink v2.0 Acceptance Checklist

| # | Feature | Modules | Automated / Build Evidence | Status |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Camera Capture & Sharing | `CameraCaptureScreen.kt`, `SnapLinkApiClient.kt`, `server.py` | APK build + backend API tests | **Built** (Physical camera pending) |
| 2 | Gallery Sharing (Single & Multi) | `MainActivity.kt` (Photo Picker), `v2_router.py` | `test_v2_sharing_api.py` + APK build | **Passed (backend)** / Physical pending |
| 3 | Universal File Sharing | `MainActivity.kt` (SAF), `share_service.py`, `files.py` | `test_v2_sharing_api.py`, `test_v2_sharing_and_storage.py` | **Passed (backend)** / Physical pending |
| 4 | Text & Link Sharing | `HomeScreen.kt`, `share_service.py`, `windows_clipboard.py` | `test_v2_sharing_api.py` | **Passed (backend)** / Physical pending |
| 5 | Laptop → Phone Transfer | `outbound_service.py`, `TransfersScreen.kt`, `HomeScreen.kt` | `test_v2_outbound_and_history.py` | **Passed (backend)** / Physical pending |
| 6 | Batch File Transfer | `SnapLinkViewModel.kt`, `share_service.py` | `test_v2_sharing_api.py` | **Passed (backend)** / Physical pending |
| 7 | Document Scanner & Perspective Warp | `DocumentProcessor.kt`, `DocumentStudioScreens.kt`, `document_studio.py` | `test_v2_scanner.py` + APK build | **Passed (backend)** / Physical pending |
| 8 | Offline OCR (On-Device) | `DocumentProcessor.kt` (ML Kit Latin), `ocr_service.py` | `test_v2_ocr_and_pdf.py` + APK build | **Passed (backend)** / Physical pending |
| 9 | Multi-Page PDF Creator | `DocumentProcessor.kt` (`PdfDocument`), `pdf_service.py` | `test_v2_ocr_and_pdf.py` + APK build | **Passed (backend)** / Physical pending |
| 10 | Image Annotation & Flattened Blur | `DocumentStudioScreens.kt`, `DocumentProcessor.kt`, `mobile/js/editor.js` | `test_mobile_editor_logic.py` + APK build | **Passed (web)** / Physical pending |
| 11 | Transfer History & Search | `HistoryScreen.kt`, `history_service.py`, `transfer_registry.py` | `test_v2_outbound_and_history.py`, `test_v2_migrations_and_idempotency.py` | **Passed (backend)** / Physical pending |
| 12 | Re-Copy Previous Transfers | `HistoryScreen.kt`, `history_service.py`, `windows_clipboard.py` | `test_v2_outbound_and_history.py` | **Passed (backend)** / Physical pending |
| 13 | PWA Home-Screen Installation | `mobile/manifest.webmanifest`, `mobile/sw.js` | `test_v2_pwa_and_discovery.py`, `test_mobile_client_assets.py` | **Passed (automated)** |
| 14 | Automatic Device Discovery | `mdns_advertiser.py`, `ReceiverDiscovery.kt`, `v2_router.py` | `test_v2_pwa_and_discovery.py`, `test_network_discovery.py` | **Passed (backend)** / Physical pending |
| 15 | Automatic Reconnection | `SnapLinkViewModel.kt`, `ReceiverDiscovery.kt`, `mobile/js/app.js` | `test_v2_core_upgrade.py` + APK build | **Passed (web)** / Physical pending |
| 16 | QR & Barcode Scanner | `QrScannerScreen.kt` (ML Kit), `barcode_service.py` | `test_v2_barcode.py` + APK build | **Passed (backend)** / Physical pending |
| 17 | Smart Folder Organization | `organizer.py`, `files.py` | `test_v2_sharing_and_storage.py` | **Passed (automated)** |
| 18 | Custom Keyboard Shortcuts | `windows/app/ui/shortcuts.py`, `main_window.py` | `test_v2_clipboard_sync_and_shortcuts.py` | **Passed (automated)** |
| 19 | Resumable Large File Transfers | `resumable_service.py`, `SnapLinkApiClient.kt` | `test_v2_resumable_uploads.py` | **Passed (backend)** / Physical pending |
| 20 | Clipboard Synchronization | `clipboard_sync.py`, `SnapLinkViewModel.kt` | `test_v2_clipboard_sync_and_shortcuts.py` | **Passed (backend)** / Physical pending |
| 21 | Unified Native Android App (Compose) | `android/` (5-tab Material 3 UI) | Gradle `testDebugUnitTest assembleDebug` | **Built** (Physical pending) |
| 22 | Integrated Seamless QR Pairing | `pairing.py`, `certs.py`, `TlsPinning.kt`, `QrScannerScreen.kt` | `test_security_pairing.py`, `test_pairing_and_auth_api.py`, `QrPairingPayloadTest.kt` | **Passed (automated)** / Physical pending |
| 23 | Professional Mobile UI/UX | `Theme.kt`, `Home/Transfers/Tools/History/SettingsScreen.kt` | Compose build verified | **Built** (Physical pending) |

### Deferred Features (Removed from Active `v2`)
- **Direct USB without TCP/IP (AOA):** Removed cleanly from active `v2` (recoverable at Git tag `checkpoint/v2-before-usb-removal`). USB Tethering over ordinary HTTPS remains supported.
- **Phone as live Windows webcam:** Deferred to v3.0.
- **Internet-based remote transfers:** Out of scope for local-first v2.0.
