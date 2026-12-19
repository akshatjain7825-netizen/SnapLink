# SnapLink — Troubleshooting Guide

---

## 1. Phone Cannot Reach SnapLink Over Wi-Fi, Hotspot, or USB Tethering

### Windows Defender Firewall (Public Profile)
When you connect to a phone's **Mobile Hotspot** or enable **USB Tethering**, Windows 11 often classifies the new network adapter as a **Public** network and blocks inbound TCP port `5050`.
- **Check:** Ensure SnapLink shows **Running** and look at the URL printed under **Overview → Active interfaces**.
- **Fix:** Allow inbound access for SnapLink / Python on the trusted local network via **Windows Security → Firewall & network protection → Allow an app through firewall**, or switch the hotspot/tethering adapter profile to **Private** in Windows Network Settings. Do **not** turn off Windows Defender Firewall globally.

### Router Client / AP Isolation
Guest Wi-Fi networks, campus Wi-Fi, and corporate routers often enable **AP / Client Isolation**, which blocks device-to-device LAN traffic even when both devices are on the same SSID.
- **Fix:** Switch to a home/private Wi-Fi network, use **Android Mobile Hotspot**, or use **Android USB Tethering**.

### USB Tethering Not Appearing
- Confirm you are using a USB **data** cable (not charge-only).
- Enable **Settings → Network & internet → Hotspot & tethering → USB tethering** on Android.
- Wait ~5–10 seconds for Windows to initialize the RNDIS/NCM adapter; SnapLink's interface monitor automatically refreshes every 10 seconds (or click **Refresh Interfaces**).

---

## 2. Live Camera Preview Unavailable on Android Browser

- **Symptom:** Mobile screen shows *"Live browser camera requires trusted HTTPS"* or permission denied.
- **Cause:** `getUserMedia()` requires a trusted `https://` origin.
- **Fix:**
  1. Ensure **Use trusted local HTTPS** is checked in SnapLink Desktop **Settings**.
  2. Install `SnapLink-CA.crt` once in Android's User CA store (`docs/deployment.md`).
  3. Confirm browser camera permission is allowed for the site, or tap **System Camera** as an immediate fallback.

---

## 3. Phone Asks to Re-Pair After Switching Networks

- **Cause:** Browser cookies (`snaplink_device`) are strictly scoped to the origin (`https://<ip>:5050`). Moving from home Wi-Fi (`192.168.x.x`) to USB tethering (`192.168.42.x`) or Hotspot (`10.x.x.x`) changes the IP origin.
- **Fix:** Scan the updated QR code on the SnapLink **Overview** screen to authorize the new network origin.

---

## 4. Photo Saved to Disk, But Clipboard Copy Failed (`HTTP 207`)

- **Cause:** Another Windows application momentarily held `OpenClipboard()`, or SnapLink is running outside the interactive desktop session.
- **Fix:** Tap **Retry Clipboard Copy** on the phone—SnapLink retries only the clipboard step using the already-saved file without creating a duplicate photograph on disk.

---

## 5. Port `5050` Already in Use

- **Symptom:** Receiver status shows `Error: Port 5050 on 0.0.0.0 is already in use`.
- **Fix:** Change **Listening port** in **Settings** (e.g., `5055`), click **Save & Apply Settings**, and rescan the updated QR code.

---

## 6. Logs & Diagnostics Location

SnapLink writes rotating local logs (with secrets/tokens redacted) to:
```text
%LOCALAPPDATA%\SnapLink\logs\snaplink.log
```
