# SnapLink — Product Requirements Document (PRD)

**Version:** 0.1 (Milestone 0 Planning)  
**Target Platforms:** Windows 11 (Receiver Desktop App) + Android (Mobile Web Client v1; Native Kotlin v2 future)

---

## 1. Product Vision & Core Workflow

SnapLink is a local-first, zero-cost productivity utility that eliminates manual steps when capturing a photograph on an Android phone and pasting it into a Windows 11 application.

**Primary User Workflow:**
```text
Capture → Preview → Edit (if required) → Approve (Send) → Automatically Save → Automatically Copy to Windows Clipboard → Ready to Paste (Ctrl+V)
```

After a successful transfer acknowledgement, the mobile web client automatically returns to the camera screen for the next capture. No manual accept, download, open, or copy action is required on Windows.

---

## 2. Non-Negotiable Requirements

### Functional Requirements
1. **Desktop Receiver (Windows 11):** Real native desktop application (PySide6 / Qt Widgets) with system tray integration, not a browser-only dashboard.
2. **Mobile Client (Android Browser):** Camera-first web interface served locally by the Windows receiver. No gallery-browsing UI in v1.
3. **Single-Photo Flow:** One photograph transferred at a time per mobile client; multiple paired phones supported concurrently.
4. **Image Quality:** Preserve original uploaded bytes by default for unedited photographs.
5. **Basic Editing:** Freeform crop, 90° rotation, brightness, contrast, and reset-to-original before sending.
6. **Explicit Approval:** Never upload automatically on shutter press; user must press **Send**.
7. **Auto-Save:** Atomically save every received photo to a user-configurable local folder (default under user's `Pictures\SnapLink`) with collision-safe sanitized filenames.
8. **Auto-Clipboard:** Automatically replace the Windows clipboard with the latest successfully committed photograph (`CF_DIB` bitmap data, not file path/URL/Base64). Never simulate `Ctrl+V` or steal window focus.
9. **Desktop Notification:** Non-intrusive notification confirming reception, clipboard readiness, and measured transfer duration.
10. **Device Pairing & Management:** QR-code pairing using expiring single-use tokens, persistent revocable device credentials in SQLite, device listing, renaming, and individual revocation.
11. **Connectivity:** Support common Wi-Fi, Android mobile hotspot, and Android USB tethering from v1.
12. **Offline Operation:** Core functionality must operate completely offline after setup without internet access or paid services.

### Non-Functional Requirements
- **Latency Target:** `< 1.0 s` end-to-end (mobile `Send` tap to confirmed save + clipboard acknowledgement) on fast local links for typical camera photographs, while prioritizing original quality when the two conflict.
- **UI/UX:** Minimal, professional dark-mode aesthetic (`#101114` primary background, `#6366F1` accent), no external CDN dependencies, no analytics/marketing clutter.
- **Privacy & Security:** Local-only processing, authenticated uploads, decompression-bomb protection, upload size/dimension caps, redacted logs, zero telemetry.
- **Cost & Licensing:** 100% free and open-source stack; no paid APIs, cloud relays, Firebase/Supabase, or paid code-signing certificates.

---

## 3. Desktop UI Sections

| Section | Required Capabilities |
| :--- | :--- |
| **Overview** | Receiver status (Running/Stopped), active network interfaces & IPs, listening port, connection/pairing URL, paired device count, live pairing QR code, latest received photo preview, latest transfer duration, save & clipboard status. |
| **Devices** | Paired device list: name, unique device ID, pairing timestamp, last-seen timestamp, verifiable active-session status (never conflating paired with connected), rename action, revoke/remove action. |
| **Received Photos** | Latest photograph preview, filename, file size, pixel dimensions, "Open destination folder", "Open latest photograph". (No duplicate image DB or clipboard history.) |
| **Settings** | Destination folder picker, port configuration (default `5050`), network interface selector/bind mode, start/stop receiver toggle, notification toggle, minimize-to-tray behavior, optional launch-at-login, max image size/dimension limits, security & pairing controls. |
| **System Tray** | Minimize/restore window, receiver status indicator, start/stop receiver, open received-images folder, exit application. |

---

## 4. Explicitly Out of Scope (v1)

- Dedicated gallery/file-browser picker on mobile.
- Multi-file batch uploads per client.
- Automatic lossy compression on capture.
- Raw USB communication (`AOA` / `ADB` without TCP/IP) — deferred to native Kotlin milestone.
- Windows Service execution (clipboard requires the logged-in interactive desktop session).
- Cloud relay or routing photographs through Vercel/Render.
- Multi-user accounts or clipboard history database.

---

## 5. Release Acceptance Criteria (Summary)

Release v1 is complete only when all 27 acceptance criteria in the Master Development Prompt are verified with evidence:
- Standalone Windows launch, background tray operation, and settings persistence.
- QR pairing, multi-phone support, SQLite persistence across restarts, and effective revocation.
- Android camera capture (live `getUserMedia` over trusted HTTPS + `<input capture="environment">` fallback), preview, retake, edit, explicit send, auto-return to camera, and retry-on-failure.
- Unedited original-byte preservation + full-resolution edited export.
- Atomic disk save + real `CF_DIB` clipboard copy verified with `Ctrl+V` in MS Paint (and tested in Word/browser where available).
- Verified transfers over Wi-Fi, mobile hotspot, and USB tethering without internet access.
- Concurrent multi-phone serialization without file or clipboard corruption.
- Real latency benchmarks and standalone PyInstaller executable verification on Windows 11.
