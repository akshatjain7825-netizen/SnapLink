/**
 * On-device Document Scanner: edge-based quad corner detector, manual corner clamping,
 * 8x8 homography perspective warp, and Color/Enhanced/Grayscale/B&W filters in Canvas.
 */

function solveLinear8(matrix, rhs) {
  const n = rhs.length;
  const aug = matrix.map((row, i) => [...row, rhs[i]]);
  for (let col = 0; col < n; col += 1) {
    let pivotRow = col;
    for (let r = col + 1; r < n; r += 1) {
      if (Math.abs(aug[r][col]) > Math.abs(aug[pivotRow][col])) {
        pivotRow = r;
      }
    }
    if (Math.abs(aug[pivotRow][col]) < 1e-10) {
      return null;
    }
    const tmp = aug[col];
    aug[col] = aug[pivotRow];
    aug[pivotRow] = tmp;

    const pivot = aug[col][col];
    for (let j = col; j <= n; j += 1) {
      aug[col][j] /= pivot;
    }
    for (let r = 0; r < n; r += 1) {
      if (r === col) continue;
      const factor = aug[r][col];
      if (Math.abs(factor) > 0) {
        for (let j = col; j <= n; j += 1) {
          aug[r][j] -= factor * aug[col][j];
        }
      }
    }
  }
  return aug.map((row) => row[n]);
}

function quadArea(pts) {
  let area = 0;
  for (let i = 0; i < 4; i += 1) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % 4];
    area += x1 * y2 - x2 * y1;
  }
  return Math.abs(area) * 0.5;
}

export function detectCornersFromCanvas(source, width, height) {
  const maxSide = 240;
  const scale = Math.min(1, maxSide / Math.max(width, height));
  const aw = Math.max(32, Math.round(width * scale));
  const ah = Math.max(32, Math.round(height * scale));

  const c = document.createElement("canvas");
  c.width = aw;
  c.height = ah;
  const ctx = c.getContext("2d");
  ctx.drawImage(source, 0, 0, aw, ah);
  const data = ctx.getImageData(0, 0, aw, ah).data;

  const gray = new Uint8Array(aw * ah);
  for (let i = 0; i < aw * ah; i += 1) {
    const k = i * 4;
    gray[i] = Math.round(data[k] * 0.299 + data[k + 1] * 0.587 + data[k + 2] * 0.114);
  }

  const border = [];
  for (let x = 0; x < aw; x += 1) {
    border.push(gray[x], gray[(ah - 1) * aw + x]);
  }
  for (let y = 1; y < ah - 1; y += 1) {
    border.push(gray[y * aw], gray[y * aw + (aw - 1)]);
  }
  border.sort((a, b) => a - b);
  const bgMedian = border[Math.floor(border.length / 2)] || 0;

  const fgPts = [];
  const edgePts = [];
  for (let y = 2; y < ah - 2; y += 1) {
    for (let x = 2; x < aw - 2; x += 1) {
      const idx = y * aw + x;
      const gx = Math.abs(gray[idx + 1] - gray[idx - 1]);
      const gy = Math.abs(gray[idx + aw] - gray[idx - aw]);
      if (gx + gy >= 42) edgePts.push([x, y]);
      if (Math.abs(gray[idx] - bgMedian) >= 28) fgPts.push([x, y]);
    }
  }

  const pts = fgPts.length >= aw * ah * 0.08 ? fgPts : edgePts;
  const fallback = [
    { x: 0.08, y: 0.08 },
    { x: 0.92, y: 0.08 },
    { x: 0.92, y: 0.92 },
    { x: 0.08, y: 0.92 },
  ];

  if (pts.length < 40) {
    return { corners: fallback, method: "fallback_inset", confidence: 0.25 };
  }

  let tl = pts[0];
  let br = pts[0];
  let tr = pts[0];
  let bl = pts[0];
  for (const p of pts) {
    const s = p[0] + p[1];
    const d = p[0] - p[1];
    if (s < tl[0] + tl[1]) tl = p;
    if (s > br[0] + br[1]) br = p;
    if (d > tr[0] - tr[1]) tr = p;
    if (d < bl[0] - bl[1]) bl = p;
  }

  const areaRatio = quadArea([tl, tr, br, bl]) / (aw * ah);
  if (areaRatio < 0.1 || areaRatio > 0.99) {
    return { corners: fallback, method: "fallback_inset", confidence: 0.25 };
  }

  return {
    corners: [tl, tr, br, bl].map(([x, y]) => ({
      x: Math.max(0, Math.min(1, x / (aw - 1))),
      y: Math.max(0, Math.min(1, y / (ah - 1))),
    })),
    method: "edge_quad",
    confidence: Math.min(0.95, 0.45 + areaRatio * 0.5),
  };
}

export function warpDocumentToCanvas(source, width, height, corners, mode = "enhanced", maxOutDim = 2400) {
  const srcPts = corners.map((c) => [c.x * (width - 1), c.y * (height - 1)]);
  const topW = Math.hypot(srcPts[1][0] - srcPts[0][0], srcPts[1][1] - srcPts[0][1]);
  const botW = Math.hypot(srcPts[2][0] - srcPts[3][0], srcPts[2][1] - srcPts[3][1]);
  const leftH = Math.hypot(srcPts[3][0] - srcPts[0][0], srcPts[3][1] - srcPts[0][1]);
  const rightH = Math.hypot(srcPts[2][0] - srcPts[1][0], srcPts[2][1] - srcPts[1][1]);

  let outW = Math.max(32, Math.round(Math.max(topW, botW)));
  let outH = Math.max(32, Math.round(Math.max(leftH, rightH)));
  if (outW > maxOutDim || outH > maxOutDim) {
    const s = Math.min(maxOutDim / outW, maxOutDim / outH);
    outW = Math.max(32, Math.round(outW * s));
    outH = Math.max(32, Math.round(outH * s));
  }

  const dstPts = [
    [0, 0],
    [outW - 1, 0],
    [outW - 1, outH - 1],
    [0, outH - 1],
  ];

  const matrix = [];
  const rhs = [];
  for (let i = 0; i < 4; i += 1) {
    const [X, Y] = srcPts[i];
    const [x, y] = dstPts[i];
    matrix.push([x, y, 1, 0, 0, 0, -X * x, -X * y]);
    rhs.push(X);
    matrix.push([0, 0, 0, x, y, 1, -Y * x, -Y * y]);
    rhs.push(Y);
  }
  const h = solveLinear8(matrix, rhs);
  if (!h) {
    throw new Error("Invalid document corner geometry.");
  }

  const srcCanvas = document.createElement("canvas");
  srcCanvas.width = width;
  srcCanvas.height = height;
  const sctx = srcCanvas.getContext("2d");
  sctx.drawImage(source, 0, 0, width, height);
  const srcData = sctx.getImageData(0, 0, width, height).data;

  const outCanvas = document.createElement("canvas");
  outCanvas.width = outW;
  outCanvas.height = outH;
  const octx = outCanvas.getContext("2d");
  const outImg = octx.createImageData(outW, outH);
  const outData = outImg.data;

  const [a, b, c, d, e, f, g, hh] = h;
  for (let y = 0; y < outH; y += 1) {
    for (let x = 0; x < outW; x += 1) {
      const denom = g * x + hh * y + 1;
      const sx = (a * x + b * y + c) / denom;
      const sy = (d * x + e * y + f) / denom;
      const x0 = Math.max(0, Math.min(width - 2, Math.floor(sx)));
      const y0 = Math.max(0, Math.min(height - 2, Math.floor(sy)));
      const fx = Math.max(0, Math.min(1, sx - x0));
      const fy = Math.max(0, Math.min(1, sy - y0));

      const i00 = (y0 * width + x0) * 4;
      const i10 = i00 + 4;
      const i01 = i00 + width * 4;
      const i11 = i01 + 4;
      const oi = (y * outW + x) * 4;

      for (let ch = 0; ch < 3; ch += 1) {
        const top = srcData[i00 + ch] * (1 - fx) + srcData[i10 + ch] * fx;
        const bot = srcData[i01 + ch] * (1 - fx) + srcData[i11 + ch] * fx;
        let val = top * (1 - fy) + bot * fy;
        if (mode === "enhanced") {
          val = (val - 128) * 1.24 + 134;
        }
        outData[oi + ch] = val < 0 ? 0 : val > 255 ? 255 : Math.round(val);
      }
      if (mode === "grayscale" || mode === "bw") {
        const lum = Math.round(outData[oi] * 0.299 + outData[oi + 1] * 0.587 + outData[oi + 2] * 0.114);
        const finalV = mode === "bw" ? (lum > 142 ? 255 : 22) : Math.max(0, Math.min(255, Math.round((lum - 128) * 1.15 + 128)));
        outData[oi] = finalV;
        outData[oi + 1] = finalV;
        outData[oi + 2] = finalV;
      }
      outData[oi + 3] = 255;
    }
  }

  octx.putImageData(outImg, 0, 0);
  return outCanvas;
}
