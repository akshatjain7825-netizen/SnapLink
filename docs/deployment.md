# SnapLink — Deployment, Installation & HTTPS Guide

---

## 1. Running the Standalone Windows Executable

The packaged build lives in `dist/SnapLink/` (`--onedir` format, bundling Python, PySide6, FastAPI/Uvicorn, Pillow, PyWin32, and the `mobile/` web client—no separate Python installation required on the target Windows 11 machine).

1. Copy the entire `dist/SnapLink/` folder (keeping `SnapLink.exe` and `_internal/` together) to your desired location (for example `C:\Apps\SnapLink\`).
2. Double-click `SnapLink.exe`.
3. **Windows SmartScreen Notice (Unsigned Personal Build):**
   - Because personal-use releases do not pay for commercial EV/OV code-signing certificates, Windows Defender SmartScreen may display *"Windows protected your PC"*.
   - Click **More info** → **Run anyway**. Do **not** disable SmartScreen or Windows Defender globally.
4. Runtime configuration, SQLite paired devices (`snaplink.db`), DPAPI-protected local CA keys, and rotating logs are stored in `%LOCALAPPDATA%\SnapLink\`. Received photographs default to `%USERPROFILE%\Pictures\SnapLink`.

---

## 2. Building the Standalone Executable from Source

```powershell
.\.venv\Scripts\Activate.ps1
.\scripts\build_windows.ps1
```

This generates `windows/resources/snaplink.ico` and builds `dist/SnapLink/SnapLink.exe` using [SnapLink.spec](../windows/packaging/SnapLink.spec).

---

## 3. Trusted Local HTTPS Setup on Android (One-Time)

Mobile browsers block live camera access (`navigator.mediaDevices.getUserMedia`) on non-HTTPS LAN IPs and reject self-signed leaf warnings for persistent secure cookies. SnapLink solves this locally without external tools or paid certificates:

1. In SnapLink Desktop, open **Settings** and click **Export CA Certificate...** (saves `SnapLink-CA.crt`, containing only the public Root CA certificate—never the private key).
2. Transfer `SnapLink-CA.crt` to your Android phone (or open `https://<laptop-ip>:5050/ca.crt` in Android Chrome).
3. On Android: **Settings → Security → Encryption & credentials → Install a certificate → CA certificate** and choose `SnapLink-CA.crt`.
4. Scan the pairing QR code on the SnapLink **Overview** screen and tap **Yes** on Windows when prompted.

> **Fallback:** If you skip installing `SnapLink-CA.crt`, SnapLink automatically offers the **System Camera** button (`<input type="file" accept="image/*" capture="environment">`).

---

## 4. Optional Static Documentation Deployment (Vercel Free Tier)

The `site/` directory and `vercel.json` provide a static project landing page suitable for Vercel's free hobby tier:

- **Important:** Only static marketing/documentation content is hosted on Vercel (`site/index.html`, `site/styles.css`).
- **Never route photo transfers or host the active mobile camera UI on Vercel:** public HTTPS pages face Mixed Content and Chrome Private Network Access (PNA) restrictions when calling private LAN endpoints and fail completely offline.
- To deploy the optional docs page: `vercel --prod` from the repository root.
