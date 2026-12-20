/**
 * Compute lowercase hex SHA-256 of an ArrayBuffer/Uint8Array when WebCrypto is available.
 */
async function sha256Hex(buffer) {
  if (!globalThis.crypto || !globalThis.crypto.subtle) {
    return null;
  }
  try {
    const digest = await globalThis.crypto.subtle.digest("SHA-256", buffer);
    const bytes = new Uint8Array(digest);
    let hex = "";
    for (let i = 0; i < bytes.length; i++) {
      hex += bytes[i].toString(16).padStart(2, "0");
    }
    return hex;
  } catch {
    return null;
  }
}

/**
 * TransferClient handles receiver health/auth checks, binary photo/file uploads
 * with bounded timeouts and XHR progress, resumable chunked uploads, text shares, and batch API calls.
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
      const err = new Error(`Receiver check failed (HTTP ${healthResp.status})`);
      err.code = "receiver_error";
      throw err;
    }
    if (!authResp.ok) {
      const err = new Error(`Authorization check failed (HTTP ${authResp.status})`);
      err.code = "auth_check_failed";
      throw err;
    }

    const health = await healthResp.json();
    const auth = await authResp.json();
    return { health, auth, rttMs };
  }

  async uploadPhoto({
    blob,
    filename,
    transferId,
    edited = false,
    captureTimestamp = null,
    timeoutMs = 45000,
    batchId = null,
    skipClipboard = false,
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
    if (batchId) {
      formData.append("batch_id", batchId);
    }
    if (skipClipboard) {
      formData.append("skip_clipboard", "true");
    }
    formData.append("file", blob, filename || "capture.jpg");

    const endpoint = batchId ? "/api/v2/transfers/image" : "/api/v1/transfers";
    const started = performance.now();
    const response = await this._fetchWithTimeout(
      endpoint,
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": this.protocolVersion },
        body: formData,
      },
      timeoutMs
    );
    const elapsedMs = performance.now() - started;
    const data = await response.json().catch(() => ({}));
    return this._interpretResponse(response.status, data, elapsedMs);
  }

  uploadFileWithProgress({
    file,
    transferId,
    endpoint = "/api/v2/transfers/file",
    batchId = null,
    skipClipboard = false,
    onProgress = null,
    abortSignal = null,
  }) {
    return new Promise((resolve, reject) => {
      const proto = endpoint.startsWith("/api/v2/") ? "2.0" : this.protocolVersion;
      const formData = new FormData();
      formData.append("protocol_version", proto);
      formData.append("transfer_id", transferId);
      formData.append("filename", file.name || "file.bin");
      formData.append("mime_type", file.type || "application/octet-stream");
      formData.append("file_size", String(file.size));
      if (batchId) {
        formData.append("batch_id", batchId);
      }
      if (skipClipboard) {
        formData.append("skip_clipboard", "true");
      }
      formData.append("file", file, file.name || "file.bin");

      const xhr = new XMLHttpRequest();
      const started = performance.now();
      xhr.open("POST", endpoint, true);
      xhr.setRequestHeader("X-SnapLink-Protocol", proto);
      xhr.timeout = 120000;

      if (abortSignal) {
        if (abortSignal.aborted) {
          reject(Object.assign(new Error("Upload canceled."), { code: "canceled" }));
          return;
        }
        abortSignal.addEventListener("abort", () => xhr.abort(), { once: true });
      }

      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable && typeof onProgress === "function") {
          onProgress(evt.loaded, evt.total);
        }
      };

      xhr.onload = () => {
        const elapsedMs = performance.now() - started;
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch {
          data = {};
        }
        try {
          resolve(this._interpretResponse(xhr.status, data, elapsedMs));
        } catch (err) {
          reject(err);
        }
      };

      xhr.onerror = () => {
        reject(Object.assign(new Error("Network error during upload."), { code: "network_error" }));
      };
      xhr.ontimeout = () => {
        reject(Object.assign(new Error("Upload timed out."), { code: "timeout" }));
      };
      xhr.onabort = () => {
        reject(Object.assign(new Error("Upload canceled."), { code: "canceled" }));
      };

      xhr.send(formData);
    });
  }

  _sendChunkXhr({ sessionId, offset, chunkBlob, chunkSha256, onChunkProgress, abortSignal, timeoutMs = 45000 }) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/v2/uploads/sessions/${encodeURIComponent(sessionId)}/chunks`, true);
      xhr.timeout = timeoutMs;
      xhr.setRequestHeader("X-SnapLink-Protocol", "2.0");
      xhr.setRequestHeader("X-Chunk-Offset", String(offset));
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      if (chunkSha256) {
        xhr.setRequestHeader("X-Chunk-Sha256", chunkSha256);
      }

      const onAbort = () => xhr.abort();
      if (abortSignal) {
        if (abortSignal.aborted) {
          reject(Object.assign(new Error("Upload canceled or paused."), { code: "aborted" }));
          return;
        }
        abortSignal.addEventListener("abort", onAbort, { once: true });
      }

      const cleanup = () => {
        if (abortSignal) {
          abortSignal.removeEventListener("abort", onAbort);
        }
      };

      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && typeof onChunkProgress === "function") {
          onChunkProgress(ev.loaded);
        }
      };

      xhr.onload = () => {
        cleanup();
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch {
          data = {};
        }
        resolve({ status: xhr.status, data });
      };

      xhr.onerror = () => {
        cleanup();
        reject(
          Object.assign(
            new Error("Connection interrupted while uploading chunk. Tap Retry to resume from checkpoint."),
            { code: "network_error", resumable: true }
          )
        );
      };

      xhr.ontimeout = () => {
        cleanup();
        reject(
          Object.assign(
            new Error("Chunk upload timed out. Tap Retry to resume from checkpoint."),
            { code: "timeout", resumable: true }
          )
        );
      };

      xhr.onabort = () => {
        cleanup();
        reject(Object.assign(new Error("Upload paused/canceled."), { code: "aborted" }));
      };

      xhr.send(chunkBlob);
    });
  }

  async uploadFileResumable({
    file,
    transferId,
    kind = "file",
    batchId = null,
    chunkSize = null,
    onProgress = null,
    onSessionCreated = null,
    abortSignal = null,
  }) {
    const started = performance.now();
    const totalSize = file.size;

    const initResp = await this._fetchWithTimeout(
      "/api/v2/uploads/sessions",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SnapLink-Protocol": "2.0",
        },
        body: JSON.stringify({
          transfer_id: transferId,
          filename: file.name || "file",
          mime_type: file.type || "application/octet-stream",
          total_size: totalSize,
          kind,
          batch_id: batchId,
          chunk_size: chunkSize,
        }),
      },
      10000
    );

    const initData = await initResp.json().catch(() => ({}));
    if (!initResp.ok) {
      throw Object.assign(
        new Error(initData.error_message || `Could not start resumable session (HTTP ${initResp.status})`),
        { code: initData.error_code || "session_init_failed" }
      );
    }

    if (initData.already_completed && initData.transfer) {
      if (typeof onProgress === "function") {
        onProgress(totalSize, totalSize);
      }
      const elapsedMs = performance.now() - started;
      return {
        data: initData.transfer,
        elapsedMs,
        isFullSuccess: initData.transfer.status === "success",
        isPartialSuccess: initData.transfer.status === "partial_success",
      };
    }

    const session = initData.session;
    if (typeof onSessionCreated === "function") {
      onSessionCreated(session.session_id);
    }

    let offset = Number(session.acknowledged_offset || 0);
    const activeChunkSize = Math.max(65536, Number(session.chunk_size || 1048576));
    if (typeof onProgress === "function") {
      onProgress(offset, totalSize);
    }

    let offsetResyncs = 0;
    while (offset < totalSize) {
      if (abortSignal && abortSignal.aborted) {
        throw Object.assign(new Error("Upload paused/canceled."), { code: "aborted" });
      }

      const end = Math.min(totalSize, offset + activeChunkSize);
      const chunkBlob = file.slice(offset, end);
      const chunkBuf = await chunkBlob.arrayBuffer();
      const chunkSha256 = await sha256Hex(chunkBuf);

      const { status, data } = await this._sendChunkXhr({
        sessionId: session.session_id,
        offset,
        chunkBlob,
        chunkSha256,
        abortSignal,
        onChunkProgress: (loadedInChunk) => {
          if (typeof onProgress === "function") {
            onProgress(Math.min(totalSize, offset + loadedInChunk), totalSize);
          }
        },
      });

      if (status === 409 && data && typeof data.expected_offset === "number" && offsetResyncs < 3) {
        offset = data.expected_offset;
        offsetResyncs += 1;
        if (typeof onProgress === "function") {
          onProgress(offset, totalSize);
        }
        continue;
      }

      if (status < 200 || status >= 300) {
        throw Object.assign(
          new Error(data.error_message || `Chunk upload failed (HTTP ${status})`),
          { code: data.error_code || "chunk_upload_failed" }
        );
      }

      offset = Number(data.acknowledged_offset);
      if (typeof onProgress === "function") {
        onProgress(offset, totalSize);
      }
    }

    const finResp = await this._fetchWithTimeout(
      `/api/v2/uploads/sessions/${encodeURIComponent(session.session_id)}/finalize`,
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": "2.0" },
      },
      60000
    );
    const finData = await finResp.json().catch(() => ({}));
    const elapsedMs = performance.now() - started;
    return this._interpretResponse(finResp.status, finData, elapsedMs);
  }

  async cancelUploadSession(sessionId) {
    if (!sessionId) return;
    await this._fetchWithTimeout(
      `/api/v2/uploads/sessions/${encodeURIComponent(sessionId)}`,
      {
        method: "DELETE",
        headers: { "X-SnapLink-Protocol": "2.0" },
      },
      4000
    ).catch(() => {});
  }

  async listInboxOffers(includeTerminal = false) {
    const query = includeTerminal ? "?include_terminal=true" : "";
    const resp = await this._fetchWithTimeout(
      `/api/v2/inbox/offers${query}`,
      { method: "GET", cache: "no-store" },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Inbox check failed (HTTP ${resp.status})`), {
        code: data.error_code || "inbox_error",
      });
    }
    return data.offers || [];
  }

  downloadOfferBlob(offerId, { onProgress = null } = {}) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("GET", `/api/v2/inbox/offers/${encodeURIComponent(offerId)}/download`, true);
      xhr.responseType = "blob";
      xhr.timeout = 120000;
      xhr.setRequestHeader("X-SnapLink-Protocol", "2.0");

      xhr.onprogress = (ev) => {
        if (ev.lengthComputable && typeof onProgress === "function") {
          onProgress(ev.loaded, ev.total);
        }
      };

      xhr.onload = () => {
        if (xhr.status === 401) {
          reject(Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" }));
          return;
        }
        if (xhr.status < 200 || xhr.status >= 300) {
          reject(
            Object.assign(new Error(`Download failed (HTTP ${xhr.status})`), {
              code: "download_failed",
              status: xhr.status,
            })
          );
          return;
        }
        resolve({
          blob: xhr.response,
          sha256: xhr.getResponseHeader("X-SnapLink-Offer-Sha256"),
        });
      };

      xhr.onerror = () => reject(Object.assign(new Error("Connection error during download."), { code: "network_error" }));
      xhr.ontimeout = () => reject(Object.assign(new Error("Download timed out."), { code: "timeout" }));
      xhr.send();
    });
  }

  async acknowledgeOffer(offerId, action) {
    const resp = await this._fetchWithTimeout(
      `/api/v2/inbox/offers/${encodeURIComponent(offerId)}/ack`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SnapLink-Protocol": "2.0",
        },
        body: JSON.stringify({ action }),
      },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Ack failed (HTTP ${resp.status})`), {
        code: data.error_code || "ack_failed",
      });
    }
    return data.offer;
  }

  async fetchHistory({ direction = "", kind = "", q = "", limit = 30, offset = 0 } = {}) {
    const params = new URLSearchParams();
    if (direction) params.set("direction", direction);
    if (kind) params.set("kind", kind);
    if (q) params.set("q", q);
    params.set("limit", String(limit));
    params.set("offset", String(offset));
    const resp = await this._fetchWithTimeout(
      `/api/v2/history?${params.toString()}`,
      { method: "GET", cache: "no-store" },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `History load failed (HTTP ${resp.status})`), {
        code: data.error_code || "history_error",
      });
    }
    return data.items || [];
  }

  async deleteHistoryRecord(transferId, direction) {
    const resp = await this._fetchWithTimeout(
      `/api/v2/history/${encodeURIComponent(transferId)}?direction=${encodeURIComponent(direction)}`,
      {
        method: "DELETE",
        headers: { "X-SnapLink-Protocol": "2.0" },
      },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Delete failed (HTTP ${resp.status})`), {
        code: data.error_code || "delete_failed",
      });
    }
    return Boolean(data.deleted);
  }

  async getOcrStatus() {
    const resp = await this._fetchWithTimeout(
      "/api/v2/studio/ocr/status",
      { method: "GET", cache: "no-store" },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `OCR status failed (HTTP ${resp.status})`), {
        code: data.error_code || "ocr_status_error",
      });
    }
    return data;
  }

  async runOcr({ blob, filename = "scan.jpg", language = "en" }) {
    const form = new FormData();
    form.append("file", blob, filename);
    form.append("language", language);
    const resp = await this._fetchWithTimeout(
      "/api/v2/studio/ocr",
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": "2.0" },
        body: form,
      },
      25000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `OCR failed (HTTP ${resp.status})`), {
        code: data.error_code || "ocr_failed",
      });
    }
    return data;
  }

  createPdf({
    pages,
    transferId,
    filename = "SnapLink_Scan.pdf",
    pageSize = "fit",
    copyFileRef = false,
    onProgress = null,
  }) {
    return new Promise((resolve, reject) => {
      const form = new FormData();
      form.append("transfer_id", transferId);
      form.append("filename", filename);
      form.append("page_size", pageSize);
      form.append("copy_file_ref", copyFileRef ? "true" : "false");
      form.append("rotations_json", JSON.stringify(pages.map((p) => p.rotationDeg || 0)));
      pages.forEach((page, idx) => {
        form.append("files", page.blob, page.filename || `page_${idx + 1}.jpg`);
      });

      const xhr = new XMLHttpRequest();
      const started = performance.now();
      xhr.open("POST", "/api/v2/studio/pdf", true);
      xhr.setRequestHeader("X-SnapLink-Protocol", "2.0");
      xhr.timeout = 180000;

      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable && typeof onProgress === "function") {
          onProgress(evt.loaded, evt.total);
        }
      };

      xhr.onload = () => {
        const elapsedMs = performance.now() - started;
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || "{}");
        } catch {
          data = {};
        }
        try {
          resolve(this._interpretResponse(xhr.status, data, elapsedMs));
        } catch (err) {
          reject(err);
        }
      };

      xhr.onerror = () => {
        reject(Object.assign(new Error("Cannot reach Windows receiver during PDF upload."), { code: "network_error" }));
      };

      xhr.ontimeout = () => {
        reject(Object.assign(new Error("PDF upload timed out. Tap Create & Save PDF to retry."), { code: "timeout" }));
      };

      xhr.send(form);
    });
  }

  async decodeBarcodeServer(blob, filename = "barcode.jpg") {
    const form = new FormData();
    form.append("file", blob, filename);
    const resp = await this._fetchWithTimeout(
      "/api/v2/studio/barcode",
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": "2.0" },
        body: form,
      },
      15000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Barcode scan failed (HTTP ${resp.status})`), {
        code: data.error_code || "barcode_error",
      });
    }
    return data;
  }

  async getClipboardSyncLatest() {
    const resp = await this._fetchWithTimeout(
      "/api/v2/clipboard/latest",
      { method: "GET", cache: "no-store" },
      4000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Clipboard sync check failed (HTTP ${resp.status})`), {
        code: data.error_code || "clipboard_sync_error",
      });
    }
    return data;
  }

  async pushClipboardToPc({ text, eventId = null }) {
    const resp = await this._fetchWithTimeout(
      "/api/v2/clipboard/push",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SnapLink-Protocol": "2.0",
        },
        body: JSON.stringify({ text, event_id: eventId }),
      },
      6000
    );
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      throw Object.assign(new Error("Device not paired or revoked."), { code: "unauthorized" });
    }
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Clipboard push failed (HTTP ${resp.status})`), {
        code: data.error_code || "clipboard_sync_error",
      });
    }
    return data;
  }

  async sendText({
    transferId,
    text,
    kind = "text",
    copyToClipboard = true,
    saveToFile = false,
  }) {
    const started = performance.now();
    const response = await this._fetchWithTimeout(
      "/api/v2/transfers/text",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SnapLink-Protocol": "2.0",
        },
        body: JSON.stringify({
          transfer_id: transferId,
          text,
          kind,
          copy_to_clipboard: copyToClipboard,
          save_to_file: saveToFile,
        }),
      },
      8000
    );
    const elapsedMs = performance.now() - started;
    const data = await response.json().catch(() => ({}));
    return this._interpretResponse(response.status, data, elapsedMs);
  }

  async createBatch({ batchId, mode, totalItems, declaredTotalBytes, clipboardPolicy = "none" }) {
    const resp = await this._fetchWithTimeout(
      "/api/v2/batches",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SnapLink-Protocol": "2.0",
        },
        body: JSON.stringify({
          batch_id: batchId,
          mode,
          total_items: totalItems,
          declared_total_bytes: declaredTotalBytes,
          clipboard_policy: clipboardPolicy,
        }),
      },
      5000
    );
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw Object.assign(new Error(data.error_message || `Batch init failed (HTTP ${resp.status})`), {
        code: data.error_code || "batch_error",
      });
    }
    return data.batch;
  }

  async completeBatch(batchId) {
    const resp = await this._fetchWithTimeout(
      `/api/v2/batches/${encodeURIComponent(batchId)}/complete`,
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": "2.0" },
      },
      8000
    );
    return resp.json().catch(() => ({}));
  }

  async cancelBatch(batchId) {
    await this._fetchWithTimeout(
      `/api/v2/batches/${encodeURIComponent(batchId)}/cancel`,
      {
        method: "POST",
        headers: { "X-SnapLink-Protocol": "2.0" },
      },
      4000
    ).catch(() => {});
  }

  _interpretResponse(status, data, elapsedMs) {
    if (status === 401) {
      throw Object.assign(
        new Error(data.error_message || "Device is not paired or was revoked. Scan the pairing QR code on Windows."),
        { code: "unauthorized" }
      );
    }
    if ((status < 200 || status >= 300) && status !== 207) {
      let detailMsg = data.error_message;
      if (!detailMsg && Array.isArray(data.detail) && data.detail.length > 0) {
        detailMsg = data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
      } else if (!detailMsg && typeof data.detail === "string") {
        detailMsg = data.detail;
      }
      throw Object.assign(
        new Error(detailMsg || `Transfer failed (HTTP ${status})`),
        { code: data.error_code || "upload_failed" }
      );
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
