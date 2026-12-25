# SnapLink v2.0 Acceptance Checklist

| # | Feature | Primary Code Modules | Automated Test Evidence | Status |
| :--- | :--- | :--- | :--- | :--- |
| Baseline | v1 Camera → Save → Clipboard & `/api/v1/*` | `server.py`, `transfer_coordinator.py`, `windows_clipboard.py`, `mobile/js/app.js` | `test_transfer_api_and_clipboard.py`, `test_v2_core_upgrade.py`, `test_desktop_ui.py` | **PASSED** (Automated + Live Win32) |
| 1 | Gallery Sharing (single, multi, edit single) | `mobile/js/share.js`, `v2_router.py` | `test_v2_sharing_api.py` (`test_single_gallery_photo_...`, `test_gallery_batch_...`) | **PASSED** (Automated; manual phone pending M5+ edits) |
| 2 | Universal File Sharing & Smart Limits | `share_service.py`, `files.py`, `mobile/js/share.js` | `test_v2_sharing_api.py`, `test_v2_sharing_and_storage.py` | **PASSED** (Automated) |
| 3 | Text & Link Sharing (`CF_UNICODETEXT`) | `share_service.py`, `windows_clipboard.py` | `test_v2_sharing_api.py`, `test_real_windows_clipboard_unicode_text_and_file_drop` | **PASSED** (Automated + Live Win32) |
| 4 | Laptop → Phone Transfer + Inbox Auto-Copy | `outbound_service.py`, `v2_router.py`, `mobile/js/inbox.js`, `main_window.py` | `test_v2_outbound_and_history.py` | **PASSED** (Automated; manual phone check in `milestone4/7`) |
| 5 | Batch File Transfer & Failure Isolation | `share_service.py`, `transfer_registry.py`, `mobile/js/share.js` | `test_v2_sharing_api.py` | **PASSED** (Automated) |
| 6 | Document Scanner & Perspective Warp | `document_studio.py`, `mobile/js/scanner.js`, `mobile/js/studio.js` | `test_v2_scanner.py`, `test_v2_ocr_and_pdf.py` | **PASSED** (Automated) |
| 7 | Offline OCR (Windows WinRT + Tesseract) | `ocr_service.py`, `v2_router.py`, `mobile/js/studio.js` | `test_v2_ocr_and_pdf.py` (`test_offline_ocr_...`) | **PASSED** (Automated on live Windows 11 OCR) |
| 8 | Multi-Page PDF Creator | `pdf_service.py`, `v2_router.py`, `mobile/js/studio.js` | `test_v2_ocr_and_pdf.py` (`PySide6.QtPdf` verified) | **PASSED** (Automated) |
| 9 | Image Annotation & Privacy Blur/Redaction | `mobile/js/editor.js`, `mobile/js/app.js` | `test_mobile_editor_logic.py` (Node pixel & transform test) | **PASSED** (Automated; manual export check in `milestone5`) |
| 10 | Persistent Searchable Transfer History | `history_service.py`, `transfer_registry.py`, `mobile/js/history.js`, `main_window.py` | `test_v2_outbound_and_history.py`, `test_v2_migrations_and_idempotency.py` | **PASSED** (Automated) |
| 11 | One-Click Re-Copy to Windows Clipboard | `history_service.py`, `windows_clipboard.py`, `main_window.py` | `test_v2_outbound_and_history.py` | **PASSED** (Automated) |
| 12 | Installable PWA & Static Shell Cache | `mobile/manifest.webmanifest`, `mobile/sw.js`, `server.py` | `test_v2_pwa_and_discovery.py`, `test_mobile_client_assets.py` | **PASSED** (Automated; Android install manual step in `milestone6`) |
| 13 | Local Discovery (Windows mDNS + NsdManager src) | `mdns_advertiser.py`, `v2_router.py`, `android/.../NsdDiscoveryClient.kt` | `test_v2_pwa_and_discovery.py`, `test_network_discovery.py` | **PARTIAL** (Windows mDNS/discovery passed; Android APK uncompiled) |
| 14 | Bounded Reconnection & Origin Recovery | `mobile/js/app.js`, `mobile/index.html` | `test_v2_core_upgrade.py`, `test_mobile_client_assets.py` | **PASSED** (Automated; physical network switch in `milestone6`) |
| 15 | QR & Barcode Scanner (QR, Code128, EAN-13) | `barcode_service.py`, `mobile/js/studio.js` | `test_v2_barcode.py`, `test_v2_ocr_and_pdf.py` | **PASSED** (Automated) |
| 16 | Smart Folder Organization & Containment | `organizer.py`, `files.py`, `main_window.py` | `test_v2_sharing_and_storage.py` | **PASSED** (Automated) |
| 17 | Custom Keyboard Shortcuts & Global Hotkeys | `windows/app/ui/shortcuts.py`, `main_window.py` | `test_v2_clipboard_sync_and_shortcuts.py` | **PASSED** (Automated; global Win32 hotkey manual check in `milestone7`) |
| 18 | Resumable Chunked Large File Transfers | `resumable_service.py`, `migrations.py` (v4), `mobile/js/uploader.js`, `share.js` | `test_v2_resumable_uploads.py` | **PASSED** (Automated across restart/conflict/expiry/quota) |
| 19 | Direct USB Data Transfer (No TCP/IP) | `usb_protocol.py`, `usb_adapter.py`, `usb_aoa_host.py`, `android/.../UsbAccessoryTransport.kt` | `test_v2_usb_protocol_and_adapter.py` (Windows protocol & adapter passed) | **BLOCKED** (Android SDK & WinUSB/`pyusb` physical hardware check pending approval) |
| 20 | Opt-In Selected-Peer Clipboard Sync | `clipboard_sync.py`, `windows_clipboard.py`, `mobile/js/inbox.js` | `test_v2_clipboard_sync_and_shortcuts.py` | **PASSED** (Automated; physical phone sync in `milestone7`) |
