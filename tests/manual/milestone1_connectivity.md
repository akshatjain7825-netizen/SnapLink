# Milestone 1 — Manual Connectivity Test Guide

## Automated vs. Manual Verification Boundary

- **Automated (verified by `pytest`):**
  - Network interface filtering, virtual/VPN exclusion, and priority sorting (`tests/unit/test_network_discovery.py`).
  - FastAPI health check, message validation, static mobile page serving, and real Uvicorn TCP/HTTP localhost round-trip latency (`tests/integration/test_poc_api.py`).
- **Manual (requires project owner + physical Android phone):**
  - Windows browser localhost visual & interactive check.
  - Physical Android phone over **Common Wi-Fi**.
  - Physical Android phone over **Mobile Hotspot**.
  - Physical Android phone over **USB Tethering**.

---

## Pre-Flight: Start the Milestone 1 Receiver

From the `SnapLink` root folder:

```powershell
.\.venv\Scripts\Activate.ps1
python -m windows.app.main_poc
```

The terminal prints one or more discovered URLs such as `http://10.35.183.35:5050/`.

> **Windows Firewall Note:** On first run—especially when switching to a Mobile Hotspot or USB Tethering adapter—Windows Defender Firewall may show a prompt for Python (`Private` / `Public` networks) or classify the new adapter as a `Public` network and block inbound TCP port `5050`. Approve the Python prompt only on trusted local networks, or consult `docs/security.md` rather than disabling the firewall globally.

---

## Test 1 — Windows Localhost

1. Open `http://127.0.0.1:5050/` in Chrome or Edge on the Windows 11 laptop.
2. Confirm the top-right status badge shows **Connected** (green) and `Health RTT` populates.
3. Click **Send Test Message**.
4. **Expected:** `Server Acknowledgement` panel appears with a 32-char `Message ID`, `Server Time`, `Client IP Seen: 127.0.0.1`, echoed text, and `total` round-trip latency (typically `< 20 ms`).

---

## Test 2 — Physical Android Phone over Common Wi-Fi

1. Connect both the Windows 11 laptop and the Android phone to the same Wi-Fi router (note: guest Wi-Fi networks with AP/client isolation block peer-to-peer local connections).
2. Restart or check `main_poc` output for the `[wifi]` IPv4 URL (e.g., `http://10.35.183.35:5050/`).
3. Open that exact URL in Chrome on the Android phone.
4. Tap **Ping Health** and then **Send Test Message**.
5. **Expected:** Status turns **Connected**, echoed message appears, and total RTT is displayed in milliseconds. Record the measured RTT.

---

## Test 3 — Physical Android Phone over Mobile Hotspot

1. Turn on **Mobile Hotspot** on the Android phone.
2. Connect the Windows 11 laptop to the phone's hotspot Wi-Fi.
3. Restart `python -m windows.app.main_poc` so it prints the new hotspot-assigned `[wifi]` IPv4 address.
4. Open the new `http://<hotspot-ip>:5050/` URL on the Android phone's browser.
5. Tap **Ping Health** and **Send Test Message**.
6. **Expected:** Connection succeeds without internet access required; record measured RTT.

---

## Test 4 — Physical Android Phone over USB Tethering

1. Connect the Android phone to the Windows 11 laptop using a USB **data** cable (not charge-only).
2. On Android: **Settings → Network & internet → Hotspot & tethering → USB tethering** (enable).
3. Wait 3–5 seconds for Windows to initialize the RNDIS/NCM USB network adapter, then run `python -m windows.app.main_poc`.
4. Note the `[usb_tethering]` (or newly added `[ethernet]`) URL printed in the terminal (e.g., `http://192.168.42.x:5050/`).
5. Open that URL in Chrome on the Android phone and tap **Send Test Message**.
6. **Expected:** Connection succeeds over the USB TCP/IP link; record measured RTT.
