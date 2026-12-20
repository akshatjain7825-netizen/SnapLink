# Manual Verification — Milestone 5 (Document & Image Studio)

Verify physical Windows 11 + Android phone behavior for Features 6, 7, 8, 9, and 15.

## M5-1: Document Scanner & Manual Corner Adjustment
1. On mobile web UI, tap **Studio → Scan & PDF**.
2. Tap **Capture / Pick Doc** and photograph a rectangular sheet of paper on a dark desk.
3. Confirm the 4 corner handles appear, drag any corner handle if needed, pick **Enhanced Contrast** or **Black & White**, and tap **Apply Scan**.
4. Confirm the warped document looks rectangular and sharp locally on the phone BEFORE sending.
5. Tap **Send Scan Photo** -> confirm it saves to Windows and copies to clipboard.

## M5-2: Multi-Page PDF Creator
1. Scan or **Add Pages** for 2–3 pages, reorder one page with **↑ / ↓**, and rotate one page with **Rot 90°**.
2. Enter filename `notes_m5.pdf`, select `A4 (150 DPI)`, check **Copy saved PDF file to Windows clipboard**, and tap **Create & Save PDF on Windows**.
3. On Windows, verify `notes_m5.pdf` opens with exact page count, order, and rotations.

## M5-3: Offline OCR
1. Open **Studio → Offline OCR**.
2. Verify status shows **Offline OCR Ready (windows_ocr)** (or **tesseract** if installed) and installed languages (`en-US` / `en-GB` / `eng`).
3. Pick a photo of printed text and tap **Extract Text (Offline OCR)**.
4. Edit the recognized text, then tap **Send to Windows** -> paste (`Ctrl+V`) in Notepad and verify exact edited text.

## M5-4: Image Annotation & Privacy Redaction
1. Capture a photo from **Camera** -> on Preview tap **Annotate**.
2. Draw with **Pen**, **Highlight**, **Arrow**, **Rect**, **Blur**, and **Solid Redact** (recommended for secrets), then test **Undo** and **Redo**.
3. Tap **Send to Windows** -> paste in **Paint** (`Ctrl+V`) and open the saved image from disk: verify all annotations and solid black redaction are burned into the actual saved image pixels (and EXIF/GPS metadata is stripped).

## M5-5: QR & Barcode Scanner
1. Open **Studio → QR / Barcode**, capture or pick a QR code or EAN-13 / Code 128 barcode, and tap **Decode QR / Barcode**.
2. Confirm decoded text appears as inert text (never auto-opens URLs) and **Send to Windows** copies it to clipboard.
