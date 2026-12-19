# Milestone 5 — Manual Verification Guide (Mobile Camera Application)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - Mobile static routes (`/`, `/pair`, `/css/styles.css`, `/js/*.js`), `Cache-Control: no-store`, zero external CDN URLs, camera-first HTML contract, and `node --check` JS syntax verification (`tests/integration/test_mobile_client_assets.py`).
  - Authenticated binary image transfer, clipboard copy, and desktop UI updates (`tests/integration/test_pairing_and_auth_api.py`, `tests/integration/test_desktop_ui.py`).
- **Manual (requires physical Android phone + Windows 11 laptop):**
  - Live `getUserMedia` camera preview over trusted HTTPS (`SnapLink-CA.crt` installed).
  - Camera switching (front/rear) and torch toggle (on supported hardware).
  - System Camera fallback (`<input capture="environment">`) when live camera is declined or over HTTP testing.
  - Preview → Retake → Capture → Explicit Send → Toast with latency → Automatic return to live camera.
  - Failure retention & retry (e.g., temporarily stopping receiver or toggling airplane mode, pressing Retry without retaking).

---

## Step-by-Step Verification

1. Start SnapLink Desktop (`python -m windows.app.main`) and pair your Android phone via QR (HTTPS enabled, `SnapLink-CA.crt` trusted).
2. **Live Camera Screen:**
   - Confirm `https://<ip>:5050/` opens directly into the live rear camera viewfinder and the top status pill reads **Connected** (`Paired: <Device Name>`).
   - If your device supports multiple cameras and torch, test **Switch** and **Flash** controls.
3. **Capture & Retake:**
   - Tap the shutter button. Confirm **no upload starts automatically**.
   - Tap **Retake** and confirm it discards the preview and returns to the live camera.
4. **Explicit Send & Auto-Return:**
   - Capture another photograph and tap **Send to Windows**.
   - **Expected:** Green toast displays `Copied to Windows clipboard (<N> ms)`, the view automatically returns to the camera screen ready for the next shot, and `Ctrl+V` in MS Paint pastes the upright photograph.
5. **Failure & Retry:**
   - Capture a photo, click **Stop Receiver** on Windows, then tap **Send to Windows** on the phone.
   - **Expected:** The captured photograph stays on the preview screen with an error banner and **Retry Send** button. Click **Start Receiver** on Windows, tap **Retry Send**, and confirm it succeeds without retaking.
6. **System Camera Fallback:**
   - Tap **System Camera**, take a photo with the native Android camera app, confirm it enters the Preview screen, and send it.
