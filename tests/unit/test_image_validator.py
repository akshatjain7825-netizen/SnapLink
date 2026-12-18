"""Unit tests for image validation, metadata checks, and decompression-bomb limits."""

import hashlib
import io

import pytest
from PIL import Image

from windows.app.services.image_validator import ImageValidationError, validate_image_payload


def _make_image_bytes(fmt: str = "JPEG", size: tuple[int, int] = (64, 48), color: tuple[int, int, int] = (12, 140, 220)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("fmt", "expected_ext", "expected_mime"),
    [
        ("JPEG", ".jpg", "image/jpeg"),
        ("PNG", ".png", "image/png"),
        ("WEBP", ".webp", "image/webp"),
    ],
)
def test_validate_image_payload_accepts_supported_formats(
    fmt: str,
    expected_ext: str,
    expected_mime: str,
) -> None:
    raw = _make_image_bytes(fmt=fmt)
    digest = hashlib.sha256(raw).hexdigest()
    result = validate_image_payload(
        raw,
        declared_size=len(raw),
        declared_sha256=digest,
        declared_mime_type=expected_mime,
    )
    assert result.raw_bytes == raw
    assert result.extension == expected_ext
    assert result.mime_type == expected_mime
    assert (result.width, result.height) == (64, 48)
    assert result.sha256 == digest


def test_validate_image_payload_rejects_bad_inputs() -> None:
    raw_jpg = _make_image_bytes("JPEG")

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(b"")
    assert exc.value.code == "empty_payload"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(raw_jpg, max_upload_bytes=10)
    assert exc.value.code == "payload_too_large"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(raw_jpg, declared_size=len(raw_jpg) + 5)
    assert exc.value.code == "size_mismatch"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(raw_jpg, declared_sha256="0" * 64)
    assert exc.value.code == "checksum_mismatch"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(raw_jpg, declared_mime_type="text/html")
    assert exc.value.code == "invalid_mime_type"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    assert exc.value.code == "corrupt_image"

    # Truncated JPEG fails pixel decode
    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(raw_jpg[: len(raw_jpg) // 2])
    assert exc.value.code == "corrupt_image"


def test_validate_image_payload_enforces_dimension_and_pixel_limits() -> None:
    large_png = _make_image_bytes("PNG", size=(200, 200))

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(large_png, max_dimension=150)
    assert exc.value.code == "dimensions_too_large"

    with pytest.raises(ImageValidationError) as exc:
        validate_image_payload(large_png, max_pixels=1000)
    assert exc.value.code in {"decompression_bomb", "pixel_limit_exceeded"}
