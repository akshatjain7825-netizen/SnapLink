"""Protocol constants shared between Windows receiver and clients."""

APP_NAME = "SnapLink"

# v1.0 protocol constants (preserved for full v1 compatibility)
PROTOCOL_VERSION = "1.0"
DEFAULT_PORT = 5050
MAX_TEST_MESSAGE_LENGTH = 4096

# v2.0 protocol extensions
PROTOCOL_V2_VERSION = "2.0"
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION, PROTOCOL_V2_VERSION)

TRANSFER_KIND_IMAGE = "image"
TRANSFER_KIND_FILE = "file"
TRANSFER_KIND_TEXT = "text"
TRANSFER_KIND_URL = "url"
TRANSFER_KIND_PDF = "pdf"
TRANSFER_KIND_OCR = "ocr"
TRANSFER_KIND_BARCODE = "barcode"
SUPPORTED_TRANSFER_KINDS_V2 = (
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
    TRANSFER_KIND_PDF,
    TRANSFER_KIND_OCR,
    TRANSFER_KIND_BARCODE,
)
SUPPORTED_TRANSFER_KINDS_V2_M1 = SUPPORTED_TRANSFER_KINDS_V2

MAX_PDF_PAGES = 50
MAX_OCR_IMAGE_DIMENSION = 4096

DIRECTION_INBOUND = "inbound"
DIRECTION_OUTBOUND = "outbound"

# Smart folder organization modes
SMART_FOLDER_MODES = (
    "flat",
    "by_date",
    "by_type",
    "by_device",
    "by_date_type",
    "by_device_date",
)

SUSPICIOUS_FILE_POLICIES = ("warn", "deny")

SUSPICIOUS_EXTENSIONS = frozenset(
    {
        ".exe",
        ".msi",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".scr",
        ".pif",
        ".com",
        ".cpl",
        ".hta",
        ".lnk",
        ".reg",
        ".dll",
        ".sys",
    }
)

# Image, file, text, and batch limits
DEFAULT_MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MiB (images)
DEFAULT_MAX_FILE_BYTES = 512 * 1024 * 1024  # 512 MiB (general files)
DEFAULT_MAX_TEXT_BYTES = 256 * 1024  # 256 KiB (UTF-8 text/links)
DEFAULT_MAX_BATCH_ITEMS = 25
DEFAULT_MAX_BATCH_BYTES = 1024 * 1024 * 1024  # 1 GiB
DEFAULT_MAX_IMAGE_PIXELS = 100_000_000  # 100 megapixels
DEFAULT_MAX_IMAGE_DIMENSION = 16384  # Max width or height in pixels
DEFAULT_MAX_CONCURRENT_UPLOADS = 4

# Resumable upload limits
DEFAULT_RESUMABLE_CHUNK_BYTES = 1024 * 1024  # 1 MiB default chunk size
MAX_RESUMABLE_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB max per chunk request
DEFAULT_RESUMABLE_THRESHOLD_BYTES = 4 * 1024 * 1024  # 4 MiB UI threshold
DEFAULT_MAX_STAGING_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB total staging cap
DEFAULT_SESSION_TTL_SECONDS = 24 * 3600  # 24 hours
MAX_ACTIVE_SESSIONS_PER_DEVICE = 8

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
