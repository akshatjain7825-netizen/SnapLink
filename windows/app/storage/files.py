"""Safe local image storage with sanitization, collision prevention, and atomic writes."""

from __future__ import annotations

import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9_-]+")
_RESERVED_WINDOWS_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_MIN_FREE_SPACE_MARGIN_BYTES = 1024 * 1024  # 1 MiB safety buffer


class StorageError(RuntimeError):
    """Raised when saving a received photograph fails safely."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class SavedFileInfo:
    """Metadata describing a successfully saved photograph."""

    path: Path
    filename: str
    size_bytes: int


def default_received_folder() -> Path:
    """Return the default writable folder under the current user's Pictures directory."""
    return Path.home() / "Pictures" / "SnapLink"


def sanitize_filename_stem(raw_filename: str | None, fallback: str = "photo") -> str:
    """Extract and sanitize a filename stem, preventing path traversal and reserved names."""
    if not raw_filename:
        return fallback

    cleaned = raw_filename.replace("\x00", "").strip()
    # Split on both POSIX and Windows separators regardless of platform
    leaf = re.split(r"[\\/]+", cleaned)[-1]
    # Strip Windows drive letter prefix if present without a slash (e.g. "C:photo.jpg")
    if len(leaf) >= 2 and leaf[1] == ":" and leaf[0].isalpha():
        leaf = leaf[2:]

    stem = Path(leaf).stem
    stem = _UNSAFE_CHARS_RE.sub("_", stem).strip("._-")
    if not stem:
        return fallback

    stem = stem[:48].rstrip("._-") or fallback
    if stem.lower() in _RESERVED_WINDOWS_NAMES:
        stem = f"{stem}_file"
    return stem


def generate_unique_filename(
    stem: str,
    extension: str,
    sequence: int,
    timestamp: datetime | None = None,
) -> str:
    """Generate a collision-resistant timestamped filename."""
    now = timestamp or datetime.now()
    ms = now.microsecond // 1000
    normalized_ext = extension if extension.startswith(".") else f".{extension}"
    return f"snaplink_{now:%Y%m%d_%H%M%S}_{ms:03d}_{sequence:04d}_{stem}{normalized_ext.lower()}"


class StorageService:
    """Atomically stores validated photograph bytes into a configured directory."""

    def __init__(self, destination_dir: Path | None = None) -> None:
        self._destination_dir = (destination_dir or default_received_folder()).expanduser().resolve()

    @property
    def destination_dir(self) -> Path:
        return self._destination_dir

    def set_destination_dir(self, destination_dir: Path) -> None:
        self._destination_dir = destination_dir.expanduser().resolve()

    def save_bytes_atomically(
        self,
        data: bytes,
        raw_filename: str | None,
        extension: str,
        sequence: int,
    ) -> SavedFileInfo:
        """Write original image bytes atomically without overwriting existing files."""
        try:
            self._destination_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError("storage_dir_error", f"Cannot create destination folder: {exc}") from exc

        try:
            usage = shutil.disk_usage(self._destination_dir)
        except OSError as exc:
            raise StorageError("storage_stat_error", f"Cannot inspect destination disk space: {exc}") from exc

        required_bytes = len(data) + _MIN_FREE_SPACE_MARGIN_BYTES
        if usage.free < required_bytes:
            raise StorageError(
                "insufficient_disk_space",
                f"Insufficient disk space ({usage.free} bytes free, need {required_bytes} bytes).",
            )

        stem = sanitize_filename_stem(raw_filename)
        now = datetime.now()
        target_path = self._pick_non_colliding_path(stem, extension, sequence, now)
        tmp_path = self._destination_dir / f".{target_path.name}.{uuid.uuid4().hex[:8]}.tmp"

        try:
            with open(tmp_path, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target_path)
        except PermissionError as exc:
            raise StorageError("storage_permission_denied", f"Permission denied writing image: {exc}") from exc
        except OSError as exc:
            raise StorageError("storage_write_error", f"Failed to save image to disk: {exc}") from exc
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        return SavedFileInfo(
            path=target_path,
            filename=target_path.name,
            size_bytes=len(data),
        )

    def _pick_non_colliding_path(
        self,
        stem: str,
        extension: str,
        sequence: int,
        timestamp: datetime,
    ) -> Path:
        base_name = generate_unique_filename(stem, extension, sequence, timestamp)
        candidate = self._destination_dir / base_name
        if not candidate.exists():
            return candidate

        base_stem = candidate.stem
        suffix = candidate.suffix
        for attempt in range(1, 1000):
            alt = self._destination_dir / f"{base_stem}_{attempt}{suffix}"
            if not alt.exists():
                return alt

        raise StorageError("filename_collision", "Could not allocate a unique destination filename.")
