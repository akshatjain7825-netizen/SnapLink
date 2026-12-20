"""Offline document corner detection, perspective homography warp, and scan enhancement."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Sequence

from PIL import Image, ImageFilter, ImageOps

from shared.protocol.constants import DEFAULT_MAX_IMAGE_DIMENSION, DEFAULT_MAX_IMAGE_PIXELS
from windows.app.services.image_validator import ImageValidationError, validate_image_payload

SCAN_MODES = ("color", "enhanced", "grayscale", "bw")


class ScannerError(RuntimeError):
    """Raised when document scanning or perspective warp inputs are invalid."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class DetectedDocumentQuad:
    """Normalized [tl, tr, br, bl] corners in 0..1 image coordinates."""

    corners_norm: list[tuple[float, float]]
    method: str  # "edge_quad" | "fallback_inset"
    confidence: float
    width: int
    height: int


def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve NxN dense linear system via Gaussian elimination with partial pivoting."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-10:
            raise ScannerError("singular_homography", "Corners do not form a valid non-degenerate quadrilateral.", 400)
        aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot

        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if abs(factor) > 0:
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]

    return [aug[i][n] for i in range(n)]


def compute_perspective_coeffs(
    src_pts: Sequence[tuple[float, float]],
    dst_pts: Sequence[tuple[float, float]],
) -> tuple[float, float, float, float, float, float, float, float]:
    """Compute Pillow Image.Transform.PERSPECTIVE 8-tuple mapping dst (x, y) -> src (X, Y)."""
    if len(src_pts) != 4 or len(dst_pts) != 4:
        raise ScannerError("invalid_corners", "Exactly 4 corner points are required.", 400)

    matrix: list[list[float]] = []
    rhs: list[float] = []
    # Pillow maps output (x, y) -> input (X, Y):
    # X = (a*x + b*y + c) / (g*x + h*y + 1)
    # Y = (d*x + e*y + f) / (g*x + h*y + 1)
    for (X, Y), (x, y) in zip(src_pts, dst_pts):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -X * x, -X * y])
        rhs.append(float(X))
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -Y * x, -Y * y])
        rhs.append(float(Y))

    coeffs = _solve_linear_system(matrix, rhs)
    return (
        coeffs[0],
        coeffs[1],
        coeffs[2],
        coeffs[3],
        coeffs[4],
        coeffs[5],
        coeffs[6],
        coeffs[7],
    )


def _order_quad_points(pts: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Order 4 points consistently as [top-left, top-right, bottom-right, bottom-left]."""
    by_sum = sorted(pts, key=lambda p: p[0] + p[1])
    tl = by_sum[0]
    br = by_sum[-1]
    remaining = [p for p in pts if p not in (tl, br)]
    if len(remaining) < 2:
        remaining = by_sum[1:3]
    by_diff = sorted(remaining, key=lambda p: p[1] - p[0])
    tr = by_diff[0]
    bl = by_diff[-1]
    return [tl, tr, br, bl]


def _quad_area(pts: Sequence[tuple[float, float]]) -> float:
    area = 0.0
    for i in range(4):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % 4]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def detect_document_corners(img: Image.Image) -> DetectedDocumentQuad:
    """Detect probable 4 document corners cleanly; returns honest inset fallback if contrast is weak."""
    rgb = ImageOps.exif_transpose(img).convert("RGB")
    orig_w, orig_h = rgb.size

    # Downsample for fast edge analysis
    max_side = 280
    scale = min(1.0, max_side / max(orig_w, orig_h))
    aw = max(32, int(round(orig_w * scale)))
    ah = max(32, int(round(orig_h * scale)))
    small = rgb.resize((aw, ah), Image.Resampling.BILINEAR)
    gray = small.convert("L").filter(ImageFilter.GaussianBlur(radius=1.0))
    px = gray.load()

    # Estimate background intensity from 2-pixel image perimeter border
    border_vals: list[int] = []
    for x in range(aw):
        border_vals.append(px[x, 0])
        border_vals.append(px[x, ah - 1])
    for y in range(1, ah - 1):
        border_vals.append(px[0, y])
        border_vals.append(px[aw - 1, y])
    border_vals.sort()
    bg_median = border_vals[len(border_vals) // 2]

    # Collect strong edge + brightness-contrast foreground pixels
    edge_pts: list[tuple[int, int]] = []
    fg_pts: list[tuple[int, int]] = []
    for y in range(2, ah - 2):
        for x in range(2, aw - 2):
            c = px[x, y]
            gx = abs(px[x + 1, y] - px[x - 1, y])
            gy = abs(px[x, y + 1] - px[x, y - 1])
            grad = gx + gy
            diff_bg = abs(c - bg_median)
            if grad >= 42:
                edge_pts.append((x, y))
            if diff_bg >= 28:
                fg_pts.append((x, y))

    candidate_pts = fg_pts if len(fg_pts) >= (aw * ah * 0.08) else edge_pts
    fallback = [(0.08, 0.08), (0.92, 0.08), (0.92, 0.92), (0.08, 0.92)]

    if len(candidate_pts) < 40:
        return DetectedDocumentQuad(
            corners_norm=fallback,
            method="fallback_inset",
            confidence=0.25,
            width=orig_w,
            height=orig_h,
        )

    # Extreme-diagonal projection finds tight tilted quadrilateral corners cleanly
    tl = min(candidate_pts, key=lambda p: p[0] + p[1])
    br = max(candidate_pts, key=lambda p: p[0] + p[1])
    tr = max(candidate_pts, key=lambda p: p[0] - p[1])
    bl = min(candidate_pts, key=lambda p: p[0] - p[1])

    quad_px = _order_quad_points([tl, tr, br, bl])
    area_ratio = _quad_area(quad_px) / float(aw * ah)
    if area_ratio < 0.10 or area_ratio > 0.99:
        return DetectedDocumentQuad(
            corners_norm=fallback,
            method="fallback_inset",
            confidence=0.25,
            width=orig_w,
            height=orig_h,
        )

    norm_pts = [
        (max(0.0, min(1.0, x / float(aw - 1))), max(0.0, min(1.0, y / float(ah - 1))))
        for (x, y) in quad_px
    ]
    return DetectedDocumentQuad(
        corners_norm=norm_pts,
        method="edge_quad",
        confidence=round(min(0.95, 0.45 + area_ratio * 0.5), 2),
        width=orig_w,
        height=orig_h,
    )


def _apply_scan_enhancement(img: Image.Image, mode: str) -> Image.Image:
    if mode == "color":
        return img
    if mode == "enhanced":
        auto = ImageOps.autocontrast(img, cutoff=1)
        return auto.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=3))
    if mode == "grayscale":
        gray = ImageOps.grayscale(img)
        return ImageOps.autocontrast(gray, cutoff=1).convert("RGB")
    if mode == "bw":
        gray = ImageOps.grayscale(img)
        blur_rad = max(8, min(gray.width, gray.height) // 28)
        local_bg = gray.filter(ImageFilter.BoxBlur(radius=blur_rad))
        # Adaptive local contrast threshold without shadow smudges
        src_bytes = gray.tobytes()
        bg_bytes = local_bg.tobytes()
        out = bytearray(len(src_bytes))
        for i in range(len(src_bytes)):
            out[i] = 255 if (src_bytes[i] + 10) >= bg_bytes[i] else 20
        bw = Image.frombytes("L", gray.size, bytes(out))
        return bw.convert("RGB")
    raise ScannerError("invalid_scan_mode", f"Unsupported scan mode '{mode}'.", 400)


def warp_document_perspective(
    img: Image.Image,
    corners_norm: Sequence[Sequence[float]],
    *,
    mode: str = "color",
    rotation_deg: int = 0,
    max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> Image.Image:
    """Warp a document quadrilateral at full bounded resolution and apply enhancement mode."""
    if mode not in SCAN_MODES:
        raise ScannerError("invalid_scan_mode", f"Mode must be one of {SCAN_MODES}.", 400)
    if len(corners_norm) != 4:
        raise ScannerError("invalid_corners", "Exactly 4 corner points are required.", 400)

    rgb = ImageOps.exif_transpose(img).convert("RGB")
    w, h = rgb.size
    src_pts: list[tuple[float, float]] = []
    for pt in corners_norm:
        if len(pt) != 2:
            raise ScannerError("invalid_corners", "Each corner must be [x, y].", 400)
        nx = max(0.0, min(1.0, float(pt[0])))
        ny = max(0.0, min(1.0, float(pt[1])))
        src_pts.append((nx * (w - 1), ny * (h - 1)))

    if _quad_area(src_pts) < 16.0:
        raise ScannerError("degenerate_quad", "Selected document area is too small.", 400)

    tl, tr, br, bl = src_pts
    top_w = math.hypot(tr[0] - tl[0], tr[1] - tl[1])
    bot_w = math.hypot(br[0] - bl[0], br[1] - bl[1])
    left_h = math.hypot(bl[0] - tl[0], bl[1] - tl[1])
    right_h = math.hypot(br[0] - tr[0], br[1] - tr[1])

    out_w = max(16, int(round(max(top_w, bot_w))))
    out_h = max(16, int(round(max(left_h, right_h))))

    # Enforce resolution bounds safely
    if out_w > max_dimension or out_h > max_dimension:
        scale = min(max_dimension / out_w, max_dimension / out_h)
        out_w = max(16, int(round(out_w * scale)))
        out_h = max(16, int(round(out_h * scale)))
    if out_w * out_h > max_pixels:
        scale = math.sqrt(max_pixels / float(out_w * out_h))
        out_w = max(16, int(round(out_w * scale)))
        out_h = max(16, int(round(out_h * scale)))

    dst_pts = [(0.0, 0.0), (float(out_w - 1), 0.0), (float(out_w - 1), float(out_h - 1)), (0.0, float(out_h - 1))]
    coeffs = compute_perspective_coeffs(src_pts, dst_pts)
    warped = rgb.transform((out_w, out_h), Image.Transform.PERSPECTIVE, coeffs, resample=Image.Resampling.BICUBIC)

    rot = (((int(rotation_deg) % 360) + 360) % 360)
    if rot == 90:
        warped = warped.transpose(Image.Transpose.ROTATE_270)
    elif rot == 180:
        warped = warped.transpose(Image.Transpose.ROTATE_180)
    elif rot == 270:
        warped = warped.transpose(Image.Transpose.ROTATE_90)

    return _apply_scan_enhancement(warped, mode)


def process_scan_bytes(
    image_bytes: bytes,
    *,
    corners_norm: Sequence[Sequence[float]] | None = None,
    mode: str = "enhanced",
    rotation_deg: int = 0,
    max_upload_bytes: int = 30 * 1024 * 1024,
) -> tuple[bytes, DetectedDocumentQuad, tuple[int, int]]:
    """Validate uploaded image bytes, detect/apply perspective warp, and encode high-quality JPEG."""
    try:
        validate_image_payload(image_bytes, max_upload_bytes=max_upload_bytes)
    except ImageValidationError as exc:
        raise ScannerError(exc.code, exc.message, 400) from exc

    with Image.open(io.BytesIO(image_bytes)) as img:
        detected = detect_document_corners(img)
        active_corners = list(corners_norm) if corners_norm is not None else detected.corners_norm
        warped = warp_document_perspective(
            img,
            active_corners,
            mode=mode,
            rotation_deg=rotation_deg,
        )
        out_buf = io.BytesIO()
        warped.save(out_buf, format="JPEG", quality=95)
        return out_buf.getvalue(), detected, warped.size
