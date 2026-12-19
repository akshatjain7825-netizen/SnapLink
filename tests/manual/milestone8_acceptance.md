# Milestone 8 — Final 27-Point Acceptance Audit

This checklist maps every criterion in Section 22 of the Master Development Prompt to **observed automated evidence** vs. **manual physical-device checks required from the project owner**.

| # | Acceptance Criterion | Verification Status | Evidence / Manual Check |
| :-: | :--- | :--- | :--- |
| 1 | Windows app launches independently | Automated (`SnapLink.exe` smoke + Qt UI) | Verified `dist/SnapLink/SnapLink.exe` launch & `/api/v1/health` |
| 2 | Receiver runs in background / tray | Automated + Manual tray check | `ReceiverServerManager` + `QSystemTrayIcon` (`milestone3_desktop_app.md`) |
| 3 | Phone scans QR code & pairs | Automated API + Manual phone scan | `test_pairing_and_auth_api.py` + `milestone4_pairing_https.md` |
| 4 | Multiple phones can be paired | Automated + Manual 2-phone check | `test_reliability_and_concurrency.py` (4 concurrent paired phones) |
| 5 | Paired devices persist after restart | Automated (`DeviceStore` SQLite reload) | `test_security_pairing.py` |
| 6 | Revocation blocks subsequent transfers | Automated (`401` immediate rejection) | `test_pairing_and_auth_api.py` |
| 7 | Mobile camera works on target Android | Manual physical Android check | `milestone5_mobile_camera.md` |
| 8 | Capture, preview & retake work | Automated asset/JS check + Manual | `test_mobile_client_assets.py` + `milestone5_mobile_camera.md` |
| 9 | Basic editing without quality loss | Automated Node JS math + Manual | `test_mobile_editor_logic.py` + `milestone6_image_editing.md` |
| 10 | Photos uploaded only after Send | Verified in `app.js` + Manual | `captureBtn` only enters preview; `sendBtn` triggers upload |
| 11 | Unedited photos preserve original bytes | Automated byte-for-byte assertion | `test_upload_endpoint_preserves_original_bytes_and_validates` |
| 12 | Saved automatically to configured folder | Automated atomic save checks | `test_storage_files.py`, `test_desktop_ui.py` |
| 13 | Actual photo copied to Windows clipboard | Automated real `win32clipboard` `CF_DIB` | `test_real_windows_clipboard_cf_dib_round_trip` (`BypassSandbox`) |
| 14 | `Ctrl+V` pastes photo into MS Paint | Manual Windows desktop check | `milestone2_image_pipeline.md` |
| 15 | Non-intrusive notification appears | Manual Windows tray toast check | `TrayNotifier` (`milestone3_desktop_app.md`) |
| 16 | Mobile receives accurate ack | Automated + Manual | `POST /api/v1/transfers` JSON (`200` vs `207`) |
| 17 | Mobile returns to camera after success | Verified in `app.js` + Manual | `returnToCamera()` on `outcome.isFullSuccess` |
| 18 | Failed transfers retain photo for retry | Automated `207→200` + Manual | `test_upload_endpoint_partial_success_207_and_retry_200` |
| 19 | Common Wi-Fi transfer works | Manual physical Android check | `milestone1_connectivity.md`, `milestone7_reliability_benchmarks.md` |
| 20 | Mobile hotspot transfer works | Manual physical Android check | `milestone1_connectivity.md`, `milestone7_reliability_benchmarks.md` |
| 21 | USB tethering transfer works | Manual physical Android check | `milestone1_connectivity.md`, `milestone7_reliability_benchmarks.md` |
| 22 | Core works without internet access | Automated (`localhost` + zero CDNs) + Manual | `test_mobile_camera_routes_and_offline_assets` |
| 23 | Actual transfer duration displayed | Automated JS + Manual | `performance.now()` toast & desktop timing status |
| 24 | Benchmarked against `< 1 s` target | Automated loopback benchmark + Manual | `docs/testing.md` (`36.6 ms`–`456.1 ms` loopback) |
| 25 | Concurrent transfers don't corrupt state | Automated 4-phone concurrency + lock test | `test_concurrent_https_phones_serialize_clipboard_and_recover_from_restart` |
| 26 | No paid service required | Verified across dependency audit | `docs/THIRD_PARTY_NOTICES.md` |
| 27 | Standalone `.exe` tested on Windows 11 | Automated smoke launch check | `dist/SnapLink/SnapLink.exe` verified in Milestone 8 |
