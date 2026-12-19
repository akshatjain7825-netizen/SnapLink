/**
 * Non-destructive image editing state, geometry helpers, and full-resolution canvas exporter.
 * Pure helper functions are exported without DOM dependencies so they can be unit-tested in Node.
 */

export const MIN_CROP_FRACTION = 0.08;

export function createDefaultEditState() {
  return {
    rotationDeg: 0,
    cropNorm: { x: 0, y: 0, w: 1, h: 1 },
    brightness: 0, // -50 .. +50
    contrast: 0,   // -50 .. +50
  };
}

export function rotateState90(state, deltaDeg = 90) {
  const nextRot = (((state.rotationDeg + deltaDeg) % 360) + 360) % 360;
  // Reset normalized crop to full frame on 90-degree orientation change for predictable UX
  return {
    ...state,
    rotationDeg: nextRot,
    cropNorm: { x: 0, y: 0, w: 1, h: 1 },
  };
}

export function clampCropNorm(crop) {
  let x = Math.max(0, Math.min(1 - MIN_CROP_FRACTION, Number(crop.x) || 0));
  let y = Math.max(0, Math.min(1 - MIN_CROP_FRACTION, Number(crop.y) || 0));
  let w = Math.max(MIN_CROP_FRACTION, Math.min(1 - x, Number(crop.w) || 1));
  let h = Math.max(MIN_CROP_FRACTION, Math.min(1 - y, Number(crop.h) || 1));

  if (x + w > 1) w = 1 - x;
  if (y + h > 1) h = 1 - y;

  return { x, y, w, h };
}

export function isStateEdited(state) {
  const c = state.cropNorm;
  const hasCrop =
    Math.abs(c.x) > 0.002 ||
    Math.abs(c.y) > 0.002 ||
    Math.abs(c.w - 1) > 0.002 ||
    Math.abs(c.h - 1) > 0.002;
  return (
    state.rotationDeg !== 0 ||
    state.brightness !== 0 ||
    state.contrast !== 0 ||
    hasCrop
  );
}

export function computeExportGeometry(naturalWidth, naturalHeight, state) {
  const rot = (((state.rotationDeg || 0) % 360) + 360) % 360;
  const rotatedWidth = rot === 90 || rot === 270 ? naturalHeight : naturalWidth;
  const rotatedHeight = rot === 90 || rot === 270 ? naturalWidth : naturalHeight;

  const crop = clampCropNorm(state.cropNorm);
  const sx = Math.max(0, Math.round(crop.x * rotatedWidth));
  const sy = Math.max(0, Math.round(crop.y * rotatedHeight));
  const sw = Math.max(1, Math.min(rotatedWidth - sx, Math.round(crop.w * rotatedWidth)));
  const sh = Math.max(1, Math.min(rotatedHeight - sy, Math.round(crop.h * rotatedHeight)));

  return {
    rotationDeg: rot,
    rotatedWidth,
    rotatedHeight,
    sx,
    sy,
    sw,
    sh,
  };
}

export function buildCanvasFilterString(brightness, contrast) {
  const bPct = Math.round(100 + Number(brightness || 0));
  const cPct = Math.round(100 + Number(contrast || 0));
  return `brightness(${bPct}%) contrast(${cPct}%)`;
}

export function applyBrightnessContrastPixels(imageData, brightness, contrast) {
  const bFactor = (100 + Number(brightness || 0)) / 100;
  const cFactor = (100 + Number(contrast || 0)) / 100;
  const data = imageData.data;

  for (let i = 0; i < data.length; i += 4) {
    for (let ch = 0; ch < 3; ch += 1) {
      let val = data[i + ch] * bFactor;
      val = (val - 128) * cFactor + 128;
      data[i + ch] = val < 0 ? 0 : val > 255 ? 255 : Math.round(val);
    }
  }
  return imageData;
}

export async function decodeImageSource(blob) {
  if (typeof window !== "undefined" && typeof window.createImageBitmap === "function") {
    try {
      const bitmap = await window.createImageBitmap(blob, { imageOrientation: "from-image" });
      return {
        source: bitmap,
        width: bitmap.width,
        height: bitmap.height,
        release: () => bitmap.close(),
      };
    } catch {
      // Fallback to HTMLImageElement below
    }
  }

  const url = URL.createObjectURL(blob);
  const img = new Image();
  await new Promise((resolve, reject) => {
    img.onload = resolve;
    img.onerror = () => reject(new Error("Could not decode captured image."));
    img.src = url;
  });
  return {
    source: img,
    width: img.naturalWidth,
    height: img.naturalHeight,
    release: () => URL.revokeObjectURL(url),
  };
}

export function drawTransformedToCanvas(source, srcWidth, srcHeight, canvas, state, maxDisplayDim = null) {
  const geom = computeExportGeometry(srcWidth, srcHeight, state);
  let targetW = geom.sw;
  let targetH = geom.sh;

  if (maxDisplayDim && (targetW > maxDisplayDim || targetH > maxDisplayDim)) {
    const scale = Math.min(maxDisplayDim / targetW, maxDisplayDim / targetH);
    targetW = Math.max(1, Math.round(targetW * scale));
    targetH = Math.max(1, Math.round(targetH * scale));
  }

  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    throw new Error("2D canvas context is unavailable.");
  }

  // Render full rotated frame at preview/export scale if cropping is needed
  const tempCanvas = document.createElement("canvas");
  const scaleX = targetW / geom.sw;
  const scaleY = targetH / geom.sh;
  tempCanvas.width = Math.max(1, Math.round(geom.rotatedWidth * scaleX));
  tempCanvas.height = Math.max(1, Math.round(geom.rotatedHeight * scaleY));
  const tctx = tempCanvas.getContext("2d");
  if (!tctx) {
    throw new Error("2D temporary canvas context is unavailable.");
  }

  const supportsFilter = typeof tctx.filter === "string";
  if (supportsFilter && (state.brightness !== 0 || state.contrast !== 0)) {
    tctx.filter = buildCanvasFilterString(state.brightness, state.contrast);
  }

  tctx.save();
  tctx.translate(tempCanvas.width / 2, tempCanvas.height / 2);
  tctx.rotate((geom.rotationDeg * Math.PI) / 180);
  const drawW =
    geom.rotationDeg === 90 || geom.rotationDeg === 270
      ? tempCanvas.height
      : tempCanvas.width;
  const drawH =
    geom.rotationDeg === 90 || geom.rotationDeg === 270
      ? tempCanvas.width
      : tempCanvas.height;
  tctx.drawImage(source, -drawW / 2, -drawH / 2, drawW, drawH);
  tctx.restore();

  if (!supportsFilter && (state.brightness !== 0 || state.contrast !== 0)) {
    const pixels = tctx.getImageData(0, 0, tempCanvas.width, tempCanvas.height);
    applyBrightnessContrastPixels(pixels, state.brightness, state.contrast);
    tctx.putImageData(pixels, 0, 0);
  }

  ctx.clearRect(0, 0, targetW, targetH);
  ctx.drawImage(
    tempCanvas,
    Math.round(geom.sx * scaleX),
    Math.round(geom.sy * scaleY),
    targetW,
    targetH,
    0,
    0,
    targetW,
    targetH
  );

  return { width: geom.sw, height: geom.sh };
}

export async function exportEditedBlob(originalBlob, decoded, state) {
  if (!isStateEdited(state)) {
    return {
      blob: originalBlob,
      edited: false,
      width: decoded.width,
      height: decoded.height,
    };
  }

  const canvas = document.createElement("canvas");
  const dims = drawTransformedToCanvas(
    decoded.source,
    decoded.width,
    decoded.height,
    canvas,
    state,
    null
  );

  const keepPng = originalBlob.type === "image/png";
  const outputMime = keepPng ? "image/png" : "image/jpeg";
  const outputQuality = keepPng ? undefined : 0.95;

  const exportedBlob = await new Promise((resolve, reject) => {
    canvas.toBlob(
      (result) => {
        if (result) {
          resolve(result);
        } else {
          reject(new Error("Failed to export edited image."));
        }
      },
      outputMime,
      outputQuality
    );
  });

  return {
    blob: exportedBlob,
    edited: true,
    width: dims.width,
    height: dims.height,
  };
}
