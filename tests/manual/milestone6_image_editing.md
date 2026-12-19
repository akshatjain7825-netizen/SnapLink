# Milestone 6 — Manual Verification Guide (Mobile Image Editing & Full-Res Export)

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - JS non-destructive state model, 90° rotation geometry, crop clamping, full-resolution crop calculation, and brightness/contrast fallback math executed in Node (`tests/unit/test_mobile_editor_logic.py`).
  - Mobile HTML/CSS/ES module contract and `node --check` validation (`tests/integration/test_mobile_client_assets.py`).
  - Unedited original-byte preservation vs. edited upload pipeline (`tests/integration/test_transfer_api_and_clipboard.py`).
- **Manual (requires physical Android phone + Windows 11 laptop):**
  - Touch-drag freeform crop handles, 90° rotation, brightness/contrast sliders, Reset, and verifying viewport fit without scrolling.
  - Comparing an **unedited** capture (exact bytes preserved) vs. an **edited** capture (full edited resolution, pasted via `Ctrl+V` in MS Paint).

---

## Step-by-Step Verification

1. Capture a photo on the Android phone to enter the Preview screen.
2. **Unedited Check:** Confirm the metadata line shows `<W> × <H> · <KB> · Original Quality` and **Reset** is disabled.
3. **Rotate 90°:** Tap **Rotate 90°** and confirm the preview rotates cleanly and **Reset** becomes enabled.
4. **Freeform Crop:** Tap **Crop**, drag the corner handles and move the box, then tap **Done Crop** to preview the cropped region.
5. **Brightness & Contrast:** Tap **Adjust**, move the **Brightness** and **Contrast** sliders, and verify live preview updates without scrolling.
6. **Reset:** Tap **Reset** and confirm the preview reverts to `<W> × <H> · Original Quality`.
7. **Send Edited Photo:** Re-apply a crop + rotation + brightness tweak and tap **Send to Windows**.
   - **Expected:** Saved file in `Pictures\SnapLink` reflects only your selected edits at full resolution, and `Ctrl+V` in MS Paint pastes the edited image upright.
8. **Send Unedited Photo:** Capture another photo, do not edit it, and tap **Send to Windows**.
   - **Expected:** Exact original bytes are transferred without client canvas re-encoding.
