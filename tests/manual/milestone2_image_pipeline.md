# Milestone 2 — Manual Verification Guide (Image Upload & MS Paint Paste)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - Filename sanitization, traversal prevention, and atomic disk writes (`tests/unit/test_storage_files.py`).
  - JPEG/PNG/WEBP validation, size/checksum/MIME validation, and decompression-bomb limits (`tests/unit/test_image_validator.py`).
  - Idempotency, partial-success retry without duplicate files, and concurrent thread safety (`tests/unit/test_transfer_coordinator.py`).
  - Binary `POST /api/v1/transfers` integration + **real Windows `win32clipboard` `CF_DIB` round-trip** with EXIF orientation check (`tests/integration/test_transfer_api_and_clipboard.py`).
- **Manual (requires project owner on Windows 11 + Android phone):**
  - Interactive `Ctrl+V` paste verification in **MS Paint** (and optionally Word/ChatGPT).
  - Sending a real camera photo from the Android browser via the Milestone 2 test page.

---

## Step-by-Step Verification

1. Start the Milestone 2 receiver:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m windows.app.main_poc
   ```
   Note the printed **Save Folder** (defaults to `C:\Users\<user>\Pictures\SnapLink`).

2. Open `http://127.0.0.1:5050/` on Windows (or `http://<your-wifi-ip>:5050/` on your Android phone).

3. Under **Binary Photo Upload (Save + Clipboard)**:
   - Tap **Capture or Select Photo** and take/pick a photograph.
   - Tap **Send Photo to Windows Clipboard**.

4. Verify:
   - The mobile page displays **Saved & Copied to Clipboard**, the saved filename, image dimensions, `save=ok, clip=ok`, and total measured round-trip duration.
   - Open your `Pictures\SnapLink` folder and confirm the saved file exists and matches the original quality.
   - Open **MS Paint** (`mspaint.exe`) on Windows 11 and press **`Ctrl+V`**.
   - **Expected:** The actual photograph pastes directly onto the Paint canvas (upright if portrait EXIF), not a filename or text string.
