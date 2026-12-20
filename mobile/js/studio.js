/**
 * Studio Controller: Document Scanner + Multi-Page PDF Creator, Offline OCR, and QR/Barcode Scanner.
 */

import { decodeImageSource } from "/js/editor.js";
import { detectCornersFromCanvas, warpDocumentToCanvas } from "/js/scanner.js";
import { generateTransferId } from "/js/uploader.js";

function canvasToJpegBlob(canvas, quality = 0.94) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error("Canvas export failed."))),
      "image/jpeg",
      quality
    );
  });
}

export function createStudioController({
  transferClient,
  isAuthenticatedFn,
  onUnauthorized,
  onToast,
}) {
  const subTabs = Array.from(document.querySelectorAll("#studio-subtabs .studio-subtab"));
  const scanPane = document.getElementById("studio-scan-pane");
  const ocrPane = document.getElementById("studio-ocr-pane");
  const barcodePane = document.getElementById("studio-barcode-pane");

  // --- Scan & PDF elements ---
  const scanInput = document.getElementById("scan-file-input");
  const scanCanvas = document.getElementById("scan-canvas");
  const scanStage = document.getElementById("scan-stage");
  const scanHandlesLayer = document.getElementById("scan-handles-layer");
  const scanMethodLabel = document.getElementById("scan-method-label");
  const scanFilterSelect = document.getElementById("scan-filter-select");
  const scanWarpBtn = document.getElementById("scan-warp-btn");
  const scanSendImgBtn = document.getElementById("scan-send-img-btn");
  const scanAddPdfBtn = document.getElementById("scan-add-pdf-btn");
  const scanErrorEl = document.getElementById("scan-error");

  const pdfAddInput = document.getElementById("pdf-add-pages-input");
  const pdfListEl = document.getElementById("pdf-pages-list");
  const pdfFilenameInput = document.getElementById("pdf-filename-input");
  const pdfPageSizeSelect = document.getElementById("pdf-pagesize-select");
  const pdfCopyChk = document.getElementById("pdf-copy-ref");
  const pdfBuildBtn = document.getElementById("pdf-build-btn");

  // --- OCR elements ---
  const ocrStatusBadge = document.getElementById("ocr-status-badge");
  const ocrLangSelect = document.getElementById("ocr-lang-select");
  const ocrInput = document.getElementById("ocr-file-input");
  const ocrRunBtn = document.getElementById("ocr-run-btn");
  const ocrTextarea = document.getElementById("ocr-output-text");
  const ocrCopyBtn = document.getElementById("ocr-copy-btn");
  const ocrSendBtn = document.getElementById("ocr-send-btn");
  const ocrSaveFileChk = document.getElementById("ocr-save-file");
  const ocrNoteEl = document.getElementById("ocr-note-label");
  const ocrErrorEl = document.getElementById("ocr-error");

  // --- Barcode elements ---
  const barcodeInput = document.getElementById("barcode-file-input");
  const barcodeRunBtn = document.getElementById("barcode-run-btn");
  const barcodeFormatBadge = document.getElementById("barcode-format-badge");
  const barcodeValueBox = document.getElementById("barcode-value-text");
  const barcodeCopyBtn = document.getElementById("barcode-copy-btn");
  const barcodeSendBtn = document.getElementById("barcode-send-btn");
  const barcodeErrorEl = document.getElementById("barcode-error");

  let scanState = null; // { decoded, corners: [{x,y}x4], warpedBlob, method, filename }
  let activeCornerDrag = null;
  const pdfPages = []; // [{ blob, filename, rotationDeg }]
  let pendingPdfTransferId = null;
  let pendingOcrFile = null;
  let pendingBarcodeFile = null;
  let activeSubTab = "scan";

  async function normalizePdfPageFile(file) {
    const isStandardImage = /^image\/(jpeg|jpg|png|webp)$/i.test(file.type || "");
    if (isStandardImage && file.size > 0 && file.size <= 12 * 1024 * 1024) {
      return { blob: file, filename: file.name || `page_${Date.now()}.jpg` };
    }
    const decoded = await decodeImageSource(file);
    try {
      const c = document.createElement("canvas");
      const maxDim = 2400;
      const scale = Math.min(1, maxDim / Math.max(1, decoded.width, decoded.height));
      c.width = Math.max(1, Math.round(decoded.width * scale));
      c.height = Math.max(1, Math.round(decoded.height * scale));
      const ctx = c.getContext("2d");
      ctx.drawImage(decoded.source, 0, 0, c.width, c.height);
      const jpegBlob = await canvasToJpegBlob(c, 0.92);
      const safeName = (file.name || "page").replace(/\.[^.]+$/, "") + ".jpg";
      return { blob: jpegBlob, filename: safeName };
    } finally {
      decoded.release();
    }
  }

  function setError(el, msg) {
    if (!el) return;
    if (!msg) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
    el.scrollIntoView?.({ block: "nearest" });
  }

  function switchSubTab(target) {
    activeSubTab = target;
    for (const btn of subTabs) {
      btn.setAttribute("aria-selected", btn.dataset.studio === target ? "true" : "false");
    }
    scanPane.classList.toggle("hidden", target !== "scan");
    ocrPane.classList.toggle("hidden", target !== "ocr");
    barcodePane.classList.toggle("hidden", target !== "barcode");
    if (target === "ocr") {
      refreshOcrStatus();
    }
  }

  for (const btn of subTabs) {
    btn.addEventListener("click", () => {
      if (btn.dataset.studio) switchSubTab(btn.dataset.studio);
    });
  }

  function renderScanPreview() {
    if (!scanState) return;
    const { decoded, corners, warpedBlob } = scanState;
    const ctx = scanCanvas.getContext("2d");

    if (warpedBlob) {
      scanHandlesLayer.classList.add("hidden");
      decodeImageSource(warpedBlob).then((wdec) => {
        const scale = Math.min(340 / wdec.width, 260 / wdec.height, 1);
        scanCanvas.width = Math.max(1, Math.round(wdec.width * scale));
        scanCanvas.height = Math.max(1, Math.round(wdec.height * scale));
        ctx.drawImage(wdec.source, 0, 0, scanCanvas.width, scanCanvas.height);
        wdec.release();
      });
      return;
    }

    const scale = Math.min(340 / decoded.width, 260 / decoded.height, 1);
    const dw = Math.max(1, Math.round(decoded.width * scale));
    const dh = Math.max(1, Math.round(decoded.height * scale));
    scanCanvas.width = dw;
    scanCanvas.height = dh;
    ctx.drawImage(decoded.source, 0, 0, dw, dh);

    // Draw connecting quadrilateral
    ctx.strokeStyle = "#6366F1";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    corners.forEach((pt, idx) => {
      const px = pt.x * dw;
      const py = pt.y * dh;
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.closePath();
    ctx.stroke();

    scanHandlesLayer.classList.remove("hidden");
    scanHandlesLayer.style.width = `${dw}px`;
    scanHandlesLayer.style.height = `${dh}px`;
    const handleEls = Array.from(scanHandlesLayer.querySelectorAll(".scan-handle"));
    corners.forEach((pt, idx) => {
      const el = handleEls[idx];
      if (el) {
        el.style.left = `${pt.x * 100}%`;
        el.style.top = `${pt.y * 100}%`;
      }
    });
  }

  scanInput.addEventListener("change", async () => {
    const file = scanInput.files && scanInput.files[0];
    if (!file) return;
    setError(scanErrorEl, "");
    if (scanState?.decoded?.release) scanState.decoded.release();
    try {
      const decoded = await decodeImageSource(file);
      const det = detectCornersFromCanvas(decoded.source, decoded.width, decoded.height);
      scanState = {
        decoded,
        corners: det.corners,
        warpedBlob: null,
        method: det.method,
        filename: file.name || `scan_${Date.now()}.jpg`,
      };
      scanMethodLabel.textContent =
        det.method === "edge_quad"
          ? "Auto-detected document edges (drag handles to adjust)"
          : "Weak background contrast — manual corner placement needed";
      scanWarpBtn.disabled = false;
      scanSendImgBtn.disabled = true;
      scanAddPdfBtn.disabled = true;
      renderScanPreview();
    } catch (err) {
      setError(scanErrorEl, err instanceof Error ? err.message : "Could not decode image.");
    }
  });

  scanHandlesLayer.addEventListener("pointerdown", (ev) => {
    const handle = ev.target.closest(".scan-handle");
    if (!handle || !scanState || scanState.warpedBlob) return;
    ev.preventDefault();
    const idx = Number(handle.dataset.corner);
    const rect = scanCanvas.getBoundingClientRect();
    activeCornerDrag = { idx, pointerId: ev.pointerId, rect };
    scanHandlesLayer.setPointerCapture(ev.pointerId);
  });

  scanHandlesLayer.addEventListener("pointermove", (ev) => {
    if (!activeCornerDrag || ev.pointerId !== activeCornerDrag.pointerId || !scanState) return;
    const { idx, rect } = activeCornerDrag;
    const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
    const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / Math.max(1, rect.height)));
    scanState.corners[idx] = { x: nx, y: ny };
    renderScanPreview();
  });

  function stopCornerDrag(ev) {
    if (activeCornerDrag && ev.pointerId === activeCornerDrag.pointerId) {
      activeCornerDrag = null;
    }
  }
  scanHandlesLayer.addEventListener("pointerup", stopCornerDrag);
  scanHandlesLayer.addEventListener("pointercancel", stopCornerDrag);

  scanWarpBtn.addEventListener("click", async () => {
    if (!scanState) return;
    setError(scanErrorEl, "");
    try {
      const mode = scanFilterSelect.value || "enhanced";
      const outCanvas = warpDocumentToCanvas(
        scanState.decoded.source,
        scanState.decoded.width,
        scanState.decoded.height,
        scanState.corners,
        mode
      );
      scanState.warpedBlob = await canvasToJpegBlob(outCanvas, 0.94);
      scanMethodLabel.textContent = `Warped (${outCanvas.width} × ${outCanvas.height}, ${mode})`;
      scanSendImgBtn.disabled = !isAuthenticatedFn();
      scanAddPdfBtn.disabled = false;
      renderScanPreview();
    } catch (err) {
      setError(scanErrorEl, err instanceof Error ? err.message : "Perspective warp failed.");
    }
  });

  scanSendImgBtn.addEventListener("click", async () => {
    if (!scanState?.warpedBlob || !isAuthenticatedFn()) return;
    setError(scanErrorEl, "");
    scanSendImgBtn.disabled = true;
    try {
      const outcome = await transferClient.uploadPhoto({
        blob: scanState.warpedBlob,
        filename: scanState.filename.replace(/\.[^.]+$/, "") + "_scan.jpg",
        transferId: generateTransferId(),
        edited: true,
      });
      if (!outcome.isFullSuccess) {
        setError(scanErrorEl, outcome.data.error_message || "Partial transfer failure.");
      } else if (onToast) {
        onToast(`Sent scanned document (${outcome.elapsedMs.toFixed(0)} ms)`);
      }
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) onUnauthorized();
      setError(scanErrorEl, err instanceof Error ? err.message : "Send failed.");
    } finally {
      scanSendImgBtn.disabled = !isAuthenticatedFn();
    }
  });

  scanAddPdfBtn.addEventListener("click", () => {
    if (!scanState?.warpedBlob) return;
    pdfPages.push({
      blob: scanState.warpedBlob,
      filename: `scan_${pdfPages.length + 1}.jpg`,
      rotationDeg: 0,
    });
    pendingPdfTransferId = null;
    renderPdfPages();
    if (onToast) onToast(`Added scan to PDF (${pdfPages.length} page(s))`);
  });

  pdfAddInput.addEventListener("change", async () => {
    const selected = Array.from(pdfAddInput.files || []);
    pdfAddInput.value = "";
    if (selected.length === 0) return;
    setError(scanErrorEl, "");
    try {
      for (const file of selected) {
        const norm = await normalizePdfPageFile(file);
        pdfPages.push({ blob: norm.blob, filename: norm.filename, rotationDeg: 0 });
      }
      pendingPdfTransferId = null;
      renderPdfPages();
    } catch (err) {
      setError(scanErrorEl, err instanceof Error ? err.message : "Could not load selected page image.");
    }
  });

  function renderPdfPages() {
    pdfListEl.innerHTML = "";
    pdfBuildBtn.disabled = pdfPages.length === 0 || !isAuthenticatedFn();
    if (pdfPages.length === 0) {
      const empty = document.createElement("div");
      empty.className = "queue-item";
      empty.textContent = "Add scanned or gallery pages above to build a multi-page PDF.";
      pdfListEl.appendChild(empty);
      return;
    }

    pdfPages.forEach((p, idx) => {
      const row = document.createElement("div");
      row.className = "queue-item";
      const title = document.createElement("div");
      title.className = "queue-item-title";
      title.textContent = `Page ${idx + 1}: ${p.filename} (${(p.blob.size / 1024).toFixed(1)} KB · Rot ${p.rotationDeg}°)`;
      row.appendChild(title);

      const btns = document.createElement("div");
      btns.className = "inbox-actions";
      const mkBtn = (label, fn, disabled = false) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "btn btn-secondary compact-btn";
        b.textContent = label;
        b.disabled = disabled;
        b.addEventListener("click", fn);
        return b;
      };
      btns.appendChild(mkBtn("↑", () => {
        const tmp = pdfPages[idx - 1];
        pdfPages[idx - 1] = pdfPages[idx];
        pdfPages[idx] = tmp;
        pendingPdfTransferId = null;
        renderPdfPages();
      }, idx === 0));
      btns.appendChild(mkBtn("↓", () => {
        const tmp = pdfPages[idx + 1];
        pdfPages[idx + 1] = pdfPages[idx];
        pdfPages[idx] = tmp;
        pendingPdfTransferId = null;
        renderPdfPages();
      }, idx === pdfPages.length - 1));
      btns.appendChild(mkBtn("Rot 90°", () => {
        p.rotationDeg = (p.rotationDeg + 90) % 360;
        pendingPdfTransferId = null;
        renderPdfPages();
      }));
      btns.appendChild(mkBtn("Remove", () => {
        pdfPages.splice(idx, 1);
        pendingPdfTransferId = null;
        renderPdfPages();
      }));
      row.appendChild(btns);
      pdfListEl.appendChild(row);
    });
  }

  pdfBuildBtn.addEventListener("click", async () => {
    if (pdfPages.length === 0 || !isAuthenticatedFn()) return;
    setError(scanErrorEl, "");
    if (!pendingPdfTransferId) {
      pendingPdfTransferId = generateTransferId();
    }
    pdfBuildBtn.disabled = true;
    pdfBuildBtn.textContent = "Uploading pages...";
    try {
      const outcome = await transferClient.createPdf({
        pages: pdfPages,
        transferId: pendingPdfTransferId,
        filename: pdfFilenameInput.value.trim() || "SnapLink_Scan.pdf",
        pageSize: pdfPageSizeSelect.value || "fit",
        copyFileRef: Boolean(pdfCopyChk.checked),
        onProgress: (loaded, total) => {
          const pct = total > 0 ? Math.round((loaded / total) * 100) : 0;
          pdfBuildBtn.textContent = pct < 100 ? `Uploading (${pct}%)...` : "Building PDF on Windows...";
        },
      });
      if (onToast) onToast(`Saved PDF '${outcome.data.saved_filename}' (${pdfPages.length} pages)`);
      pdfPages.length = 0;
      pendingPdfTransferId = null;
      renderPdfPages();
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) onUnauthorized();
      setError(scanErrorEl, err instanceof Error ? err.message : "PDF creation failed.");
    } finally {
      pdfBuildBtn.textContent = "Create & Save PDF on Windows";
      pdfBuildBtn.disabled = pdfPages.length === 0 || !isAuthenticatedFn();
    }
  });

  // --- OCR logic ---
  async function refreshOcrStatus() {
    if (!isAuthenticatedFn()) return;
    try {
      const caps = await transferClient.getOcrStatus();
      if (caps.available) {
        ocrStatusBadge.textContent = `Offline OCR Ready (${caps.preferred_engine})`;
        ocrLangSelect.innerHTML = "";
        (caps.languages || ["en"]).forEach((lang) => {
          const opt = document.createElement("option");
          opt.value = lang;
          opt.textContent = lang;
          ocrLangSelect.appendChild(opt);
        });
      } else {
        ocrStatusBadge.textContent = "OCR Engine Unavailable";
      }
      ocrNoteEl.textContent = caps.accuracy_note || "";
    } catch {
      ocrStatusBadge.textContent = "Could not query OCR capabilities";
    }
  }

  ocrInput.addEventListener("change", () => {
    pendingOcrFile = ocrInput.files && ocrInput.files[0];
    ocrRunBtn.disabled = !pendingOcrFile || !isAuthenticatedFn();
    setError(ocrErrorEl, "");
  });

  ocrRunBtn.addEventListener("click", async () => {
    if (!pendingOcrFile || !isAuthenticatedFn()) return;
    setError(ocrErrorEl, "");
    ocrRunBtn.disabled = true;
    ocrRunBtn.textContent = "Recognizing...";
    try {
      const res = await transferClient.runOcr({
        blob: pendingOcrFile,
        filename: pendingOcrFile.name,
        language: ocrLangSelect.value || "en",
      });
      ocrTextarea.value = res.text || "";
      ocrNoteEl.textContent = `${res.engine} (${res.language}) · ${res.duration_ms} ms — ${res.accuracy_note}`;
      ocrCopyBtn.disabled = !ocrTextarea.value;
      ocrSendBtn.disabled = !ocrTextarea.value || !isAuthenticatedFn();
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) onUnauthorized();
      setError(ocrErrorEl, err instanceof Error ? err.message : "OCR failed.");
    } finally {
      ocrRunBtn.textContent = "Extract Text (Offline OCR)";
      ocrRunBtn.disabled = !pendingOcrFile || !isAuthenticatedFn();
    }
  });

  ocrTextarea.addEventListener("input", () => {
    ocrCopyBtn.disabled = !ocrTextarea.value;
    ocrSendBtn.disabled = !ocrTextarea.value || !isAuthenticatedFn();
  });

  ocrCopyBtn.addEventListener("click", async () => {
    if (!ocrTextarea.value) return;
    try {
      await navigator.clipboard.writeText(ocrTextarea.value);
      if (onToast) onToast("Copied OCR text to phone clipboard");
    } catch {
      setError(ocrErrorEl, "Clipboard write unavailable in browser.");
    }
  });

  ocrSendBtn.addEventListener("click", async () => {
    if (!ocrTextarea.value || !isAuthenticatedFn()) return;
    setError(ocrErrorEl, "");
    try {
      const outcome = await transferClient.sendText({
        transferId: generateTransferId(),
        text: ocrTextarea.value,
        kind: "ocr",
        copyToClipboard: true,
        saveToFile: Boolean(ocrSaveFileChk.checked),
      });
      if (onToast) onToast(`Sent OCR text (${outcome.elapsedMs.toFixed(0)} ms)`);
    } catch (err) {
      setError(ocrErrorEl, err instanceof Error ? err.message : "Send failed.");
    }
  });

  // --- QR & Barcode logic (BarcodeDetector -> Local Python Fallback) ---
  barcodeInput.addEventListener("change", () => {
    pendingBarcodeFile = barcodeInput.files && barcodeInput.files[0];
    barcodeRunBtn.disabled = !pendingBarcodeFile;
    setError(barcodeErrorEl, "");
  });

  barcodeRunBtn.addEventListener("click", async () => {
    if (!pendingBarcodeFile) return;
    setError(barcodeErrorEl, "");
    barcodeRunBtn.disabled = true;
    barcodeRunBtn.textContent = "Decoding...";
    try {
      let decodedList = [];
      if (typeof window.BarcodeDetector === "function") {
        try {
          const detector = new window.BarcodeDetector({
            formats: ["qr_code", "ean_13", "ean_8", "upc_a", "code_128", "code_39"],
          });
          const bmp = await createImageBitmap(pendingBarcodeFile);
          try {
            const dets = await detector.detect(bmp);
            decodedList = dets.map((d) => ({ format: d.format, raw_value: d.rawValue }));
          } finally {
            bmp.close();
          }
        } catch {
          decodedList = [];
        }
      }

      if (decodedList.length === 0 && isAuthenticatedFn()) {
        const srv = await transferClient.decodeBarcodeServer(pendingBarcodeFile, pendingBarcodeFile.name);
        decodedList = srv.results || [];
      }

      if (decodedList.length === 0) {
        barcodeFormatBadge.textContent = "No code found";
        barcodeValueBox.value = "";
        barcodeCopyBtn.disabled = true;
        barcodeSendBtn.disabled = true;
        setError(barcodeErrorEl, "No readable QR, Code 128, or EAN-13/UPC-A found.");
      } else {
        const first = decodedList[0];
        barcodeFormatBadge.textContent = String(first.format || "decoded").toUpperCase();
        barcodeValueBox.value = first.raw_value || "";
        barcodeCopyBtn.disabled = !barcodeValueBox.value;
        barcodeSendBtn.disabled = !barcodeValueBox.value || !isAuthenticatedFn();
      }
    } catch (err) {
      setError(barcodeErrorEl, err instanceof Error ? err.message : "Barcode scan failed.");
    } finally {
      barcodeRunBtn.textContent = "Decode QR / Barcode";
      barcodeRunBtn.disabled = !pendingBarcodeFile;
    }
  });

  barcodeCopyBtn.addEventListener("click", async () => {
    if (!barcodeValueBox.value) return;
    try {
      await navigator.clipboard.writeText(barcodeValueBox.value);
      if (onToast) onToast("Copied decoded code to phone clipboard");
    } catch {
      setError(barcodeErrorEl, "Clipboard write unavailable.");
    }
  });

  barcodeSendBtn.addEventListener("click", async () => {
    if (!barcodeValueBox.value || !isAuthenticatedFn()) return;
    setError(barcodeErrorEl, "");
    try {
      const outcome = await transferClient.sendText({
        transferId: generateTransferId(),
        text: barcodeValueBox.value,
        kind: "barcode",
        copyToClipboard: true,
        saveToFile: false,
      });
      if (onToast) onToast(`Sent decoded barcode text (${outcome.elapsedMs.toFixed(0)} ms)`);
    } catch (err) {
      setError(barcodeErrorEl, err instanceof Error ? err.message : "Send failed.");
    }
  });

  function refreshAuthState() {
    const auth = isAuthenticatedFn();
    scanSendImgBtn.disabled = !auth || !scanState?.warpedBlob;
    pdfBuildBtn.disabled = !auth || pdfPages.length === 0;
    ocrRunBtn.disabled = !auth || !pendingOcrFile;
    ocrSendBtn.disabled = !auth || !ocrTextarea.value;
    barcodeSendBtn.disabled = !auth || !barcodeValueBox.value;
    if (auth && activeSubTab === "ocr") {
      refreshOcrStatus();
    }
  }

  renderPdfPages();
  return { refreshAuthState, refreshOcrStatus };
}
