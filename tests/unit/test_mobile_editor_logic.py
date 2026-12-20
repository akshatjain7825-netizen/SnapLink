"""Unit tests executing mobile/js/editor.js pure math & pixel helpers via Node."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def _run_node_editor(script_body: str) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available for JS unit test execution")

    editor_uri = (Path(__file__).resolve().parents[2] / "mobile" / "js" / "editor.js").as_uri()
    full_script = f"""
    import * as ed from {json.dumps(editor_uri)};
    {script_body}
    """
    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", full_script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node script failed: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_editor_state_defaults_rotation_crop_and_reset() -> None:
    res = _run_node_editor(
        """
        const def = ed.createDefaultEditState();
        const defEdited = ed.isStateEdited(def);

        const rot90 = ed.rotateState90(def, 90);
        const geom90 = ed.computeExportGeometry(4000, 3000, rot90);

        const cropped = {
          ...rot90,
          cropNorm: ed.clampCropNorm({ x: 0.1, y: 0.2, w: 0.5, h: 0.5 }),
          brightness: 15,
          contrast: -10,
        };
        const geomCrop = ed.computeExportGeometry(4000, 3000, cropped);
        const filterStr = ed.buildCanvasFilterString(cropped.brightness, cropped.contrast);

        const clampedTiny = ed.clampCropNorm({ x: 0.99, y: 0.99, w: 0.01, h: 0.01 });

        console.log(JSON.stringify({
          defEdited,
          rot90Deg: rot90.rotationDeg,
          rotEdited: ed.isStateEdited(rot90),
          geom90,
          geomCrop,
          filterStr,
          clampedTiny,
        }));
        """
    )
    assert res["defEdited"] is False
    assert res["rot90Deg"] == 90
    assert res["rotEdited"] is True
    assert res["geom90"]["rotatedWidth"] == 3000
    assert res["geom90"]["rotatedHeight"] == 4000
    assert res["geom90"]["sw"] == 3000 and res["geom90"]["sh"] == 4000

    # Cropped 50%x50% of rotated 3000x4000 -> 1500x2000 at full resolution
    assert res["geomCrop"]["sx"] == 300
    assert res["geomCrop"]["sy"] == 800
    assert res["geomCrop"]["sw"] == 1500
    assert res["geomCrop"]["sh"] == 2000
    assert res["filterStr"] == "brightness(115%) contrast(90%)"
    assert res["clampedTiny"]["w"] >= 0.08
    assert res["clampedTiny"]["h"] >= 0.08


def test_editor_pixel_brightness_contrast_fallback() -> None:
    res = _run_node_editor(
        """
        const img = { data: new Uint8ClampedArray([100, 128, 250, 255]) };
        ed.applyBrightnessContrastPixels(img, 20, 10);
        console.log(JSON.stringify({ pixels: Array.from(img.data) }));
        """
    )
    r, g, b, a = res["pixels"]
    assert a == 255
    assert r > 100
    assert g > 128
    assert b == 255


def test_editor_annotations_undo_redo_rotation_and_privacy_blur() -> None:
    res = _run_node_editor(
        """
        let st = ed.createDefaultEditState();
        st = ed.addAnnotation(st, { type: "redact", x: 0.1, y: 0.2, w: 0.3, h: 0.1 });
        st = ed.addAnnotation(st, { type: "pen", points: [{ x: 0.2, y: 0.3 }], color: "#22C55E" });
        const afterAddCount = st.annotations.length;
        const editedAfterAdd = ed.isStateEdited(st);

        st = ed.undoAnnotation(st);
        const afterUndoCount = st.annotations.length;
        st = ed.redoAnnotation(st);
        const afterRedoCount = st.annotations.length;

        const rot = ed.rotateState90(st, 90);
        const rotRect = rot.annotations[0];

        // Verify pure pixel blur alters region non-trivially without losing alpha
        const w = 8, h = 8;
        const data = new Uint8ClampedArray(w * h * 4);
        for (let i = 0; i < w * h; i += 1) {
          const val = (i % 2 === 0) ? 250 : 10;
          data[i * 4] = val;
          data[i * 4 + 1] = val;
          data[i * 4 + 2] = val;
          data[i * 4 + 3] = 255;
        }
        ed.applyPixelBlurRegion({ width: w, height: h, data }, 4);

        console.log(JSON.stringify({
          afterAddCount,
          editedAfterAdd,
          afterUndoCount,
          afterRedoCount,
          rotRect,
          blurredFirstPx: [data[0], data[1], data[2], data[3]],
        }));
        """
    )
    assert res["afterAddCount"] == 2
    assert res["editedAfterAdd"] is True
    assert res["afterUndoCount"] == 1
    assert res["afterRedoCount"] == 2
    # Rotate (x=0.1, y=0.2, w=0.3, h=0.1) CW 90 deg -> x = 1 - (0.2+0.1) = 0.7, y = 0.1
    assert abs(res["rotRect"]["x"] - 0.7) < 1e-6
    assert abs(res["rotRect"]["y"] - 0.1) < 1e-6
    assert res["blurredFirstPx"][0] == 130 and res["blurredFirstPx"][3] == 255
