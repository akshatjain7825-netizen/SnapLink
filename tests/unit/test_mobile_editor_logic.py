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
