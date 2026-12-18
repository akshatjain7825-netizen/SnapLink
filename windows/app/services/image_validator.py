"""Image validation, decompression-bomb protection, and metadata verification."""

from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from shared.protocol.constants import (
    ALLOWED_IMAGE_FORMATS,
    DEFAULT_MAX_IMAGE_DIMENSION,
    DEFAULT_MAX_IMAGE_PIXELS,
    DEFAULT_MAX_UPLOAD_BYTES,
    FORMAT_TO_EXTENSION,
    FORMAT_TO_MIME,
)


class ImageValidationError(ValueError):
    """Raised when an uploaded payload fails size, format, dimension, or integrity checks."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ValidatedImage:
    """Verified image metadata and exact original bytes."""

    raw_bytes: bytes
    image_format: str
    extension: str
    mime_type: str
    width: int
    height: int
    sha256: str


def validate_image_payload(
    data: bytes,
    *,
    declared_size: int | None = None,
    declared_sha256: str | None = None,
    declared_mime_type: str | None = None,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
) -> ValidatedImage:
    """Validate uploaded bytes as a safe, supported raster image without modifying the bytes."""
    if not data:
        raise ImageValidationError("empty_payload", "Uploaded image payload is empty.")

    actual_size = len(data)
    if actual_size > max_upload_bytes:
        raise ImageValidationError(
            "payload_too_large",
            f"Image exceeds maximum allowed size of {max_upload_bytes} bytes.",
        )

    if declared_size is not None and declared_size != actual_size:
        raise ImageValidationError(
            "size_mismatch",
            f"Declared file_size ({declared_size}) does not match received bytes ({actual_size}).",
        )

    if declared_mime_type is not None:
        normalized_mime = declared_mime_type.split(";")[0].strip().lower()
        if normalized_mime and not normalized_mime.startswith("image/"):
            raise ImageValidationError(
                "invalid_mime_type",
                f"Rejected non-image MIME type declaration: {normalized_mime}",
            )

    actual_sha256 = hashlib.sha256(data).hexdigest()
    if declared_sha256 is not None:
        normalized_sha = declared_sha256.strip().lower()
        if normalized_sha and normalized_sha != actual_sha256:
            raise ImageValidationError(
                "checksum_mismatch",
                "Uploaded payload SHA-256 checksum does not match declared sha256.",
            )

    previous_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            # First pass: verify structural integrity
            with Image.open(io.BytesIO(data)) as probe_img:
                img_format = (probe_img.format or "").upper()
                if img_format not in ALLOWED_IMAGE_FORMATS:
                    raise ImageValidationError(
                        "unsupported_format",
                        f"Unsupported image format '{img_format or 'unknown'}'. "
                        "Allowed formats: JPEG, PNG, WEBP.",
                    )
                probe_img.verify()

            # Second pass: check dimensions and fully decode pixels to catch truncated streams
            with Image.open(io.BytesIO(data)) as decoded_img:
                width, height = decoded_img.size
                if width <= 0 or height <= 0:
                    raise ImageValidationError("invalid_dimensions", "Image has non-positive dimensions.")
                if width > max_dimension or height > max_dimension:
                    raise ImageValidationError(
                        "dimensions_too_large",
                        f"Image dimensions {width}x{height} exceed {max_dimension}px limit.",
                    )
                if width * height > max_pixels:
                    raise ImageValidationError(
                        "pixel_limit_exceeded",
                        f"Image pixel count ({width * height}) exceeds {max_pixels} limit.",
                    )
                decoded_img.load()
    except ImageValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageValidationError("decompression_bomb", f"Image rejected by pixel safety limit: {exc}") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ImageValidationError("corrupt_image", f"Invalid or corrupted image data: {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_max_pixels

    return ValidatedImage(
        raw_bytes=data,
        image_format=img_format,
        extension=FORMAT_TO_EXTENSION[img_format],
        mime_type=FORMAT_TO_MIME[img_format],
        width=width,
        height=height,
        sha256=actual_sha256,
    )
