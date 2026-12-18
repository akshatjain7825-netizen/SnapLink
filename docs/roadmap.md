# SnapLink — Feasibility, Dependencies, Risks & Development Roadmap

**Version:** 0.1 (Milestone 0 Planning)

---

## 1. Local Environment Inspection Findings (2026-12-18)

| Item | Observed State | Implication |
| :--- | :--- | :--- |
| **Workspace** | `c:\Users\scan\OneDrive\Desktop\SnapLink` (empty, no `.git`) | Clean slate; located inside OneDrive, so runtime DB/certs/logs must live in `%LOCALAPPDATA%\SnapLink`. |
| **OS** | Windows 11 (`Windows NT 10.0.26300.0`) | Target OS verified. |
| **Python** | `3.14.7` (default `python`, `pip 26.2.1`) and `3.13.1` (`Local\Programs\Python\Python313`) | Check wheel availability for `PySide6`, `pywin32`, `PyInstaller` on 3.14.7 in Milestone 1; fall back to 3.13.1 venv if any wheel lags. |
| **Git / Node** | `git 2.55.0.windows.3`, `node` + `npm` present | Ready for version control and optional static docs checks. |
| **Cert CLI Tools** | `openssl` and `mkcert` NOT installed | Use Python `cryptography` library to generate local CA & leaf X.509 certs with zero external binaries. |
| **Network Interfaces** | Active Wi-Fi IPv4 `10.35.183.35/24`; disconnected `Ethernet`, `x-ovpn-tap`, Wi-Fi Direct, Bluetooth | Interface discovery must filter out disconnected/loopback/VPN/virtual adapters and prioritize active LAN/hotspot/tethering IPv4s. |

---

## 2. Dependency & Licensing Assessment

All proposed dependencies are free, open-source, and require no paid services:

| Package | Role | License | Notes / Redistribution Obligations |
| :--- | :--- | :--- | :--- |
| **PySide6** | Desktop Qt GUI & Tray | **LGPLv3** / GPLv3 | Use PyInstaller `--onedir` so Qt shared libs remain replaceable (satisfies LGPLv3 dynamic linking requirements cleanly). Include LGPLv3 notice. |
| **FastAPI** | Local HTTP/HTTPS API | MIT | Permissive. |
| **Uvicorn** | ASGI server | BSD-3-Clause | Permissive (`uvicorn[standard]` optional extras also MIT/BSD; pure-Python/websockets optional). |
| **python-multipart** | Multipart binary upload parsing | Apache-2.0 | Required by FastAPI for `UploadFile`. |
| **Pillow** | Image validation, EXIF, DIB | HPND (MIT-like) | Permissive; keep `MAX_IMAGE_PIXELS` enabled. |
| **pywin32** | Windows clipboard (`CF_DIB`) & DPAPI | PSF | Permissive. |
| **cryptography** | Local CA & X.509 leaf certs | Apache-2.0 / BSD-3-Clause | Permissive; eliminates external `openssl`/`mkcert`. |
| **qrcode** | Local QR code generation | BSD-3-Clause | Pure Python + Pillow output; zero external APIs. |
| **psutil** | Network interface & IP enumeration | BSD-3-Clause | Reliable cross-adapter IPv4 discovery without WMI/CIM failures. |
| **pytest / httpx** | Unit & integration testing | MIT / BSD-3-Clause | Dev-only dependencies (`requirements-dev.txt` or optional extras). |
| **PyInstaller** | Standalone Windows packaging | GPLv2 w/ Bootloader Exception | Bootloader exception permits distributing non-GPL bundles without forcing GPL on SnapLink. |

---

## 3. Technical Feasibility & Risk Analysis

| Area | Risk / Contradiction | Proposed Engineering Solution |
| :--- | :--- | :--- |
| **Browser Camera (`getUserMedia`)** | Blocked on non-HTTPS LAN IPs; bypassed self-signed certs break secure contexts/cookies on Android. | Local Root CA via `cryptography` + one-time Android User CA install + `<input type="file" accept="image/*" capture="environment">` fallback. |
| **Persistent Pairing vs IP Changes** | Switching Wi-Fi / Hotspot / USB tethering changes the server IP and therefore the browser Origin, hiding origin-scoped cookies. | Support `.local` mDNS origin where resolved; otherwise provide fast **Quick Re-link QR** to bind new origin to the existing SQLite device record. |
| **Vercel vs Offline & PNA** | Public HTTPS sites cannot call private HTTP (Mixed Content) and face Chrome Private Network Access (PNA) blocks on private HTTPS, plus fail offline. | Serve the mobile web app **exclusively from the local Windows server**. Use Vercel (optional, Milestone 8) only for a public landing/docs page. |
| **USB Tethering vs Raw USB** | USB tethering is TCP/IP over RNDIS/NCM, not raw USB. Windows often sets new tethering adapters to **Public** network profile, triggering Firewall blocks. | Use standard TCP/IP stack; detect active tethering interface IP; display clear firewall prompt instructions in UI/docs without auto-disabling Firewall. |
| **Quality vs `<1 s` Latency** | Uncompressed PNG export of edited 12–48 MP images can hit 25–45 MB, exceeding 1 s over Wi-Fi. | Transfer **original raw bytes** for unedited photos. For edited photos, export full-resolution **JPEG quality 0.95** (or original format if PNG/lossless) to stay fast without visible degradation. |
| **Windows Clipboard** | `OpenClipboard` fails intermittently if another app holds the clipboard; non-interactive services cannot access user clipboard. | Run in logged-in user session; serialize all clipboard writes behind a single lock with bounded retries (e.g., 5 attempts); convert to `CF_DIB` in worker thread after `exif_transpose`. |
| **OneDrive Workspace** | `.venv`, SQLite WAL, and build artifacts inside `OneDrive\Desktop\SnapLink` can suffer sync locks/bloat. | Put runtime data in `%LOCALAPPDATA%\SnapLink`, `.gitignore` `.venv/`/`build/`/`dist/`, and consider keeping `.venv` outside OneDrive if sync issues appear. |
| **SmartScreen on Unsigned `.exe`** | Unsigned PyInstaller builds trigger Windows SmartScreen warnings without paid EV/OV certs. | Document expected SmartScreen warning clearly in `README.md` and `deployment.md`; never instruct disabling Windows Defender. |

---

## 4. Development Roadmap & Milestone Acceptance Gates

| Milestone | Scope | Key Acceptance Gate |
| :--- | :--- | :--- |
| **M0 — Planning & Inspection** *(Current)* | Environment audit, PRD, architecture, security plan, risks, roadmap. | User reviews and explicitly approves Milestone 0 plan. |
| **M1 — Communication PoC** | Create isolated `.venv`, init Git, minimal FastAPI (`/health`, `/test-message`), minimal mobile test page, latency timer. | Verified locally + physical Android tests over Wi-Fi, Hotspot, and USB tethering. |
| **M2 — Image Receiving Pipeline** | Binary multipart upload, Pillow validation, atomic storage, `CF_DIB` clipboard copy, retry/idempotency, partial-success handling. | Unit + integration tests pass; real `Ctrl+V` paste verified in MS Paint. |
| **M3 — Windows Desktop App** | PySide6 dark-mode UI (Overview, Received Photos, Settings), tray icon, background Uvicorn thread, notifications, latest photo preview. | App launches independently, runs in tray, updates UI safely on live transfers. |
| **M4 — Secure Device Pairing** | Local CA + dynamic SAN leaf certs, QR code generation, expiring single-use tokens, Windows approval prompt, SQLite devices, revocation. | Physical Android phone pairs via QR over trusted HTTPS, persists across restarts, and stops working upon revocation. |
| **M5 — Mobile Camera App** | Camera-first UI (`getUserMedia` + `capture="environment"` fallback), switch camera/torch if supported, preview, retake, send, auto-return, failure retry. | Full capture → preview → send → auto-return loop verified on Android. |
| **M6 — Image Editing** | Non-destructive edit model: freeform crop, 90° rotate, brightness, contrast, reset; original-byte bypass for unedited, full-res export for edited. | Both unedited byte-exactness and edited output verified visually and by file tests. |
| **M7 — Performance & Reliability** | Concurrent multi-phone transfers, serialized clipboard, idempotency, network recovery, resource limits, real latency benchmarks. | Concurrent upload tests pass; actual Wi-Fi / Hotspot / USB tethering latency benchmarks recorded. |
| **M8 — Packaging & Deployment** | PyInstaller `--onedir` bundle, fresh Windows test, docs (`protocol.md`, `deployment.md`, `troubleshooting.md`, `README.md`), optional static Vercel docs. | Standalone `.exe` verified end-to-end; all 27 acceptance criteria evidenced. |
