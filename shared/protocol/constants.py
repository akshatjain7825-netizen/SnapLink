"""Protocol constants shared between Windows receiver and clients."""

APP_NAME = "SnapLink"
PROTOCOL_VERSION = "1.0"
DEFAULT_PORT = 5050
MAX_TEST_MESSAGE_LENGTH = 4096

# Image validation and transfer limits
DEFAULT_MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MiB
DEFAULT_MAX_IMAGE_PIXELS = 100_000_000  # 100 megapixels
DEFAULT_MAX_IMAGE_DIMENSION = 16384  # Max width or height in pixels
DEFAULT_MAX_CONCURRENT_UPLOADS = 4

ALLOWED_IMAGE_FORMATS = frozenset({"JPEG", "MPO", "PNG", "WEBP"})

FORMAT_TO_EXTENSION: dict[str, str] = {
    "JPEG": ".jpg",
    "MPO": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
}

FORMAT_TO_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}
