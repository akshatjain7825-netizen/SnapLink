# Manual Verification — Milestone 6 (PWA Installability, Reconnect & Origin Notes)

Verify physical Windows 11 + Android Chrome behavior for Features 12, 13 (Windows discovery), and 14.

## M6-1: Same-Origin Secure PWA Install
1. Open SnapLink on Windows (HTTPS enabled) and trust `SnapLink-CA.crt` on Android (`Settings → Security → Install CA certificate`).
2. Pair and open `https://<laptop-ip>:5050/` in Chrome on Android.
3. Tap the **Install** pill in SnapLink topbar (or Chrome menu → **Add to Home screen / Install app**).
4. Launch **SnapLink** from the Android home screen icon in standalone mode.
5. Confirm Camera view opens cleanly and capturing/sending a photo saves to Windows & copies to clipboard.

## M6-2: Receiver Restart & Reconnection Recovery
1. Keep the mobile app open with a captured photo or queued edit on Preview.
2. Click **Stop Receiver** on SnapLink Windows Overview -> wait 2 seconds -> watch mobile status pill change to **Offline** cleanly without wiping your captured photo or pending edits.
3. Click **Start Receiver** on Windows -> tap the status pill (**Reconnect Now**) OR wait for bounded exponential backoff (up to 30s) -> confirm mobile reconnects to **Connected** and Send succeeds without losing edits or downgrading to HTTP.

## M6-3: Network / Origin Change Documentation
1. Switch laptop from Home Wi-Fi to Phone Hotspot or USB Tethering.
2. Notice SnapLink Windows automatically regenerates its QR URL with the new local IPv4 address.
3. Because browser credentials and PWA origins are bound to `https://<ip>:<port>`, scan the updated QR code shown on Windows Overview to authenticate on the new network origin (automatic seamless cross-IP reconnection without re-scanning requires the native Kotlin companion in Milestone 8).
