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

---

## 3. Protocol v2.0 Extensions (`/api/v2/*`)

Protocol `2.0` preserves all `/api/v1/*` endpoints and adds `X-SnapLink-Protocol: 2.0` (while `/api/v1/transfers` accepts both `"1.0"` and `"2.0"` headers).

### Capability Negotiation & Discovery
- `GET /api/v2/capabilities` — Reports API version, supported protocol versions (`1.0`, `2.0`), limits, feature flags, and honest `direct_usb_status`.
- `GET /api/v2/discovery` (authenticated) — Returns hostname, `<host>.local`, `_snaplink._tcp.local.` mDNS service type, CA SHA-256 fingerprint, and active LAN URLs.

### Typed Transfers, Batches & Idempotency
Idempotency is persisted in SQLite (`transfers`) scoped by `(device_id, transfer_id, direction)` and verified against payload SHA-256 / file existence.
- `POST /api/v2/transfers/image` — Image transfer with optional `batch_id` and `skip_clipboard`.
- `POST /api/v2/transfers/file` — Streamed universal file upload into `.snaplink_stage_*` with smart-folder routing (`flat`, `by_date`, `by_type`, `by_device`, `by_date_type`, `by_device_date`), ADS/traversal sanitization, and configurable executable policy (`warn` / `deny`).
- `POST /api/v2/transfers/text` — UTF-8 plain text / inert link transfer (`CF_UNICODETEXT`, optional `.txt` save, privacy-safe metadata-only default).
- `POST /api/v2/batches`, `GET /api/v2/batches/{batch_id}`, `POST /api/v2/batches/{batch_id}/complete`, `POST /api/v2/batches/{batch_id}/cancel`.

### Resumable Chunked Uploads (`upload_sessions`)
- `POST /api/v2/uploads/sessions` — Create or resume active session (`acknowledged_offset`, `chunk_size`), or return `already_completed` if committed.
- `GET /api/v2/uploads/sessions/{session_id}` — Query reconciled disk checkpoint.
- `PUT /api/v2/uploads/sessions/{session_id}/chunks` — Bounded binary body (`X-Chunk-Offset`, optional `X-Chunk-Sha256`), idempotent on exact replay, `409` with `expected_offset` on mismatch.
- `POST /api/v2/uploads/sessions/{session_id}/finalize` — Streamed SHA-256 verification and atomic commit.
- `DELETE /api/v2/uploads/sessions/{session_id}` / `POST .../cancel` — Cancels session and removes staging `.part`.

### Bidirectional Inbox & Device-Scoped History
- `GET /api/v2/inbox/offers` — Device-scoped list of active Laptop → Phone offers.
- `GET /api/v2/inbox/offers/{offer_id}/download` — Authenticated streaming download with HTTP byte `Range` (`206` / `416`), `Accept-Ranges: bytes`, `Content-Disposition`, and source integrity verification (`source_missing`, `source_changed`).
- `POST /api/v2/inbox/offers/{offer_id}/ack` — Separates `downloaded`, `acknowledged`, and `declined`.
- `GET /api/v2/history` / `DELETE /api/v2/history/{transfer_id}` — Device-scoped searchable history (`direction`, `kind`, `q`, pagination). Remote delete removes metadata only.

### Document Studio
- `POST /api/v2/studio/scan` — Optional server perspective homography warp + `color`/`enhanced`/`grayscale`/`bw` enhancement.
- `GET /api/v2/studio/ocr/status`, `POST /api/v2/studio/ocr` — Local offline OCR (Tesseract or Windows 11 `Windows.Media.Ocr`) with explicit missing-language instructions.
- `POST /api/v2/studio/pdf` — Ordered multi-page PDF creation (`fit`, `a4`, `letter`, per-page rotations) with atomic storage & idempotency.
- `POST /api/v2/studio/barcode` — Pure-Python offline QR (v1–10), Code 128, and EAN-13/UPC-A fallback decoder.

### Opt-In Clipboard Sync
- `GET /api/v2/clipboard/latest`, `POST /api/v2/clipboard/push` — Disabled by default, restricted to a single selected paired device, with SHA-256 loop/echo suppression and immediate revocation disable.

---

## 4. QR-Assisted HTTPS Trust Bootstrapping (v2.0)

Pairing QR codes remain backward-compatible with browser/PWA clients while adding optional trust-bootstrap parameters for the native Android app:

```text
https://<host>:<port>/pair?token=<single_use_token>&v=2&name=<laptop_name>&fp=<ca_sha256_hex>&lfp=<leaf_sha256_hex>
```

- Browser/PWA opens `/pair?token=...` and ignores extra query parameters.
- Native Android pins the TLS handshake to `lfp` (active leaf cert SHA-256) before downloading `/api/v1/ca.crt`, verifies `SHA-256(ca.crt) == fp`, stores the CA PEM + encrypted credential in AndroidKeyStore AES-256-GCM, and keeps strict CA + hostname verification enabled on all subsequent requests.
- Direct USB (`SLU2`) is deferred and removed from active `v2` (recoverable at Git tag `checkpoint/v2-before-usb-removal`). USB Tethering uses ordinary HTTPS over TCP/IP.
