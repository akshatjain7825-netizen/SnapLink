import { CameraController } from "/js/camera.js";
import { TransferClient, generateTransferId } from "/js/uploader.js";
import { createShareController } from "/js/share.js";
import { createInboxController } from "/js/inbox.js";
import { createHistoryController } from "/js/history.js";
import { createStudioController } from "/js/studio.js";
import {
  addAnnotation,
  clampCropNorm,
  createDefaultEditState,
  decodeImageSource,
  drawTransformedToCanvas,
  exportEditedBlob,
  isStateEdited,
  redoAnnotation,
  rotateState90,
  undoAnnotation,
} from "/js/editor.js";

const statusPill = document.getElementById("status-pill");
const installPwaBtn = document.getElementById("install-pwa-btn");
const connSheet = document.getElementById("conn-sheet");
const connCloseBtn = document.getElementById("conn-close-btn");
const connOriginInfo = document.getElementById("conn-origin-info");
const connDetailInfo = document.getElementById("conn-detail-info");
const connEndpointsList = document.getElementById("conn-endpoints-list");
const connRetryBtn = document.getElementById("conn-retry-btn");
const connCaLink = document.getElementById("conn-ca-link");
const deviceLabel = document.getElementById("device-label");
const authBanner = document.getElementById("auth-banner");
const successToast = document.getElementById("success-toast");
const successText = document.getElementById("success-text");

const cameraScreen = document.getElementById("camera-screen");
const videoEl = document.getElementById("camera-video");
const cameraFallbackBox = document.getElementById("camera-fallback-box");
const cameraErrorText = document.getElementById("camera-error-text");
const retryCameraBtn = document.getElementById("retry-camera-btn");
const captureBtn = document.getElementById("capture-btn");
const switchCameraBtn = document.getElementById("switch-camera-btn");
const torchBtn = document.getElementById("torch-btn");
const nativeCameraInput = document.getElementById("native-camera-input");

const previewScreen = document.getElementById("preview-screen");
const modeTabsNav = document.getElementById("mode-tabs");
const galleryScreen = document.getElementById("gallery-screen");
const filesScreen = document.getElementById("files-screen");
const textScreen = document.getElementById("text-screen");
const studioScreen = document.getElementById("studio-screen");
const inboxScreen = document.getElementById("inbox-screen");
const historyScreen = document.getElementById("history-screen");
const modeTabs = Array.from(document.querySelectorAll("#mode-tabs .mode-tab"));
const previewStage = document.getElementById("preview-stage");
const previewCanvas = document.getElementById("preview-canvas");
const cropOverlay = document.getElementById("crop-overlay");
const cropBox = document.getElementById("crop-box");
const adjustPanel = document.getElementById("adjust-panel");
const brightnessSlider = document.getElementById("brightness-slider");
const brightnessVal = document.getElementById("brightness-val");
const contrastSlider = document.getElementById("contrast-slider");
const contrastVal = document.getElementById("contrast-val");
const rotateBtn = document.getElementById("rotate-btn");
const cropBtn = document.getElementById("crop-btn");
const adjustBtn = document.getElementById("adjust-btn");
const annotateBtn = document.getElementById("annotate-btn");
const annotatePanel = document.getElementById("annotate-panel");
const annoToolButtons = Array.from(document.querySelectorAll("#annotate-panel .anno-tool"));
const annoUndoBtn = document.getElementById("anno-undo-btn");
const annoRedoBtn = document.getElementById("anno-redo-btn");
const resetEditsBtn = document.getElementById("reset-edits-btn");
const previewMeta = document.getElementById("preview-meta");
const previewError = document.getElementById("preview-error");
const retakeBtn = document.getElementById("retake-btn");
const sendBtn = document.getElementById("send-btn");

const camera = new CameraController(videoEl);
const transferClient = new TransferClient("1.0");

let currentCapture = null; // { originalBlob, filename, transferId, captureTimestamp, decoded, editState }
let activeMode = "camera";
let cropMode = false;
let adjustMode = false;
let annotateMode = false;
let activeAnnoTool = "pen";
let activeAnnoDraw = null;
let isSending = false;
let isAuthenticated = true;
let successTimer = null;
let dragSession = null;
let reconnectTimer = null;
let reconnectAttempt = 0;
let deferredInstallPrompt = null;
let connStateKind = "checking"; // checking | ok | offline | unauthorized | auth_error

const shareController = createShareController({
  transferClient,
  isAuthenticatedFn: () => isAuthenticated,
  onUnauthorized: () => {
    isAuthenticated = false;
    setStatus("error", "Not Paired");
  },
  onToast: showToast,
  onSingleGalleryEdit: (file) => {
    switchMode("camera");
    enterPreview({
      blob: file,
      filename: file.name || `gallery_${Date.now()}.jpg`,
      source: "gallery",
    });
  },
});

const inboxController = createInboxController({
  transferClient,
  isAuthenticatedFn: () => isAuthenticated,
  onUnauthorized: () => {
    isAuthenticated = false;
    setStatus("error", "Not Paired");
  },
  onToast: showToast,
});

const historyController = createHistoryController({
  transferClient,
  isAuthenticatedFn: () => isAuthenticated,
  onUnauthorized: () => {
    isAuthenticated = false;
    setStatus("error", "Not Paired");
  },
});

const studioController = createStudioController({
  transferClient,
  isAuthenticatedFn: () => isAuthenticated,
  onUnauthorized: () => {
    isAuthenticated = false;
    setStatus("error", "Not Paired");
  },
  onToast: showToast,
});

function switchMode(mode) {
  activeMode = mode;
  for (const tab of modeTabs) {
    tab.setAttribute("aria-selected", tab.dataset.mode === mode ? "true" : "false");
  }
  cameraScreen.classList.toggle("hidden", mode !== "camera");
  previewScreen.classList.add("hidden");
  galleryScreen.classList.toggle("hidden", mode !== "gallery");
  filesScreen.classList.toggle("hidden", mode !== "files");
  textScreen.classList.toggle("hidden", mode !== "text");
  studioScreen.classList.toggle("hidden", mode !== "studio");
  inboxScreen.classList.toggle("hidden", mode !== "inbox");
  historyScreen.classList.toggle("hidden", mode !== "history");

  if (mode === "camera") {
    if (!camera.stream && CameraController.isLiveCameraSupported()) {
      startLiveCamera();
    }
  } else {
    camera.stop();
  }
  if (mode === "studio") {
    studioController.refreshAuthState();
  } else if (mode === "inbox") {
    inboxController.refresh();
  } else if (mode === "history") {
    historyController.refresh();
  }
}

for (const tab of modeTabs) {
  tab.addEventListener("click", () => {
    if (tab.dataset.mode) {
      switchMode(tab.dataset.mode);
    }
  });
}

function setStatus(state, text) {
  statusPill.className = `pill pill-${state}`;
  statusPill.textContent = text;
}

function showBanner(el, msg) {
  el.textContent = msg;
  el.classList.remove("hidden");
}

function hideBanner(el) {
  el.textContent = "";
  el.classList.add("hidden");
}

function showToast(msg) {
  if (successTimer) {
    clearTimeout(successTimer);
    successTimer = null;
  }
  successText.textContent = msg;
  successToast.classList.remove("hidden");
  successTimer = setTimeout(() => {
    successToast.classList.add("hidden");
  }, 3200);
}

function clearCurrentCapture() {
  if (currentCapture?.decoded) {
    try {
      currentCapture.decoded.release();
    } catch {
      // Ignore cleanup errors
    }
  }
  currentCapture = null;
  cropMode = false;
  adjustMode = false;
  cropOverlay.classList.add("hidden");
  adjustPanel.classList.add("hidden");
  cropBtn.setAttribute("aria-pressed", "false");
  cropBtn.textContent = "Crop";
  adjustBtn.setAttribute("aria-pressed", "false");
  previewMeta.textContent = "—";
  hideBanner(previewError);
  nativeCameraInput.value = "";
}

function updateCameraButtons() {
  switchCameraBtn.classList.toggle("hidden", !camera.canSwitchCamera());
  torchBtn.classList.toggle("hidden", !camera.torchSupported);
  torchBtn.setAttribute("aria-pressed", camera.torchEnabled ? "true" : "false");
  torchBtn.textContent = camera.torchEnabled ? "Flash On" : "Flash";
}

async function startLiveCamera() {
  cameraFallbackBox.classList.add("hidden");
  videoEl.classList.remove("hidden");
  captureBtn.disabled = true;

  try {
    await camera.start();
    captureBtn.disabled = false;
    updateCameraButtons();
  } catch (err) {
    videoEl.classList.add("hidden");
    cameraFallbackBox.classList.remove("hidden");
    cameraErrorText.textContent = err instanceof Error ? err.message : "Live camera unavailable.";
    captureBtn.disabled = true;
    updateCameraButtons();
  }
}

function syncCropOverlayBox() {
  if (!currentCapture) {
    return;
  }
  const c = currentCapture.editState.cropNorm;
  cropBox.style.left = `${(c.x * 100).toFixed(2)}%`;
  cropBox.style.top = `${(c.y * 100).toFixed(2)}%`;
  cropBox.style.width = `${(c.w * 100).toFixed(2)}%`;
  cropBox.style.height = `${(c.h * 100).toFixed(2)}%`;
}

function renderPreview() {
  if (!currentCapture) {
    return;
  }
  const { decoded, editState, originalBlob } = currentCapture;
  // In crop mode, render the uncropped rotated+adjusted frame so user can adjust the crop box freely
  const previewState = cropMode
    ? { ...editState, cropNorm: { x: 0, y: 0, w: 1, h: 1 } }
    : editState;

  const fullDims = drawTransformedToCanvas(
    decoded.source,
    decoded.width,
    decoded.height,
    previewCanvas,
    previewState,
    1280
  );

  // Size canvas CSS box cleanly inside previewStage so controls always stay in viewport
  const availW = Math.max(120, previewStage.clientWidth - 12);
  const availH = Math.max(120, previewStage.clientHeight - 12);
  const aspectScale = Math.min(availW / fullDims.width, availH / fullDims.height);
  previewCanvas.style.width = `${Math.max(1, Math.floor(fullDims.width * aspectScale))}px`;
  previewCanvas.style.height = `${Math.max(1, Math.floor(fullDims.height * aspectScale))}px`;

  const edited = isStateEdited(editState);
  resetEditsBtn.disabled = !edited;
  const sizeKb = (originalBlob.size / 1024).toFixed(1);

  if (cropMode) {
    previewMeta.textContent = `Drag handles to crop · Full res: ${fullDims.width} × ${fullDims.height}`;
    syncCropOverlayBox();
  } else if (edited) {
    const outDims = drawTransformedToCanvas(
      decoded.source,
      decoded.width,
      decoded.height,
      document.createElement("canvas"),
      editState,
      1
    );
    previewMeta.textContent = `Edited · ${outDims.width} × ${outDims.height} · Full Resolution`;
  } else {
    previewMeta.textContent = `${decoded.width} × ${decoded.height} · ${sizeKb} KB · Original Quality`;
  }

  brightnessSlider.value = String(editState.brightness);
  brightnessVal.textContent = String(editState.brightness);
  contrastSlider.value = String(editState.contrast);
  contrastVal.textContent = String(editState.contrast);
  annoUndoBtn.disabled = !(editState.annotations && editState.annotations.length > 0);
  annoRedoBtn.disabled = !(editState.redoStack && editState.redoStack.length > 0);
}

async function enterPreview(captureData) {
  clearCurrentCapture();
  try {
    const decoded = await decodeImageSource(captureData.blob);
    currentCapture = {
      originalBlob: captureData.blob,
      filename: captureData.filename,
      transferId: generateTransferId(),
      captureTimestamp: new Date().toISOString(),
      decoded,
      editState: createDefaultEditState(),
    };
  } catch (err) {
    showBanner(authBanner, err instanceof Error ? err.message : "Could not load captured photo.");
    return;
  }

  sendBtn.disabled = !isAuthenticated;
  sendBtn.textContent = "Send to Windows";

  cameraScreen.classList.add("hidden");
  modeTabsNav.classList.add("hidden");
  previewScreen.classList.remove("hidden");
  renderPreview();
}

function returnToCamera() {
  clearCurrentCapture();
  previewScreen.classList.add("hidden");
  modeTabsNav.classList.remove("hidden");
  cameraScreen.classList.remove("hidden");
  if (activeMode === "camera" && !camera.stream && CameraController.isLiveCameraSupported()) {
    startLiveCamera();
  }
}

function clearReconnectTimer() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
}

function scheduleReconnect() {
  clearReconnectTimer();
  // Never auto-retry unauthorized/revoked credentials
  if (connStateKind === "unauthorized" || connStateKind === "ok") {
    return;
  }
  const baseMs = Math.min(30000, 2000 * Math.pow(2, reconnectAttempt));
  const jitter = Math.round(baseMs * (Math.random() * 0.4 - 0.2));
  const delayMs = Math.max(1500, baseMs + jitter);
  reconnectAttempt = Math.min(reconnectAttempt + 1, 5);
  connDetailInfo.textContent = `Receiver unreachable — next retry in ${(delayMs / 1000).toFixed(1)}s`;
  reconnectTimer = setTimeout(() => {
    if (document.visibilityState === "visible") {
      refreshConnectionStatus();
    }
  }, delayMs);
}

async function refreshDiscoveryEndpoints() {
  if (!isAuthenticated || !connEndpointsList) return;
  try {
    const resp = await fetch("/api/v2/discovery", { method: "GET", cache: "no-store" });
    if (!resp.ok) return;
    const data = await resp.json().catch(() => ({}));
    connEndpointsList.innerHTML = "";
    const eps = Array.isArray(data.endpoints) ? data.endpoints : [];
    for (const ep of eps) {
      const row = document.createElement("div");
      row.className = "queue-item";
      const t = document.createElement("div");
      t.className = "queue-item-title";
      t.textContent = `${ep.category} · ${ep.interface_name}`;
      const sub = document.createElement("div");
      sub.className = "queue-item-status";
      sub.textContent = ep.url;
      row.appendChild(t);
      row.appendChild(sub);
      connEndpointsList.appendChild(row);
    }
    if (data.mdns_host) {
      connOriginInfo.textContent = `Origin: ${window.location.origin} · mDNS: ${data.mdns_host}`;
    }
  } catch {
    // Ignore optional discovery refresh failures
  }
}

async function refreshConnectionStatus() {
  clearReconnectTimer();
  setStatus("checking", "Checking...");
  connOriginInfo.textContent = `Origin: ${window.location.origin} (${window.location.protocol.replace(":", "").toUpperCase()})`;
  connCaLink.classList.toggle("hidden", window.location.protocol !== "https:");

  try {
    const { auth } = await transferClient.checkStatus();
    if (auth.require_auth && !auth.authenticated) {
      isAuthenticated = false;
      connStateKind = "unauthorized";
      reconnectAttempt = 0;
      setStatus("error", "Not Paired");
      deviceLabel.textContent = "Scan the QR code on Windows to pair";
      connDetailInfo.textContent = "Device is unpaired or revoked. Re-pair using SnapLink QR code on Windows.";
      showBanner(
        authBanner,
        "This device is not paired or was revoked. Scan the pairing QR code in the Windows SnapLink app."
      );
      if (currentCapture) {
        sendBtn.disabled = true;
      }
      shareController.refreshAuthState();
      studioController.refreshAuthState();
      return;
    }

    isAuthenticated = true;
    connStateKind = "ok";
    reconnectAttempt = 0;
    hideBanner(authBanner);
    setStatus("ok", "Connected");
    deviceLabel.textContent = auth.device_name ? `Paired: ${auth.device_name}` : "Local Receiver Ready";
    connDetailInfo.textContent = `Connected at ${new Date().toLocaleTimeString()}`;
    if (currentCapture && !isSending) {
      sendBtn.disabled = false;
    }
    shareController.refreshAuthState();
    studioController.refreshAuthState();
    inboxController.refresh();
    if (activeMode === "history") {
      historyController.refresh();
    }
    if (!connSheet.classList.contains("hidden")) {
      refreshDiscoveryEndpoints();
    }
  } catch (err) {
    isAuthenticated = false;
    const isAuthFailure = err?.code === "auth_check_failed";
    connStateKind = isAuthFailure ? "auth_error" : "offline";
    setStatus("error", isAuthFailure ? "Auth Error" : "Offline");
    deviceLabel.textContent = err instanceof Error ? err.message : "Receiver unreachable";
    if (isAuthFailure) {
      showBanner(authBanner, "Could not verify device pairing status. Transfers are paused for safety.");
    }
    if (currentCapture) {
      sendBtn.disabled = true;
    }
    shareController.refreshAuthState();
    studioController.refreshAuthState();
    scheduleReconnect();
  }
}

function invalidatePendingTransferId() {
  if (currentCapture) {
    currentCapture.transferId = generateTransferId();
  }
}

captureBtn.addEventListener("click", async () => {
  if (captureBtn.disabled) {
    return;
  }
  captureBtn.disabled = true;
  try {
    const captured = await camera.captureBlob();
    await enterPreview(captured);
  } catch (err) {
    cameraFallbackBox.classList.remove("hidden");
    cameraErrorText.textContent = err instanceof Error ? err.message : "Capture failed.";
  } finally {
    captureBtn.disabled = !camera.stream;
  }
});

switchCameraBtn.addEventListener("click", async () => {
  switchCameraBtn.disabled = true;
  try {
    await camera.switchCamera();
    updateCameraButtons();
  } catch (err) {
    cameraErrorText.textContent = err instanceof Error ? err.message : "Unable to switch camera.";
    cameraFallbackBox.classList.remove("hidden");
  } finally {
    switchCameraBtn.disabled = false;
  }
});

torchBtn.addEventListener("click", async () => {
  try {
    await camera.setTorch(!camera.torchEnabled);
    updateCameraButtons();
  } catch {
    torchBtn.classList.add("hidden");
  }
});

retryCameraBtn.addEventListener("click", () => {
  startLiveCamera();
});

nativeCameraInput.addEventListener("change", () => {
  const file = nativeCameraInput.files && nativeCameraInput.files[0];
  if (!file) {
    return;
  }
  enterPreview({
    blob: file,
    filename: file.name || `camera_${Date.now()}.jpg`,
    source: "system_camera",
  });
});

rotateBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState = rotateState90(currentCapture.editState, 90);
  invalidatePendingTransferId();
  renderPreview();
});

cropBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  cropMode = !cropMode;
  cropOverlay.classList.toggle("hidden", !cropMode);
  cropBtn.setAttribute("aria-pressed", cropMode ? "true" : "false");
  cropBtn.textContent = cropMode ? "Done Crop" : "Crop";
  renderPreview();
});

adjustBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  adjustMode = !adjustMode;
  adjustPanel.classList.toggle("hidden", !adjustMode);
  adjustBtn.setAttribute("aria-pressed", adjustMode ? "true" : "false");
  requestAnimationFrame(() => renderPreview());
});

annotateBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  annotateMode = !annotateMode;
  if (annotateMode && cropMode) {
    cropMode = false;
    cropOverlay.classList.add("hidden");
    cropBtn.setAttribute("aria-pressed", "false");
    cropBtn.textContent = "Crop";
  }
  annotatePanel.classList.toggle("hidden", !annotateMode);
  annotateBtn.setAttribute("aria-pressed", annotateMode ? "true" : "false");
  previewCanvas.style.touchAction = annotateMode ? "none" : "auto";
  requestAnimationFrame(() => renderPreview());
});

for (const btn of annoToolButtons) {
  btn.addEventListener("click", () => {
    activeAnnoTool = btn.dataset.tool || "pen";
    for (const b of annoToolButtons) {
      b.setAttribute("aria-pressed", b === btn ? "true" : "false");
    }
  });
}

annoUndoBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState = undoAnnotation(currentCapture.editState);
  invalidatePendingTransferId();
  renderPreview();
});

annoRedoBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState = redoAnnotation(currentCapture.editState);
  invalidatePendingTransferId();
  renderPreview();
});

function _canvasPointToRotatedNorm(clientX, clientY) {
  const rect = previewCanvas.getBoundingClientRect();
  const cx = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
  const cy = Math.max(0, Math.min(1, (clientY - rect.top) / Math.max(1, rect.height)));
  const c = currentCapture.editState.cropNorm;
  return {
    x: c.x + cx * c.w,
    y: c.y + cy * c.h,
  };
}

previewCanvas.addEventListener("pointerdown", (ev) => {
  if (!annotateMode || !currentCapture || isSending) return;
  ev.preventDefault();
  const pt = _canvasPointToRotatedNorm(ev.clientX, ev.clientY);

  if (activeAnnoTool === "text") {
    const entered = window.prompt("Enter annotation label:");
    if (entered && entered.trim()) {
      currentCapture.editState = addAnnotation(currentCapture.editState, {
        type: "text",
        x: pt.x,
        y: pt.y,
        text: entered.trim().slice(0, 80),
        color: "#F4F4F5",
      });
      invalidatePendingTransferId();
      renderPreview();
    }
    return;
  }

  previewCanvas.setPointerCapture(ev.pointerId);
  if (activeAnnoTool === "pen" || activeAnnoTool === "highlighter") {
    const draft = {
      type: activeAnnoTool,
      points: [pt],
      color: activeAnnoTool === "highlighter" ? "#FACC15" : "#22C55E",
    };
    currentCapture.editState = addAnnotation(currentCapture.editState, draft);
    activeAnnoDraw = { pointerId: ev.pointerId, tool: activeAnnoTool, draft, start: pt };
  } else {
    const draft =
      activeAnnoTool === "arrow"
        ? { type: "arrow", x1: pt.x, y1: pt.y, x2: pt.x, y2: pt.y, color: "#EF4444" }
        : { type: activeAnnoTool, x: pt.x, y: pt.y, w: 0.01, h: 0.01, color: activeAnnoTool === "redact" ? "#000000" : "#6366F1" };
    currentCapture.editState = addAnnotation(currentCapture.editState, draft);
    activeAnnoDraw = { pointerId: ev.pointerId, tool: activeAnnoTool, draft, start: pt };
  }
  invalidatePendingTransferId();
  renderPreview();
});

previewCanvas.addEventListener("pointermove", (ev) => {
  if (!activeAnnoDraw || ev.pointerId !== activeAnnoDraw.pointerId || !currentCapture) return;
  const pt = _canvasPointToRotatedNorm(ev.clientX, ev.clientY);
  const { tool, draft, start } = activeAnnoDraw;
  if (tool === "pen" || tool === "highlighter") {
    draft.points.push(pt);
  } else if (tool === "arrow") {
    draft.x2 = pt.x;
    draft.y2 = pt.y;
  } else {
    draft.x = Math.min(start.x, pt.x);
    draft.y = Math.min(start.y, pt.y);
    draft.w = Math.max(0.01, Math.abs(pt.x - start.x));
    draft.h = Math.max(0.01, Math.abs(pt.y - start.y));
  }
  renderPreview();
});

function stopAnnoDraw(ev) {
  if (activeAnnoDraw && ev.pointerId === activeAnnoDraw.pointerId) {
    activeAnnoDraw = null;
  }
}
previewCanvas.addEventListener("pointerup", stopAnnoDraw);
previewCanvas.addEventListener("pointercancel", stopAnnoDraw);

brightnessSlider.addEventListener("input", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState.brightness = Number(brightnessSlider.value);
  invalidatePendingTransferId();
  renderPreview();
});

contrastSlider.addEventListener("input", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState.contrast = Number(contrastSlider.value);
  invalidatePendingTransferId();
  renderPreview();
});

resetEditsBtn.addEventListener("click", () => {
  if (!currentCapture || isSending) return;
  currentCapture.editState = createDefaultEditState();
  cropMode = false;
  cropOverlay.classList.add("hidden");
  cropBtn.setAttribute("aria-pressed", "false");
  cropBtn.textContent = "Crop";
  annotateMode = false;
  annotatePanel.classList.add("hidden");
  annotateBtn.setAttribute("aria-pressed", "false");
  previewCanvas.style.touchAction = "auto";
  invalidatePendingTransferId();
  renderPreview();
});

// Pointer-based touch/mouse freeform crop interaction
cropOverlay.addEventListener("pointerdown", (event) => {
  if (!currentCapture || !cropMode) return;
  const rect = cropOverlay.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  const handle = event.target?.dataset?.handle || null;
  if (!handle && event.target !== cropBox) {
    return;
  }

  event.preventDefault();
  cropOverlay.setPointerCapture(event.pointerId);
  dragSession = {
    pointerId: event.pointerId,
    mode: handle || "move",
    startX: event.clientX,
    startY: event.clientY,
    rect,
    startCrop: { ...currentCapture.editState.cropNorm },
  };
});

cropOverlay.addEventListener("pointermove", (event) => {
  if (!dragSession || event.pointerId !== dragSession.pointerId || !currentCapture) return;
  const dx = (event.clientX - dragSession.startX) / dragSession.rect.width;
  const dy = (event.clientY - dragSession.startY) / dragSession.rect.height;
  const s = dragSession.startCrop;
  let next = { ...s };

  if (dragSession.mode === "move") {
    next.x = Math.max(0, Math.min(1 - s.w, s.x + dx));
    next.y = Math.max(0, Math.min(1 - s.h, s.y + dy));
  } else {
    if (dragSession.mode.includes("w")) {
      const right = s.x + s.w;
      const newX = Math.max(0, Math.min(right - 0.08, s.x + dx));
      next.x = newX;
      next.w = right - newX;
    }
    if (dragSession.mode.includes("e")) {
      next.w = Math.max(0.08, Math.min(1 - s.x, s.w + dx));
    }
    if (dragSession.mode.includes("n")) {
      const bottom = s.y + s.h;
      const newY = Math.max(0, Math.min(bottom - 0.08, s.y + dy));
      next.y = newY;
      next.h = bottom - newY;
    }
    if (dragSession.mode.includes("s")) {
      next.h = Math.max(0.08, Math.min(1 - s.y, s.h + dy));
    }
  }

  currentCapture.editState.cropNorm = clampCropNorm(next);
  invalidatePendingTransferId();
  syncCropOverlayBox();
  resetEditsBtn.disabled = !isStateEdited(currentCapture.editState);
});

function endDrag(event) {
  if (dragSession && event.pointerId === dragSession.pointerId) {
    dragSession = null;
  }
}
cropOverlay.addEventListener("pointerup", endDrag);
cropOverlay.addEventListener("pointercancel", endDrag);

retakeBtn.addEventListener("click", () => {
  if (isSending) {
    return;
  }
  returnToCamera();
});

sendBtn.addEventListener("click", async () => {
  if (!currentCapture || isSending) {
    return;
  }

  if (cropMode) {
    cropMode = false;
    cropOverlay.classList.add("hidden");
    cropBtn.setAttribute("aria-pressed", "false");
    cropBtn.textContent = "Crop";
    renderPreview();
  }

  hideBanner(previewError);
  isSending = true;
  sendBtn.disabled = true;
  retakeBtn.disabled = true;
  sendBtn.textContent = "Preparing...";

  try {
    const prepared = await exportEditedBlob(
      currentCapture.originalBlob,
      currentCapture.decoded,
      currentCapture.editState
    );
    sendBtn.textContent = "Sending...";

    const uploadFilename = prepared.edited
      ? currentCapture.filename.replace(/\.[^.]+$/, "") + (prepared.blob.type === "image/png" ? "_edited.png" : "_edited.jpg")
      : currentCapture.filename;

    const outcome = await transferClient.uploadPhoto({
      blob: prepared.blob,
      filename: uploadFilename,
      transferId: currentCapture.transferId,
      edited: prepared.edited,
      captureTimestamp: currentCapture.captureTimestamp,
    });

    if (!outcome.isFullSuccess) {
      showBanner(
        previewError,
        outcome.data.error_message || "Photo saved on Windows, but clipboard copy failed. Tap Retry."
      );
      sendBtn.textContent = "Retry Clipboard Copy";
      return;
    }

    const durationText = `${outcome.elapsedMs.toFixed(0)} ms`;
    setStatus("ok", "Connected");
    showToast(`Copied to Windows clipboard (${durationText})`);
    returnToCamera();
  } catch (err) {
    if (err?.code === "unauthorized") {
      isAuthenticated = false;
      setStatus("error", "Not Paired");
    }
    showBanner(previewError, err instanceof Error ? err.message : "Transfer failed. Tap Retry.");
    sendBtn.textContent = "Retry Send";
  } finally {
    isSending = false;
    retakeBtn.disabled = false;
    if (currentCapture) {
      sendBtn.disabled = !isAuthenticated;
    }
  }
});

window.addEventListener("resize", () => {
  if (currentCapture && !previewScreen.classList.contains("hidden")) {
    renderPreview();
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    reconnectAttempt = 0;
    refreshConnectionStatus();
    if (
      activeMode === "camera" &&
      !camera.stream &&
      previewScreen.classList.contains("hidden") &&
      CameraController.isLiveCameraSupported()
    ) {
      startLiveCamera();
    }
  }
});

window.addEventListener("online", () => {
  reconnectAttempt = 0;
  refreshConnectionStatus();
});

statusPill.addEventListener("click", () => {
  const opening = connSheet.classList.contains("hidden");
  connSheet.classList.toggle("hidden", !opening);
  if (opening && isAuthenticated) {
    refreshDiscoveryEndpoints();
  }
});

connCloseBtn.addEventListener("click", () => {
  connSheet.classList.add("hidden");
});

connRetryBtn.addEventListener("click", () => {
  reconnectAttempt = 0;
  refreshConnectionStatus();
});

window.addEventListener("beforeinstallprompt", (ev) => {
  ev.preventDefault();
  deferredInstallPrompt = ev;
  installPwaBtn.classList.remove("hidden");
});

installPwaBtn.addEventListener("click", async () => {
  if (!deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  try {
    await deferredInstallPrompt.userChoice;
  } catch {
    // Ignore dismissed prompt errors
  }
  deferredInstallPrompt = null;
  installPwaBtn.classList.add("hidden");
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        if (typeof reg.update === "function") {
          reg.update().catch(() => {});
        }
      })
      .catch(() => {});
  });
}

window.addEventListener("beforeunload", () => {
  clearReconnectTimer();
  camera.stop();
  clearCurrentCapture();
});

refreshConnectionStatus();
startLiveCamera();
