# Milestone 3 — Manual Verification Guide (Windows Desktop Application)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - Config JSON persistence, clamping, and secret redaction (`tests/unit/test_config.py`).
  - Background Uvicorn server lifecycle & port-conflict handling (`tests/unit/test_server_manager.py`).
  - PySide6 `MainWindow` construction, queued Qt signal updates on real HTTP upload, EXIF preview loading, and settings persistence (`tests/integration/test_desktop_ui.py`).
- **Manual (requires project owner on Windows 11 desktop):**
  - Visual dark-mode inspection, system tray minimize/restore, interactive Windows tray notifications, and clicking **Open Destination Folder** / **Open Latest Photograph**.

---

## Step-by-Step Verification

1. Launch the standalone desktop application:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m windows.app.main
   ```
2. **Overview Page:** Confirm status shows **Running** (green), listening port is `5050`, and your active Wi-Fi/tethering URL appears.
3. **Transfer & Notification:** Send a photograph from `http://127.0.0.1:5050/` or your Android phone:
   - Confirm a non-intrusive Windows notification appears without stealing focus.
   - Confirm the thumbnail preview and `Save: ok | Clipboard: ok` appear in **Overview** and **Received Photos**.
   - Press `Ctrl+V` in MS Paint to confirm clipboard copy still works from the desktop app.
4. **System Tray:** Click the window **Close (`X`)** button and confirm SnapLink minimizes to the Windows system tray rather than exiting. Double-click the tray icon to restore, then test **Exit** from the tray menu to verify clean shutdown.
