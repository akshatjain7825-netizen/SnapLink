"""Generate a multi-resolution Windows .ico icon for SnapLink using Pillow."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def build_icon(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base_size = 256
    img = Image.new("RGBA", (base_size, base_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded indigo badge (#6366F1)
    draw.rounded_rectangle((16, 16, 240, 240), radius=52, fill=(99, 102, 241, 255))

    # Minimal viewfinder outline + lens circle in crisp white
    draw.rounded_rectangle((56, 72, 200, 184), radius=24, outline=(255, 255, 255, 255), width=14)
    draw.ellipse((98, 98, 158, 158), outline=(255, 255, 255, 255), width=14)

    # Green status dot (#22C55E)
    draw.ellipse((174, 174, 228, 228), fill=(34, 197, 94, 255), outline=(16, 17, 20, 255), width=8)

    img.save(
        output_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return output_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "resources" / "snaplink.ico"
    print(f"Generated icon at {build_icon(target)}")
