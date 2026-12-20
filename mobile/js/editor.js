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
    annotations: [],
    redoStack: [],
  };
}

function _rotatePointCW(pt) {
  return { x: 1 - pt.y, y: pt.x };
}

function _rotateRectCW(rect) {
  // Normalized rect (x, y, w, h) rotated 90 deg clockwise around [0..1]
  return {
    x: 1 - (rect.y + rect.h),
    y: rect.x,
    w: rect.h,
    h: rect.w,
  };
}

export function addAnnotation(state, annotation) {
  const nextList = [...(state.annotations || []), annotation];
  return {
    ...state,
    annotations: nextList,
    redoStack: [],
  };
}

export function undoAnnotation(state) {
  const list = state.annotations || [];
  if (list.length === 0) return state;
  const popped = list[list.length - 1];
  return {
    ...state,
    annotations: list.slice(0, -1),
    redoStack: [...(state.redoStack || []), popped],
  };
}

export function redoAnnotation(state) {
  const redo = state.redoStack || [];
  if (redo.length === 0) return state;
  const restored = redo[redo.length - 1];
  return {
    ...state,
    annotations: [...(state.annotations || []), restored],
    redoStack: redo.slice(0, -1),
  };
}

export function rotateState90(state, deltaDeg = 90) {
  const steps = ((((deltaDeg / 90) % 4) + 4) % 4);
  const nextRot = (((state.rotationDeg + deltaDeg) % 360) + 360) % 360;
  let nextAnnotations = (state.annotations || []).map((ann) => ({ ...ann }));
  for (let s = 0; s < steps; s += 1) {
    nextAnnotations = nextAnnotations.map((ann) => {
      if (ann.type === "pen" || ann.type === "highlighter") {
        return { ...ann, points: (ann.points || []).map(_rotatePointCW) };
      }
      if (ann.type === "arrow") {
        const p1 = _rotatePointCW({ x: ann.x1, y: ann.y1 });
        const p2 = _rotatePointCW({ x: ann.x2, y: ann.y2 });
        return { ...ann, x1: p1.x, y1: p1.y, x2: p2.x, y2: p2.y };
      }
      if (ann.type === "text") {
        const p = _rotatePointCW({ x: ann.x, y: ann.y });
        return { ...ann, x: p.x, y: p.y };
      }
      return { ...ann, ..._rotateRectCW(ann) };
    });
  }
  // Reset normalized crop to full frame on 90-degree orientation change for predictable UX
  return {
    ...state,
    rotationDeg: nextRot,
    cropNorm: { x: 0, y: 0, w: 1, h: 1 },
    annotations: nextAnnotations,
    redoStack: [],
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
  const hasAnnotations = Array.isArray(state.annotations) && state.annotations.length > 0;
  return (
    state.rotationDeg !== 0 ||
    state.brightness !== 0 ||
    state.contrast !== 0 ||
    hasCrop ||
    hasAnnotations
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

/**
 * Pure block-pixelation / box-blur over an ImageData region (for burn-in privacy blur).
 */
export function applyPixelBlurRegion(imageData, blockSize = 12) {
  const w = imageData.width;
  const h = imageData.height;
  const data = imageData.data;
  const step = Math.max(4, Math.round(blockSize));
  for (let by = 0; by < h; by += step) {
    for (let bx = 0; bx < w; bx += step) {
      const bw = Math.min(step, w - bx);
      const bh = Math.min(step, h - by);
      let sr = 0;
      let sg = 0;
      let sb = 0;
      let count = 0;
      for (let y = by; y < by + bh; y += 1) {
        for (let x = bx; x < bx + bw; x += 1) {
          const idx = (y * w + x) * 4;
          sr += data[idx];
          sg += data[idx + 1];
          sb += data[idx + 2];
          count += 1;
        }
      }
      const ar = Math.round(sr / count);
      const ag = Math.round(sg / count);
      const ab = Math.round(sb / count);
      for (let y = by; y < by + bh; y += 1) {
        for (let x = bx; x < bx + bw; x += 1) {
          const idx = (y * w + x) * 4;
          data[idx] = ar;
          data[idx + 1] = ag;
          data[idx + 2] = ab;
          data[idx + 3] = 255;
        }
      }
    }
  }
  return imageData;
}

export function renderAnnotationsToContext(ctx, width, height, annotations) {
  if (!Array.isArray(annotations) || annotations.length === 0) return;
  const baseUnit = Math.max(1, Math.min(width, height));

  for (const ann of annotations) {
    if (!ann || !ann.type) continue;
    ctx.save();
    if (ann.type === "blur") {
      const rx = Math.max(0, Math.min(width - 1, Math.round((ann.x || 0) * width)));
      const ry = Math.max(0, Math.min(height - 1, Math.round((ann.y || 0) * height)));
      const rw = Math.max(1, Math.min(width - rx, Math.round((ann.w || 0) * width)));
      const rh = Math.max(1, Math.min(height - ry, Math.round((ann.h || 0) * height)));
      const block = Math.max(8, Math.round(baseUnit * 0.025));
      const region = ctx.getImageData(rx, ry, rw, rh);
      applyPixelBlurRegion(region, block);
      ctx.putImageData(region, rx, ry);
    } else if (ann.type === "redact") {
      const rx = Math.round((ann.x || 0) * width);
      const ry = Math.round((ann.y || 0) * height);
      const rw = Math.round((ann.w || 0) * width);
      const rh = Math.round((ann.h || 0) * height);
      ctx.fillStyle = ann.color || "#000000";
      ctx.globalAlpha = 1.0;
      ctx.fillRect(rx, ry, rw, rh);
    } else if (ann.type === "rect") {
      const rx = (ann.x || 0) * width;
      const ry = (ann.y || 0) * height;
      const rw = (ann.w || 0) * width;
      const rh = (ann.h || 0) * height;
      ctx.strokeStyle = ann.color || "#6366F1";
      ctx.lineWidth = Math.max(2, (ann.widthNorm || 0.006) * baseUnit);
      ctx.strokeRect(rx, ry, rw, rh);
    } else if (ann.type === "arrow") {
      const x1 = (ann.x1 || 0) * width;
      const y1 = (ann.y1 || 0) * height;
      const x2 = (ann.x2 || 0) * width;
      const y2 = (ann.y2 || 0) * height;
      const lw = Math.max(2, (ann.widthNorm || 0.006) * baseUnit);
      const headLen = Math.max(12, lw * 4);
      const angle = Math.atan2(y2 - y1, x2 - x1);
      ctx.strokeStyle = ann.color || "#EF4444";
      ctx.fillStyle = ann.color || "#EF4444";
      ctx.lineWidth = lw;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(x2, y2);
      ctx.lineTo(x2 - headLen * Math.cos(angle - Math.PI / 6), y2 - headLen * Math.sin(angle - Math.PI / 6));
      ctx.lineTo(x2 - headLen * Math.cos(angle + Math.PI / 6), y2 - headLen * Math.sin(angle + Math.PI / 6));
      ctx.closePath();
      ctx.fill();
    } else if (ann.type === "pen" || ann.type === "highlighter") {
      const pts = ann.points || [];
      if (pts.length > 0) {
        ctx.strokeStyle = ann.color || (ann.type === "highlighter" ? "#FACC15" : "#22C55E");
        ctx.lineWidth = Math.max(
          ann.type === "highlighter" ? 10 : 2,
          (ann.widthNorm || (ann.type === "highlighter" ? 0.032 : 0.006)) * baseUnit
        );
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.globalAlpha = ann.type === "highlighter" ? 0.36 : 1.0;
        ctx.beginPath();
        ctx.moveTo(pts[0].x * width, pts[0].y * height);
        for (let i = 1; i < pts.length; i += 1) {
          ctx.lineTo(pts[i].x * width, pts[i].y * height);
        }
        ctx.stroke();
      }
    } else if (ann.type === "text" && ann.text) {
      const tx = (ann.x || 0) * width;
      const ty = (ann.y || 0) * height;
      const fontSize = Math.max(14, Math.round((ann.sizeNorm || 0.035) * baseUnit));
      ctx.font = `700 ${fontSize}px system-ui, -apple-system, sans-serif`;
      ctx.textBaseline = "middle";
      ctx.lineWidth = Math.max(2, fontSize * 0.16);
      ctx.strokeStyle = "#101114";
      ctx.strokeText(ann.text, tx, ty);
      ctx.fillStyle = ann.color || "#F4F4F5";
      ctx.fillText(ann.text, tx, ty);
    }
    ctx.restore();
  }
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

  // Render annotations, privacy blur, and solid redaction identically at preview & full export res
  renderAnnotationsToContext(tctx, tempCanvas.width, tempCanvas.height, state.annotations);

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
