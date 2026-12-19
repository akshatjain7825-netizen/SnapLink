# SnapLink Transfer & Pairing Protocol Specification (`v1.0`)

**Transport:** Local HTTP/HTTPS over TCP/IP (port `5050` default).  
**Security Header:** `X-SnapLink-Protocol: 1.0`

---

## 1. Pairing & Session Endpoints

- `GET /api/v1/health` — Returns server readiness, protocol version, HTTPS mode, and configured upload byte limit.
- `GET /ca.crt` / `GET /api/v1/ca.crt` — Serves the public `SnapLink-CA.crt` certificate for one-time Android trust installation.
- `GET /api/v1/pair/info?token=<token>` — Non-destructively validates a single-use QR pairing token.
- `POST /api/v1/pair/complete` — Consumes the pairing token, awaits Windows desktop approval, persists HMAC-SHA256 device verifier in SQLite, and sets an `HttpOnly; SameSite=Lax` (`Secure` on HTTPS) `snaplink_device` session cookie.
- `GET /api/v1/auth/status` — Verifies whether the caller holds an active, non-revoked device credential.

---

## 2. Binary Image Upload (`POST /api/v1/transfers`)

Uses `multipart/form-data` with raw binary bytes (no Base64 encoding).

### Request Fields
| Field | Type | Description |
| :--- | :--- | :--- |
| `protocol_version` | string | Must equal `"1.0"`. |
| `transfer_id` | string | Client-generated UUIDv4 for idempotency across retries. |
| `file` | binary | Raw image bytes (`JPEG`, `PNG`, `WEBP`, or `MPO`). |
| `filename` | string (opt) | Client filename hint (sanitized server-side). |
| `mime_type` | string (opt) | Declared MIME type (`image/*`; validated against decoded Pillow format). |
| `file_size` | integer (opt) | Declared byte length (verified against received stream size). |
| `sha256` | string (opt) | Declared SHA-256 hex digest (verified if supplied). |
| `capture_timestamp` | string (opt) | ISO-8601 client capture timestamp. |
| `edited` | boolean | `false` for raw unedited bytes; `true` for edited canvas export. |

### Original-Byte Preservation vs. Edited Export
- **Unedited (`edited=false`):** The mobile client uploads the exact captured `Blob`/`File` bytes without decoding or re-encoding. The Windows receiver stores those exact bytes atomically to disk.
- **Edited (`edited=true`):** Non-destructive edits (freeform crop, 90° rotation, brightness, contrast) are applied at full edited pixel resolution onto a canvas and exported as lossless `PNG` (if original was PNG) or high-quality `JPEG` (`0.95`), avoiding unnecessary downscaling or repeated lossy passes.

### Response Contract & Partial-Success Handling
- **`200 OK` (`status: "success"`):** Image validated, saved atomically to disk, and copied to the Windows clipboard (`CF_DIB`). Mobile client shows measured duration and automatically returns to camera.
- **`207 Multi-Status` (`status: "partial_success"`):** Image validated and saved to disk (`file_save_status: "ok"`), but Windows clipboard write failed (`clipboard_status: "failed"`). Mobile client **must not** show full completion and keeps `transfer_id` so retrying re-runs only the clipboard write without creating a duplicate file.
- **`400` / `401` / `403` / `413` / `500` (`status: "error"`):** Validation, auth/revocation, CSRF, size limit, or storage failure.

### Concurrent Device Ordering Rule
Multiple paired devices may upload concurrently up to the configured semaphore limit (`4`). Disk validation and atomic saves execute concurrently with unique timestamped filenames, while Windows clipboard updates are strictly serialized behind a single lock (`ClipboardService._lock`). Under simultaneous transfers, **commit-completion ordering** applies: whichever transfer completes its serialized clipboard write last defines the active clipboard photograph.
