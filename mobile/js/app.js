import { CameraController } from "/js/camera.js";
import { TransferClient, generateTransferId } from "/js/uploader.js";
import {
  clampCropNorm,
  createDefaultEditState,
  decodeImageSource,
  drawTransformedToCanvas,
  exportEditedBlob,
  isStateEdited,
  rotateState90,
} from "/js/editor.js";

const statusPill = document.getElementById("status-pill");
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
const resetEditsBtn = document.getElementById("reset-edits-btn");
const previewMeta = document.getElementById("preview-meta");
const previewError = document.getElementById("preview-error");
const retakeBtn = document.getElementById("retake-btn");
const sendBtn = document.getElementById("send-btn");

const camera = new CameraController(videoEl);
const transferClient = new TransferClient("1.0");

let currentCapture = null; // { originalBlob, filename, transferId, captureTimestamp, decoded, editState }
let cropMode = false;
let adjustMode = false;
let isSending = false;
let isAuthenticated = true;
let successTimer = null;
let dragSession = null;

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
  previewScreen.classList.remove("hidden");
  renderPreview();
}

function returnToCamera() {
  clearCurrentCapture();
  previewScreen.classList.add("hidden");
  cameraScreen.classList.remove("hidden");
  if (!camera.stream && CameraController.isLiveCameraSupported()) {
    startLiveCamera();
  }
}

async function refreshConnectionStatus() {
  setStatus("checking", "Checking...");
  try {
    const { auth } = await transferClient.checkStatus();
    if (auth.require_auth && !auth.authenticated) {
      isAuthenticated = false;
      setStatus("error", "Not Paired");
      deviceLabel.textContent = "Scan the QR code on Windows to pair";
      showBanner(
        authBanner,
        "This device is not paired or was revoked. Scan the pairing QR code in the Windows SnapLink app."
      );
      if (currentCapture) {
        sendBtn.disabled = true;
      }
      return;
    }

    isAuthenticated = true;
    hideBanner(authBanner);
    setStatus("ok", "Connected");
    deviceLabel.textContent = auth.device_name ? `Paired: ${auth.device_name}` : "Local Receiver Ready";
    if (currentCapture && !isSending) {
      sendBtn.disabled = false;
    }
  } catch (err) {
    setStatus("error", "Offline");
    deviceLabel.textContent = err instanceof Error ? err.message : "Receiver unreachable";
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
    refreshConnectionStatus();
    if (!camera.stream && previewScreen.classList.contains("hidden") && CameraController.isLiveCameraSupported()) {
      startLiveCamera();
    }
  }
});

window.addEventListener("online", () => {
  refreshConnectionStatus();
});

window.addEventListener("beforeunload", () => {
  camera.stop();
  clearCurrentCapture();
});

refreshConnectionStatus();
startLiveCamera();
