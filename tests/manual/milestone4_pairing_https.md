# Milestone 4 — Manual Verification Guide (QR Pairing, Trusted HTTPS & Revocation)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - Expiring single-use pairing tokens, SQLite persistence across restarts, DPAPI-backed HMAC verifier, QR PNG generation, and dynamic SAN certificate re-issuance (`tests/unit/test_security_pairing.py`).
  - Live HTTPS `uvicorn` server verified against `SnapLink-CA.crt`, pairing flow, multi-device cookies, CSRF header guard, and immediate revocation (`tests/integration/test_pairing_and_auth_api.py`).
- **Manual (requires project owner + physical Android phone(s)):**
  - Installing `SnapLink-CA.crt` on Android for trusted HTTPS.
  - Scanning the QR code on the Windows Overview screen with an Android phone.
  - Approving pairing in the Windows confirmation dialog.
  - Verifying persistence across Windows app restart and blocking upon device revocation.

---

## Step-by-Step Verification

1. **Launch SnapLink Desktop:**
   ```powershell
   .\.venv\Scripts\Activate.ps1
   python -m windows.app.main
   ```
2. **Install Local CA Certificate on Android (One-Time Setup):**
   - In **Settings**, click **Export CA Certificate...** and save `SnapLink-CA.crt` (or open `https://<your-ip>:5050/ca.crt` on your phone).
   - On Android: **Settings → Security → Encryption & credentials → Install a certificate → CA certificate** and select `SnapLink-CA.crt`.
3. **Scan QR & Pair:**
   - Point your Android camera / QR scanner at the QR code on the **Overview** tab.
   - Open the `https://<ip>:5050/pair?token=...` link in Chrome.
   - Confirm there is no certificate warning (lock icon / trusted HTTPS), enter a device name, and tap **Request Pairing**.
   - Click **Yes** on the Windows **Approve Device Pairing** prompt.
4. **Verify Persistence & Multi-Device:**
   - Send a photo from the paired phone; confirm it saves and copies to clipboard without further approval prompts.
   - Exit SnapLink completely and relaunch `python -m windows.app.main`. Reload the phone page and confirm it remains paired (`Paired: <Name>`).
   - (Optional) Pair a second Android phone and verify both appear in the **Devices** tab.
5. **Verify Revocation:**
   - Open **Devices**, click **Revoke** on the phone, and try sending a photo from that phone.
   - **Expected:** The upload fails with `401` ("not paired or has been revoked").
