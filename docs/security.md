# SnapLink — Security & Privacy Plan

**Version:** 0.1 (Milestone 0 Planning)

---

## 1. Security Objectives

- Keep all photographs, metadata, and credentials strictly on the user's local network and devices.
- Ensure only explicitly paired and Windows-approved mobile devices can upload photographs.
- Protect the Windows host against untrusted network traffic, malformed images, decompression bombs, directory traversal, and resource exhaustion.
- Never silently weaken OS firewall, SmartScreen, or browser certificate validation.

---

## 2. Threat Model & Mitigations

| Threat | Mitigation |
| :--- | :--- |
| **Unauthorized LAN device uploads photos / hijacks clipboard** | Every upload endpoint requires a valid, non-revoked device credential. Pairing requires a short-lived single-use QR token **plus** explicit confirmation inside the Windows desktop UI. |
| **Stolen or lost phone continues sending** | Individual device revocation in the Windows Devices panel immediately marks the device credential hash revoked in SQLite; subsequent requests return `401 Unauthorized`. |
| **Pairing token interception / replay** | Pairing tokens use `secrets.token_urlsafe(32)`, expire after a short TTL (e.g., 120 s), and are atomically marked used (`single-use`) upon completion. |
| **Token leakage in logs / URLs** | Persistent device credentials are never placed in URLs or logged. Logs redact cookies, `Authorization` headers, pairing tokens, and secret hashes. |
| **Decompression bombs / malformed files** | Enforce `MAX_UPLOAD_BYTES` (configurable, e.g., 30 MB default) during streaming read, set `PIL.Image.MAX_IMAGE_PIXELS` (e.g., 100 MP limit), verify magic bytes + full image decode (`img.verify()` / pixel load), and reject SVG/HTML/executable payloads. |
| **Path traversal / file overwrite** | Strip directory components from client filenames, restrict to `[A-Za-z0-9._-]`, generate server-side timestamped unique names, write to a temp file in the destination folder, and atomically rename via `os.replace()`. |
| **CSRF / Cross-origin uploads from malicious websites** | Restrict CORS (disabled by default for third-party origins; same-origin mobile client only), enforce `SameSite=Lax` (or `Strict`) `HttpOnly; Secure` cookies, and require custom non-simple header (`X-SnapLink-Protocol: 1.0`) on state-changing API calls. |
| **Denial of Service / flooding** | Per-IP rate limiting on pairing/auth endpoints, upload concurrency semaphore, strict request timeouts, and bounded in-memory buffers. |
| **Local secret theft on Windows** | Store only salted/keyed SHA-256 verifiers (or HMAC-SHA256) of device tokens in SQLite (`snaplink.db`). Protect the local CA private key and server HMAC key using Windows DPAPI (`CryptProtectData`) scoped to the current user account. |

---

## 3. Local HTTPS & Browser Trust Design

### Why Plain HTTP Fails Live Camera Capture
Mobile browsers treat `http://<private-ip>:<port>` as a **non-secure context** and block `navigator.mediaDevices.getUserMedia()`. Self-signed leaf certificates also fail silently or cause broken persistent permissions/cookies across sessions.

### Pure-Python Local PKI (Zero Paid Tools, Zero `openssl`/`mkcert` Dependency)
1. **SnapLink Local Root CA:** On first run (or on demand), SnapLink uses Python's `cryptography` library to generate an ECDSA P-256 Root CA certificate (`SnapLink Local CA`) valid for local use. The CA private key is encrypted with Windows DPAPI and never leaves the laptop.
2. **Dynamic Leaf Server Certificate:** SnapLink signs a short-validity server leaf certificate containing SANs for `localhost`, `<hostname>.local`, `127.0.0.1`, and all currently active local IPv4 addresses. When the laptop switches networks and obtains a new local IPv4, SnapLink automatically re-issues the leaf cert with the updated SANs using the same trusted CA.
3. **One-Time Android Trust Setup:** The user downloads the public `SnapLink-CA.crt` (only the public cert) onto Android and installs it once via *Android Settings → Security → Encryption & credentials → Install a certificate → CA certificate*.
4. **Controlled Fallback:**
   - If the user skips CA installation, SnapLink provides a fallback mobile capture button using `<input type="file" accept="image/*" capture="environment">`.
   - Any unencrypted HTTP mode (if enabled explicitly during Milestone 1 debugging) is clearly labeled **Testing Mode Only** and never recommended for persistent credentialed use.

---

## 4. Network-Change Pairing Behaviour

Browser cookies and origin storage are strictly scoped to `scheme://host:port`.
- If paired via `https://<hostname>.local:5050` (when mDNS resolves on the network), the origin stays constant across IP changes.
- If paired via raw IPv4 (`https://192.168.x.x:5050`) and the network changes to USB tethering (`https://192.168.42.x:5050`) or mobile hotspot (`https://10.x.x.x:5050`), the browser treats it as a new origin. SnapLink handles this explicitly via a **Quick Re-link QR / One-Time Code** that binds the new origin to the existing device record in SQLite without duplicating paired devices.

---

## 5. Privacy Guarantees

- Zero internet calls during normal operation.
- Zero telemetry, crash reporting uploads, or external analytics.
- Received images are excluded from Git via `.gitignore` and stored solely in the user's configured Windows directory.
