import { generateTransferId } from "/js/uploader.js";

const SUSPICIOUS_EXT_RE = /\.(exe|msi|bat|cmd|ps1|vbs|vbe|js|jse|wsf|wsh|scr|pif|com|cpl|hta|lnk|reg|dll|sys)$/i;
const RESUMABLE_THRESHOLD_BYTES = 4 * 1024 * 1024;

export function detectTextKind(text) {
  const trimmed = text.trim();
  if (/^https?:\/\/\S+$/i.test(trimmed)) {
    return "url";
  }
  return "text";
}

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function createShareController({
  transferClient,
  isAuthenticatedFn,
  onUnauthorized,
  onToast,
  onSingleGalleryEdit,
}) {
  // Gallery elements
  const galleryInput = document.getElementById("gallery-input");
  const galleryList = document.getElementById("gallery-queue-list");
  const galleryMeta = document.getElementById("gallery-meta");
  const galleryCopyLastChk = document.getElementById("gallery-copy-last");
  const gallerySendBtn = document.getElementById("gallery-send-btn");
  const galleryEditBtn = document.getElementById("gallery-edit-btn");
  const galleryCancelBtn = document.getElementById("gallery-cancel-btn");
  const galleryError = document.getElementById("gallery-error");

  // Files elements
  const filesInput = document.getElementById("files-input");
  const filesList = document.getElementById("files-queue-list");
  const filesMeta = document.getElementById("files-meta");
  const filesSendBtn = document.getElementById("files-send-btn");
  const filesCancelBtn = document.getElementById("files-cancel-btn");
  const filesError = document.getElementById("files-error");

  // Text elements
  const textInput = document.getElementById("text-share-input");
  const textCount = document.getElementById("text-byte-count");
  const textSaveFileChk = document.getElementById("text-save-file");
  const textSendBtn = document.getElementById("text-send-btn");
  const textError = document.getElementById("text-error");

  const galleryQueue = new BatchQueueRunner({
    mode: "gallery",
    listEl: galleryList,
    metaEl: galleryMeta,
    sendBtn: gallerySendBtn,
    cancelBtn: galleryCancelBtn,
    errorEl: galleryError,
    transferClient,
    isAuthenticatedFn,
    onUnauthorized,
    onToast,
  });

  const filesQueue = new BatchQueueRunner({
    mode: "files",
    listEl: filesList,
    metaEl: filesMeta,
    sendBtn: filesSendBtn,
    cancelBtn: filesCancelBtn,
    errorEl: filesError,
    transferClient,
    isAuthenticatedFn,
    onUnauthorized,
    onToast,
  });

  galleryInput.addEventListener("change", () => {
    const selected = Array.from(galleryInput.files || []);
    galleryQueue.setFiles(selected);
    galleryEditBtn.disabled = selected.length !== 1;
  });

  galleryEditBtn.addEventListener("click", () => {
    if (galleryQueue.items.length === 1 && typeof onSingleGalleryEdit === "function") {
      onSingleGalleryEdit(galleryQueue.items[0].file);
    }
  });

  gallerySendBtn.addEventListener("click", () => {
    const policy = galleryCopyLastChk.checked ? "last_image" : "none";
    galleryQueue.run(policy);
  });

  galleryCancelBtn.addEventListener("click", () => galleryQueue.cancel());

  filesInput.addEventListener("change", () => {
    filesQueue.setFiles(Array.from(filesInput.files || []));
  });

  filesSendBtn.addEventListener("click", () => filesQueue.run("none"));
  filesCancelBtn.addEventListener("click", () => filesQueue.cancel());

  textInput.addEventListener("input", () => {
    const byteLen = new TextEncoder().encode(textInput.value).length;
    const kind = detectTextKind(textInput.value);
    textCount.textContent = `${byteLen} bytes · ${kind === "url" ? "Link" : "UTF-8 Text"}`;
    textSendBtn.disabled = !textInput.value || !isAuthenticatedFn();
  });

  let pendingTextId = null;
  let sendingText = false;
  textSendBtn.addEventListener("click", async () => {
    if (sendingText || !textInput.value) return;
    textError.textContent = "";
    textError.classList.add("hidden");

    if (!pendingTextId) {
      pendingTextId = generateTransferId();
    }
    sendingText = true;
    textSendBtn.disabled = true;
    textSendBtn.textContent = "Sending...";

    try {
      const kind = detectTextKind(textInput.value);
      const outcome = await transferClient.sendText({
        transferId: pendingTextId,
        text: textInput.value,
        kind,
        copyToClipboard: true,
        saveToFile: textSaveFileChk.checked,
      });
      if (!outcome.isFullSuccess) {
        textError.textContent = outcome.data.error_message || "Clipboard copy failed. Tap Retry.";
        textError.classList.remove("hidden");
        textSendBtn.textContent = "Retry Send";
        return;
      }
      pendingTextId = null;
      textInput.value = "";
      textCount.textContent = "0 bytes · UTF-8 Text";
      onToast(`${kind === "url" ? "Link" : "Text"} copied to Windows (${outcome.elapsedMs.toFixed(0)} ms)`);
      textSendBtn.textContent = "Send to Windows Clipboard";
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) {
        onUnauthorized();
      }
      textError.textContent = err instanceof Error ? err.message : "Failed to send text.";
      textError.classList.remove("hidden");
      textSendBtn.textContent = "Retry Send";
    } finally {
      sendingText = false;
      textSendBtn.disabled = !textInput.value || !isAuthenticatedFn();
    }
  });

  return {
    refreshAuthState() {
      galleryQueue.refreshButtonState();
      filesQueue.refreshButtonState();
      textSendBtn.disabled = !textInput.value || !isAuthenticatedFn();
    },
  };
}

class BatchQueueRunner {
  constructor({
    mode,
    listEl,
    metaEl,
    sendBtn,
    cancelBtn,
    errorEl,
    transferClient,
    isAuthenticatedFn,
    onUnauthorized,
    onToast,
  }) {
    this.mode = mode;
    this.listEl = listEl;
    this.metaEl = metaEl;
    this.sendBtn = sendBtn;
    this.cancelBtn = cancelBtn;
    this.errorEl = errorEl;
    this.client = transferClient;
    this.isAuthenticatedFn = isAuthenticatedFn;
    this.onUnauthorized = onUnauthorized;
    this.onToast = onToast;

    this.items = [];
    this.running = false;
    this.abortController = null;
    this.activeBatchId = null;
  }

  setFiles(files) {
    this.errorEl.classList.add("hidden");
    this.activeBatchId = null;
    this.items = files.map((file) => ({
      file,
      transferId: generateTransferId(),
      sessionId: null,
      status: "pending", // pending | uploading | done | error
      progress: 0,
      error: null,
      warning: SUSPICIOUS_EXT_RE.test(file.name),
    }));
    this.render();
    this.refreshButtonState();
  }

  refreshButtonState() {
    const hasActionable = this.items.some((it) => it.status === "pending" || it.status === "error");
    this.sendBtn.disabled = this.running || !hasActionable || !this.isAuthenticatedFn();
    this.cancelBtn.classList.toggle("hidden", !this.running);
    const hasFailed = this.items.some((it) => it.status === "error");
    if (!this.running) {
      this.sendBtn.textContent = hasFailed
        ? "Retry Failed Items"
        : this.mode === "gallery"
          ? "Send Gallery Photos"
          : "Send Files";
    }
  }

  async run(clipboardPolicy) {
    if (this.running || !this.isAuthenticatedFn()) return;
    const targets = this.items.filter((it) => it.status === "pending" || it.status === "error");
    if (targets.length === 0) return;

    this.errorEl.classList.add("hidden");
    this.running = true;
    this.abortController = new AbortController();
    this.sendBtn.textContent = "Sending...";
    this.refreshButtonState();

    const startedAll = performance.now();
    const isBatch = this.items.length > 1;
    try {
      if (isBatch && !this.activeBatchId) {
        this.activeBatchId = generateTransferId();
        const totalBytes = this.items.reduce((sum, it) => sum + it.file.size, 0);
        await this.client.createBatch({
          batchId: this.activeBatchId,
          mode: this.mode,
          totalItems: this.items.length,
          declaredTotalBytes: totalBytes,
          clipboardPolicy,
        });
      }

      const endpoint =
        this.mode === "gallery"
          ? isBatch
            ? "/api/v2/transfers/image"
            : "/api/v1/transfers"
          : "/api/v2/transfers/file";

      for (const item of targets) {
        if (this.abortController.signal.aborted) {
          break;
        }
        item.status = "uploading";
        item.error = null;
        this.render();

        const skipClipboard =
          this.mode === "gallery" && isBatch ? true : false;

        try {
          const useResumable =
            this.mode === "files" && item.file.size >= RESUMABLE_THRESHOLD_BYTES;
          const outcome = useResumable
            ? await this.client.uploadFileResumable({
                file: item.file,
                transferId: item.transferId,
                kind: "file",
                batchId: this.activeBatchId,
                abortSignal: this.abortController.signal,
                onSessionCreated: (sid) => {
                  item.sessionId = sid;
                },
                onProgress: (loaded, total) => {
                  item.progress = total > 0 ? Math.round((loaded / total) * 100) : 0;
                  this.render();
                },
              })
            : await this.client.uploadFileWithProgress({
                file: item.file,
                transferId: item.transferId,
                endpoint,
                batchId: this.activeBatchId,
                skipClipboard,
                abortSignal: this.abortController.signal,
                onProgress: (loaded, total) => {
                  item.progress = total > 0 ? Math.round((loaded / total) * 100) : 0;
                  this.render();
                },
              });
          if (outcome.data.warning_code) {
            item.warning = true;
          }
          item.status = "done";
          item.progress = 100;
        } catch (err) {
          if (err?.code === "unauthorized" && this.onUnauthorized) {
            this.onUnauthorized();
          }
          item.status = "error";
          item.error = err instanceof Error ? err.message : "Failed";
          if (err?.code === "canceled" || err?.code === "aborted" || err?.code === "unauthorized") {
            break;
          }
        }
        this.render();
      }

      if (isBatch && this.activeBatchId && !this.abortController.signal.aborted) {
        await this.client.completeBatch(this.activeBatchId);
      }

      const doneCount = this.items.filter((i) => i.status === "done").length;
      const failCount = this.items.filter((i) => i.status === "error").length;
      const totalMs = (performance.now() - startedAll).toFixed(0);
      if (doneCount > 0 && failCount === 0) {
        this.onToast(`Sent ${doneCount} item(s) to Windows (${totalMs} ms)`);
      } else if (failCount > 0) {
        this.errorEl.textContent = `${failCount} item(s) failed. You can tap Retry Failed Items.`;
        this.errorEl.classList.remove("hidden");
      }
    } catch (err) {
      this.errorEl.textContent = err instanceof Error ? err.message : "Batch transfer error.";
      this.errorEl.classList.remove("hidden");
    } finally {
      this.running = false;
      this.abortController = null;
      this.refreshButtonState();
    }
  }

  cancel() {
    if (this.abortController) {
      this.abortController.abort();
    }
    for (const item of this.items) {
      if (item.sessionId && item.status !== "done") {
        this.client.cancelUploadSession(item.sessionId);
        item.sessionId = null;
      }
    }
    if (this.activeBatchId) {
      this.client.cancelBatch(this.activeBatchId);
    }
  }

  render() {
    this.listEl.innerHTML = "";
    const totalBytes = this.items.reduce((acc, it) => acc + it.file.size, 0);
    this.metaEl.textContent =
      this.items.length === 0
        ? "No items selected"
        : `${this.items.length} item(s) · ${formatBytes(totalBytes)}`;

    for (const item of this.items) {
      const row = document.createElement("div");
      row.className = "queue-item";

      const title = document.createElement("div");
      title.className = "queue-item-title";
      title.textContent = item.file.name + (item.warning ? " ⚠ Executable/Script" : "");

      const sub = document.createElement("div");
      sub.className = `queue-item-status status-${item.status}`;
      if (item.status === "uploading") {
        sub.textContent = `${item.progress}% · ${formatBytes(item.file.size)}`;
      } else if (item.status === "done") {
        sub.textContent = `Sent · ${formatBytes(item.file.size)}`;
      } else if (item.status === "error") {
        sub.textContent = item.error || "Failed";
      } else {
        sub.textContent = `Ready · ${formatBytes(item.file.size)}`;
      }

      row.appendChild(title);
      row.appendChild(sub);
      this.listEl.appendChild(row);
    }
  }
}
