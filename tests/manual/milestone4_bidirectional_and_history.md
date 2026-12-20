# Manual Verification — Milestone 4 (Bidirectional Laptop → Phone, History & Re-Copy)

Verify physical Windows 11 + Android phone behavior over local Wi-Fi, Hotspot, or USB tethering.

## M4-1: Laptop → Phone File & Link Delivery
1. Open SnapLink on Windows → switch to **Transfers** tab.
2. Under **Recipients**, check your paired Android phone (or select multiple paired phones).
3. Click **Send File to Phone...** and select a PDF or photo (`report.pdf` or `test.jpg`).
   - Confirm the offer appears immediately in **Outbound Delivery Queue** as `PENDING`.
4. Also type a URL or multi-line note in the text box and click **Send Text / Link to Phone**.
5. On your Android phone mobile UI, watch the **Inbox** tab badge increment (`Inbox (2)`) within ~5 seconds (or tap **Inbox**).
6. Tap **Download** on the file offer:
   - Confirm Android downloads/saves the exact file with the proper filename.
   - Watch SnapLink Windows UI update the offer status to **ACKNOWLEDGED**.
7. Tap **Copy Text** on the text/link offer:
   - Confirm text is copied on Android (and pasting in another app matches exactly) and status updates to **ACKNOWLEDGED**.

## M4-2: Device Isolation (Multiple Paired Phones)
1. Pair a second phone (or keep two phones paired).
2. Send a file specifically to **Phone A** (unchecking Phone B).
3. Confirm **Phone B → Inbox** and **Phone B → History** do NOT show Phone A's file.

## M4-3: Searchable History & One-Click Re-Copy on Windows
1. On Windows SnapLink → **History** tab:
   - Filter by Direction (`Phone → Windows` / `Windows → Phone`) and Type (`Images` / `Files` / `Text` / `Links`), and type a filename into the search box.
2. Click **Re-Copy** on an earlier photo, then press **Ctrl+V** in **Paint** -> confirm exact image pastes.
3. Click **Re-Copy** on an earlier received file, then press **Ctrl+V** in **File Explorer** -> confirm file paste works.
4. Click **Delete...** on a history card and confirm the separate choice between **Remove Record Only** vs **Delete Record & Received File** works safely without deleting unrelated files.
