# Manual Verification — Milestone 3 (Resumable Chunked Uploads)

These checks verify physical Android phone behavior over local Wi-Fi/Hotspot/USB tethering, especially large-file interruption recovery and receiver restart continuity.

## Prerequisites
1. Windows receiver running with paired Android phone.
2. Prepare a large test file (>= 10 MB, e.g., a screen recording MP4 or ZIP archive) on the Android phone.

## Test Cases

### M3-1: Single Gallery Photo (Regression Fix Check)
1. On phone mobile web UI, switch to **Gallery**.
2. Select **1 photo** and tap **Send**.
3. **Expected:** Transfers cleanly (`200`), saves to `Pictures/SnapLink`, copies to Windows clipboard if checkbox enabled, and never shows `"Missing X-SnapLink-Protocol security header."`.

### M3-2: Large File Upload Interrupted Mid-Transfer & Resumed
1. On phone mobile web UI, switch to **Files**.
2. Select a `>= 10 MB` file and tap **Send**.
3. Watch the progress bar climb past ~40%.
4. Temporarily toggle Airplane Mode / disconnect Wi-Fi on the phone for 2 seconds, OR click **Stop Server** in SnapLink Windows Overview and then **Start Server** again (or fully close & relaunch SnapLink on Windows).
5. **Expected during outage:** Phone shows a resumable retry error (`"Connection interrupted while uploading chunk. Tap Retry to resume from checkpoint."` or timeout) and retains the pending file item + `transferId`/`sessionId`.
6. Reconnect phone Wi-Fi / wait for receiver to come back online, then tap **Retry Failed Items**.
7. **Expected on resume:** Progress bar resumes from the previously acknowledged server offset (~40%) instead of restarting from `0%`, completes to `100%`, and shows confirmation toast.
8. **Integrity check on Windows:** Confirm the saved file inside `Pictures\SnapLink\Documents` / `Videos` / `Other` has the exact original byte count and matches the original SHA-256, with zero duplicate copies and `.snaplink_staging/` empty.

### M3-3: Explicit Cancel Cleanup
1. Start sending a `>= 10 MB` file from **Files**.
2. Tap **Cancel** mid-upload.
3. **Expected:** Upload aborts immediately and any temporary `.part` file inside `Pictures\SnapLink\.snaplink_staging\` is removed.
