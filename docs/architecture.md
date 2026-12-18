# SnapLink — System Architecture

**Version:** 0.1 (Milestone 0 Planning)

---

## 1. Architectural Principles

1. **Local-First & Zero Cloud Dependency:** The Windows desktop application hosts both the local API server and the mobile web client static files. No external servers are required at runtime.
2. **Separation of Transport and Business Logic:** FastAPI HTTP/HTTPS handlers only parse requests, enforce auth/rate limits, and delegate to pure Python domain services (`TransferCoordinator`, `ImageValidator`, `StorageService`, `ClipboardService`, `PairingService`). A future native Kotlin Android app will reuse the exact same API and processing pipeline.
3. **Non-Blocking Concurrency:**
   - **Qt Main Thread:** Exclusively owns the PySide6 UI, system tray, and desktop notifications.
   - **Server Thread:** Runs Uvicorn's `asyncio` event loop in a managed background thread with clean shutdown signaling.
   - **Worker Thread Pool:** Executes CPU/IO-heavy synchronous work (Pillow validation, EXIF normalization, atomic disk writes, `CF_DIB` conversion, `pywin32` clipboard writes) via `asyncio.to_thread` / bounded executor.
   - **Cross-Thread Bridge:** Server services emit Qt Signals (`Qt.QueuedConnection`) through a thread-safe bridge object so UI state updates never touch Qt widgets directly from worker threads.

---

## 2. High-Level Component Diagram

```text
+----------------------------------+          Local Wi-Fi / Hotspot / USB Tethering
|      Android Mobile Browser      |  <================================================>
|  (HTML5 / CSS3 / Modular ES6)    |          HTTPS (Trusted Local CA) / Dev HTTP
|  - Camera (getUserMedia/Capture) |
|  - Preview & Canvas Editor       |
|  - Binary Multipart Uploader     |
+----------------------------------+
                 ||
                 \/  Port 5050 (configurable)
+------------------------------------------------------------------------------+
|                       Windows 11 Desktop Application                         |
|                                                                              |
|  +---------------------------+      +-------------------------------------+  |
|  |   FastAPI + Uvicorn       |      |         PySide6 Desktop UI          |  |
|  |   (Background Thread)     |      |         (Qt Main Thread)            |  |
|  |  - /api/v1/health         |      |  - Overview / QR / Latest Photo     |  |
|  |  - /api/v1/pair/*         | ===> |  - Devices (Approve/Rename/Revoke)  |  |
|  |  - /api/v1/transfers      | Qt   |  - Received Photos / Settings       |  |
|  |  - Static Mobile Assets   | Sigs |  - System Tray & Notifications      |  |
|  +---------------------------+      +-------------------------------------+  |
|               ||                                       /\                    |
|               \/                                       ||                    |
|  +------------------------------------------------------------------------+  |
|  |                        Core Domain Services                            |  |
|  |  - PairingService & Auth (SQLite + DPAPI-protected local secrets)      |  |
|  |  - TransferCoordinator (upload semaphore, idempotency, FIFO clipboard) |  |
|  |  - ImageProcessor (Pillow validation, DecompressionBomb guard, EXIF)   |  |
|  |  - StorageService (sanitized naming, temp write + atomic os.replace)   |  |
|  |  - ClipboardService (CF_DIB conversion, bounded retry lock, pywin32)   |  |
|  +------------------------------------------------------------------------+  |
+------------------------------------------------------------------------------+
```

---

## 3. Versioned Transfer & Pairing Protocol (`/api/v1`)

Transport uses binary `multipart/form-data` over HTTPS (no Base64 image payloads).

### Core Endpoints
- `GET /api/v1/health` — Receiver readiness, protocol version, server instance ID.
- `GET /api/v1/pair/info?token=...` — Validates short-lived single-use pairing token (does not consume until user submits) and returns pairing UI metadata.
- `POST /api/v1/pair/complete` — Consumes pairing token, submits proposed device name, waits for Windows user approval (with timeout), issues `HttpOnly; Secure; SameSite=Lax` device session cookie + origin-bound device identity.
- `GET /api/v1/auth/status` — Verifies whether the current browser origin holds a valid, non-revoked device credential.
- `POST /api/v1/transfers` — Authenticated binary image upload:
  - **Multipart fields:** `protocol_version` (`1.0`), `transfer_id` (UUIDv4 for idempotency), `client_timestamp_ms`, `filename`, `mime_type`, `file_size`, `sha256` (optional), `edited` (`true`/`false`), `file` (raw binary bytes).
  - **Response JSON:** `transfer_id`, `status` (`success` | `partial_success` | `error`), `validation_status`, `save_status`, `clipboard_status`, `saved_filename`, `image_dimensions`, `server_timing_ms` (breakdown for diagnostics), `error_code`, `error_message`.

### Idempotency & Concurrency Rules
- **Idempotency:** `TransferCoordinator` records recent `transfer_id` outcomes (in-memory bounded cache + SQLite/state). Retrying an identical `transfer_id` after a dropped response returns the recorded result without creating duplicate files.
- **Concurrent Devices:** Up to `N` (default 4) concurrent multipart uploads may validate and save in parallel with unique sanitized filenames (`YYYYMMDD_HHMMSS_mmm_<seq>_<sanitized>.<ext>`).
- **Clipboard Serialization:** A single `threading.Lock` protects the clipboard commit phase. Each validated+saved transfer acquires the clipboard lock in completion order, converts the image (applying EXIF orientation) to `CF_DIB`, and writes it with bounded retries. The clipboard always reflects the latest committed photograph.
- **Partial Success:** If disk save succeeds (`save_status="ok"`) but clipboard write fails (`clipboard_status="failed"`), the server returns HTTP `207` or `200` with `status="partial_success"`. The mobile client treats only `status="success"` as full completion and surfaces a clear retry/warning state otherwise.

---

## 4. Runtime Data Paths (OneDrive-Safe)

Because the workspace resides under `OneDrive\Desktop`, runtime state **must not** be stored inside the repository folder:
- **App Config, SQLite DB, Local CA/Leaf Certs, Logs:** `%LOCALAPPDATA%\SnapLink\` (`config.json`, `snaplink.db`, `certs/`, `logs/snaplink.log`).
- **Default Received Photographs Folder:** `%USERPROFILE%\Pictures\SnapLink` (user-configurable in Settings; validated writable).

---

## 5. Proposed Repository Structure

```text
SnapLink/
  windows/
    app/
      main.py                 # Entry point, single-instance guard, Qt app bootstrap
      config.py               # Settings schema, JSON persistence, path helpers
      ui/                     # PySide6 main window, theme tokens, pages, dialogs, tray
      services/               # TransferCoordinator, ImageProcessor, Qt signal bridge
      network/                # FastAPI app, routes, Uvicorn runner, IP/interface discovery
      storage/                # Atomic file saving, filename sanitization, disk checks
      security/               # Local CA & leaf cert manager, SQLite device store, tokens, DPAPI
      clipboard/              # Pillow -> CF_DIB encoder & pywin32 clipboard writer
      notifications/          # Qt system tray / Windows toast notification helper
    resources/                # Local icons, fonts, QSS dark theme stylesheet
    packaging/                # PyInstaller .spec file and build script
  mobile/
    index.html                # Camera-first mobile web app shell
    css/                      # Dark-mode responsive styles
    js/                       # Modular ES6: camera, editor, uploader, pairing, app state
    assets/                   # Local SVG icons (no external CDNs)
  shared/
    protocol/                 # Protocol version constants and JSON schemas/docs
  tests/
    unit/                     # Pure unit tests (sanitizer, validation, auth, idempotency)
    integration/              # FastAPI + disk + concurrency tests (real Windows clipboard marked separately)
    manual/                   # Step-by-step physical Android & Windows verification checklists
  docs/
    requirements.md
    architecture.md
    security.md
    roadmap.md
    protocol.md               # Detailed wire spec (added in Milestone 1/2)
    testing.md                # Test & benchmark report (updated per milestone)
    deployment.md             # Packaging & local HTTPS guide (Milestone 8)
    troubleshooting.md        # Firewall, hotspot, USB tethering, cert guide (Milestone 8)
  scripts/                    # Dev runner, test runner, build helper scripts
  requirements.txt
  pyproject.toml
  README.md
  LICENSE
  .gitignore
```
