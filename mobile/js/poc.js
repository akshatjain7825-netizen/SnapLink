const statusPill = document.getElementById("status-pill");
const originValue = document.getElementById("origin-value");
const healthRtt = document.getElementById("health-rtt");
const protocolVersion = document.getElementById("protocol-version");
const serverUptime = document.getElementById("server-uptime");
const healthBtn = document.getElementById("health-btn");

const photoInput = document.getElementById("photo-input");
const photoLabel = document.getElementById("photo-label");
const photoMeta = document.getElementById("photo-meta");
const uploadBtn = document.getElementById("upload-btn");
const photoError = document.getElementById("photo-error");
const photoAck = document.getElementById("photo-ack");
const photoAckTitle = document.getElementById("photo-ack-title");
const photoAckRtt = document.getElementById("photo-ack-rtt");
const photoAckId = document.getElementById("photo-ack-id");
const photoAckFile = document.getElementById("photo-ack-file");
const photoAckDims = document.getElementById("photo-ack-dims");
const photoAckStages = document.getElementById("photo-ack-stages");

const messageForm = document.getElementById("message-form");
const clientIdInput = document.getElementById("client-id-input");
const messageInput = document.getElementById("message-input");
const sendBtn = document.getElementById("send-btn");
const errorBanner = document.getElementById("error-banner");
const ackPanel = document.getElementById("ack-panel");
const ackRtt = document.getElementById("ack-rtt");
const ackId = document.getElementById("ack-id");
const ackServerMs = document.getElementById("ack-server-ms");
const ackClientIp = document.getElementById("ack-client-ip");
const ackEcho = document.getElementById("ack-echo");

originValue.textContent = window.location.origin;

let selectedFile = null;
let pendingTransferId = null;
let uploadInFlight = false;

function generateTransferId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `tx-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function setStatus(state, label) {
  statusPill.className = `pill pill-${state}`;
  statusPill.textContent = label;
}

function showBanner(el, message) {
  el.textContent = message;
  el.classList.remove("hidden");
}

function clearBanner(el) {
  el.textContent = "";
  el.classList.add("hidden");
}

function formatDurationMs(ms) {
  return `${ms.toFixed(1)} ms`;
}

async function pingHealth() {
  setStatus("checking", "Checking...");
  healthBtn.disabled = true;

  const started = performance.now();
  try {
    const [healthResp, authResp] = await Promise.all([
      fetch("/api/v1/health", { method: "GET", cache: "no-store" }),
      fetch("/api/v1/auth/status", { method: "GET", cache: "no-store" }),
    ]);
    const elapsedMs = performance.now() - started;
    if (!healthResp.ok) {
      throw new Error(`Health check failed (HTTP ${healthResp.status})`);
    }
    const data = await healthResp.json();
    const authData = authResp.ok ? await authResp.json() : { authenticated: true, require_auth: false };

    if (authData.require_auth && !authData.authenticated) {
      setStatus("error", "Not Paired");
      showBanner(photoError, "This device is not paired or was revoked. Scan the pairing QR code on Windows.");
    } else {
      setStatus("ok", authData.device_name ? `Paired: ${authData.device_name}` : "Connected");
    }
    healthRtt.textContent = formatDurationMs(elapsedMs);
    protocolVersion.textContent = `v${data.protocol_version}`;
    serverUptime.textContent = `${(data.uptime_ms / 1000).toFixed(1)} s`;
  } catch (err) {
    setStatus("error", "Unreachable");
    healthRtt.textContent = "—";
    showBanner(errorBanner, err instanceof Error ? err.message : "Failed to reach receiver.");
  } finally {
    healthBtn.disabled = false;
  }
}

photoInput.addEventListener("change", () => {
  clearBanner(photoError);
  photoAck.classList.add("hidden");
  const file = photoInput.files && photoInput.files[0];
  if (!file) {
    selectedFile = null;
    pendingTransferId = null;
    uploadBtn.disabled = true;
    photoLabel.textContent = "Capture or Select Photo";
    photoMeta.classList.add("hidden");
    return;
  }

  selectedFile = file;
  pendingTransferId = generateTransferId();
  const sizeKb = (file.size / 1024).toFixed(1);
  photoLabel.textContent = "Change Photo";
  photoMeta.textContent = `${file.name} (${sizeKb} KB, ${file.type || "unknown"})`;
  photoMeta.classList.remove("hidden");
  uploadBtn.disabled = false;
  uploadBtn.textContent = "Send Photo to Windows Clipboard";
});

uploadBtn.addEventListener("click", async () => {
  if (!selectedFile || uploadInFlight) {
    return;
  }

  clearBanner(photoError);
  uploadInFlight = true;
  uploadBtn.disabled = true;
  uploadBtn.textContent = "Sending...";

  if (!pendingTransferId) {
    pendingTransferId = generateTransferId();
  }

  const formData = new FormData();
  formData.append("protocol_version", "1.0");
  formData.append("transfer_id", pendingTransferId);
  formData.append("filename", selectedFile.name || "capture.jpg");
  formData.append("mime_type", selectedFile.type || "application/octet-stream");
  formData.append("file_size", String(selectedFile.size));
  formData.append("edited", "false");
  formData.append("file", selectedFile, selectedFile.name || "capture.jpg");

  const started = performance.now();
  try {
    const response = await fetch("/api/v1/transfers", {
      method: "POST",
      headers: {
        "X-SnapLink-Protocol": "1.0",
      },
      body: formData,
    });
    const elapsedMs = performance.now() - started;
    const data = await response.json().catch(() => ({}));

    if (!response.ok && response.status !== 207) {
      throw new Error(data?.error_message || `Upload failed (HTTP ${response.status})`);
    }

    const isFullSuccess = data.status === "success";
    photoAck.classList.remove("hidden", "ack-partial");
    if (!isFullSuccess) {
      photoAck.classList.add("ack-partial");
      photoAckTitle.textContent = "Saved, Clipboard Failed (Retry Available)";
      showBanner(photoError, data.error_message || "Clipboard copy failed. Tap Retry to re-copy without duplicating file.");
      uploadBtn.textContent = "Retry Clipboard Copy";
    } else {
      photoAckTitle.textContent = data.deduplicated ? "Already Processed (Deduplicated)" : "Saved & Copied to Clipboard";
      pendingTransferId = null;
      uploadBtn.textContent = "Send Photo Again (New Transfer)";
    }

    photoAckRtt.textContent = `${formatDurationMs(elapsedMs)} total`;
    photoAckId.textContent = data.transfer_id || "—";
    photoAckFile.textContent = data.saved_filename || "—";
    photoAckDims.textContent = data.image_dimensions
      ? `${data.image_dimensions.width} × ${data.image_dimensions.height}`
      : "—";
    photoAckStages.textContent = `save=${data.file_save_status}, clip=${data.clipboard_status}`;
  } catch (err) {
    showBanner(photoError, err instanceof Error ? err.message : "Network error during upload.");
    uploadBtn.textContent = "Retry Photo Upload";
  } finally {
    uploadInFlight = false;
    uploadBtn.disabled = !selectedFile;
  }
});

async function sendTestMessage(event) {
  event.preventDefault();
  clearBanner(errorBanner);

  const message = messageInput.value;
  if (!message.trim()) {
    showBanner(errorBanner, "Please enter a non-empty test message.");
    return;
  }

  sendBtn.disabled = true;
  sendBtn.textContent = "Sending...";

  const started = performance.now();
  try {
    const response = await fetch("/api/v1/test-message", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        client_id: clientIdInput.value.trim() || null,
      }),
    });

    const data = await response.json().catch(() => ({}));
    const elapsedMs = performance.now() - started;

    if (!response.ok) {
      const detail = data?.detail?.[0]?.msg || data?.error || `HTTP ${response.status}`;
      throw new Error(`Send failed: ${detail}`);
    }

    setStatus("ok", "Connected");
    ackRtt.textContent = `${formatDurationMs(elapsedMs)} total`;
    ackId.textContent = data.message_id;
    ackServerMs.textContent = `${Number(data.server_processing_ms).toFixed(3)} ms`;
    ackClientIp.textContent = data.client_ip || "unknown";
    ackEcho.textContent = data.echo;
    ackPanel.classList.remove("hidden");
  } catch (err) {
    setStatus("error", "Error");
    showBanner(errorBanner, err instanceof Error ? err.message : "Network error while sending message.");
  } finally {
    sendBtn.disabled = false;
    sendBtn.textContent = "Send Test Message";
  }
}

healthBtn.addEventListener("click", pingHealth);
messageForm.addEventListener("submit", sendTestMessage);

pingHealth();
