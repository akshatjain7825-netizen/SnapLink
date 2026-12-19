/**
 * TransferClient handles receiver health/auth checks and binary multipart photo uploads
 * with bounded request timeouts, monotonic latency measurement, and retry support.
 */
export class TransferClient {
  constructor(protocolVersion = "1.0") {
    this.protocolVersion = protocolVersion;
  }

  async _fetchWithTimeout(url, options, timeoutMs) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } catch (err) {
      if (err && err.name === "AbortError") {
        const timeoutErr = new Error("Request timed out. Check connection and tap Retry.");
        timeoutErr.code = "timeout";
        throw timeoutErr;
      }
      const netErr = new Error("Cannot reach Windows receiver. Check Wi-Fi, Hotspot, or USB tethering.");
      netErr.code = "network_error";
      throw netErr;
    } finally {
      clearTimeout(timer);
    }
  }

  async checkStatus() {
    const started = performance.now();
    const [healthResp, authResp] = await Promise.all([
      this._fetchWithTimeout("/api/v1/health", { method: "GET", cache: "no-store" }, 4000),
      this._fetchWithTimeout("/api/v1/auth/status", { method: "GET", cache: "no-store" }, 4000),
    ]);
    const rttMs = performance.now() - started;

    if (!healthResp.ok) {
      throw new Error(`Receiver check failed (HTTP ${healthResp.status})`);
    }
    const health = await healthResp.json();
    const auth = authResp.ok
      ? await authResp.json()
      : { authenticated: true, require_auth: false, device_name: null };

    return { health, auth, rttMs };
  }

  async uploadPhoto({
    blob,
    filename,
    transferId,
    edited = false,
    captureTimestamp = null,
    timeoutMs = 15000,
  }) {
    const formData = new FormData();
    formData.append("protocol_version", this.protocolVersion);
    formData.append("transfer_id", transferId);
    formData.append("filename", filename || "capture.jpg");
    formData.append("mime_type", blob.type || "image/jpeg");
    formData.append("file_size", String(blob.size));
    formData.append("edited", edited ? "true" : "false");
    if (captureTimestamp) {
      formData.append("capture_timestamp", captureTimestamp);
    }
    formData.append("file", blob, filename || "capture.jpg");

    const started = performance.now();
    const response = await this._fetchWithTimeout(
      "/api/v1/transfers",
      {
        method: "POST",
        headers: {
          "X-SnapLink-Protocol": this.protocolVersion,
        },
        body: formData,
      },
      timeoutMs
    );
    const elapsedMs = performance.now() - started;
    const data = await response.json().catch(() => ({}));

    if (response.status === 401) {
      const err = new Error(
        data.error_message || "Device is not paired or was revoked. Scan the pairing QR code on Windows."
      );
      err.code = "unauthorized";
      throw err;
    }

    if (!response.ok && response.status !== 207) {
      const err = new Error(data.error_message || `Transfer failed (HTTP ${response.status})`);
      err.code = data.error_code || "upload_failed";
      throw err;
    }

    return {
      data,
      elapsedMs,
      isFullSuccess: data.status === "success",
      isPartialSuccess: data.status === "partial_success",
    };
  }
}

export function generateTransferId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `tx-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}
