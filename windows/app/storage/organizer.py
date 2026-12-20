"""Smart folder organization and symlink/reparse-point root containment."""

from __future__ import annotations

import os
import re
import stat
from datetime import datetime
from pathlib import Path

from shared.protocol.constants import (
    SMART_FOLDER_MODES,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_PDF,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)

_SEGMENT_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._ -]+")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400

_TYPE_FOLDERS: dict[str, str] = {
    ".jpg": "Images",
    ".jpeg": "Images",
    ".png": "Images",
    ".webp": "Images",
    ".gif": "Images",
    ".bmp": "Images",
    ".heic": "Images",
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".csv": "Documents",
    ".xlsx": "Documents",
    ".pptx": "Documents",
    ".mp4": "Videos",
    ".mov": "Videos",
    ".mkv": "Videos",
    ".webm": "Videos",
    ".mp3": "Audio",
    ".wav": "Audio",
    ".m4a": "Audio",
    ".flac": "Audio",
    ".zip": "Archives",
    ".7z": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".rar": "Archives",
}


class ContainmentError(RuntimeError):
    """Raised when a target subfolder escapes the destination root or hits a reparse point."""


def sanitize_folder_segment(raw_segment: str, fallback: str = "Unknown") -> str:
    """Sanitize a single folder name segment, stripping traversal and reserved names."""
    cleaned = (raw_segment or "").replace("\x00", "").replace(":", "_").strip()
    cleaned = cleaned.replace("/", "_").replace("\\", "_")
    cleaned = _SEGMENT_UNSAFE_RE.sub("_", cleaned).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:48]


def classify_type_folder(kind: str, extension: str) -> str:
    """Map transfer kind and extension to a human-readable smart subfolder name."""
    if kind in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
        return "Text"
    if kind == TRANSFER_KIND_PDF:
        return "Documents"
    if kind == TRANSFER_KIND_IMAGE:
        return "Images"
    return _TYPE_FOLDERS.get(extension.lower(), "Files")


def is_reparse_or_symlink(path: Path) -> bool:
    """Return True if an existing path is a symlink or Windows NTFS reparse point/junction."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def compute_smart_subparts(
    mode: str,
    *,
    kind: str,
    extension: str,
    device_name: str | None,
    date_format: str = "%Y-%m-%d",
    timestamp: datetime | None = None,
) -> tuple[str, ...]:
    """Compute safe relative folder segments for the selected smart organization mode."""
    normalized_mode = mode if mode in SMART_FOLDER_MODES else "flat"
    if normalized_mode == "flat":
        return ()

    now = timestamp or datetime.now()
    try:
        date_str = sanitize_folder_segment(now.strftime(date_format), fallback=now.strftime("%Y-%m-%d"))
    except ValueError:
        date_str = now.strftime("%Y-%m-%d")

    type_seg = classify_type_folder(kind, extension)
    device_seg = sanitize_folder_segment(device_name or "Android_Device", fallback="Android_Device")

    if normalized_mode == "by_date":
        return (date_str,)
    if normalized_mode == "by_type":
        return (type_seg,)
    if normalized_mode == "by_device":
        return (device_seg,)
    if normalized_mode == "by_date_type":
        return (date_str, type_seg)
    if normalized_mode == "by_device_date":
        return (device_seg, date_str)
    return ()


def resolve_contained_target_dir(root_dir: Path, subparts: tuple[str, ...]) -> Path:
    """Create and verify that root_dir/subparts contains no symlinks or reparse-point escapes."""
    root_resolved = Path(os.path.realpath(root_dir.expanduser()))
    root_resolved.mkdir(parents=True, exist_ok=True)
    if is_reparse_or_symlink(root_dir.expanduser()):
        raise ContainmentError("Destination root must not be a symlink or reparse point.")

    current = root_resolved
    for part in subparts:
        safe_part = sanitize_folder_segment(part)
        current = current / safe_part
        if current.exists() and is_reparse_or_symlink(current):
            raise ContainmentError(f"Refusing to write into symlink/reparse folder: {safe_part}")
        current.mkdir(parents=True, exist_ok=True)
        real_current = Path(os.path.realpath(current))
        try:
            real_current.relative_to(root_resolved)
        except ValueError as exc:
            raise ContainmentError("Resolved subfolder escaped destination root.") from exc

    return current
