# Milestone 2 (v2.0) — Manual Verification Guide (Gallery, Files, Text/Links, Batch & Smart Folders)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - General-file sanitization (ADS `:`, trailing dots, reserved names, executable flags), smart folder containment, and v3 SQLite schema (`tests/unit/test_v2_sharing_and_storage.py`).
  - Streamed file uploads, SHA-256 verification, warn/deny executable policies, UTF-8 text/link shares, gallery batch `last_image` clipboard policy, and batch failure isolation (`tests/integration/test_v2_sharing_api.py`).
  - Real Windows clipboard tests for `CF_DIB`, `CF_UNICODETEXT` (Unicode + newlines), and `CF_HDROP` (`tests/integration/test_transfer_api_and_clipboard.py`).
- **Manual (requires project owner + Windows 11 + Android phone):**
  - Mobile PWA mode switching (`Camera` → `Gallery` → `Files` → `Text`).
  - Sending multiple gallery photos, a PDF/video/archive file, an executable/script warning check, and pasting Unicode text/links into Notepad.
  - Verifying smart folders (`By Date / File Type`) and **Copy File (`CF_HDROP`)** from the desktop **Transfers** tab into File Explorer.

---

## Step-by-Step Verification

1. Launch `.\.venv\Scripts\python.exe -m windows.app.main`.
2. **Camera Fast-Path Unchanged:** Confirm the phone still opens on **Camera** and `Capture → Send → Auto-return → Ctrl+V in Paint` works identically.
3. **Gallery Sharing:** Switch to **Gallery**, pick 3 photos, keep *Copy last sent image* checked, and tap **Send Gallery Photos**. Confirm progress updates, all 3 save intact, and `Ctrl+V` pastes the 3rd photo.
4. **Universal Files & Batch:** Switch to **Files**, pick a `.pdf` and a `.zip` (and optionally a dummy `.bat`), send them, and verify hashes/sizes match on disk without auto-opening or auto-extracting.
5. **Text & Links:** Switch to **Text**, paste multiline Unicode text or a URL, tap **Send to Windows Clipboard**, and press `Ctrl+V` in Notepad (confirm URL does not auto-open).
6. **Smart Folders & Desktop Transfers Tab:** In desktop **Settings**, change *Smart folder organization* to **By Date / File Type**, send one photo and one PDF, and confirm they land under `YYYY-MM-DD\Images\` and `YYYY-MM-DD\Documents\` while earlier files remain untouched. On the **Transfers** tab, click **Copy File** and press `Ctrl+V` in Windows File Explorer.
