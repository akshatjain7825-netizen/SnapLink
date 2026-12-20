"""Safe local storage with sanitization, ADS/reparse-point defense, collision prevention, and atomic writes."""

from __future__ import annotations

import os
import re
import shutil
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from shared.protocol.constants import SUSPICIOUS_EXTENSIONS
from windows.app.storage.organizer import ContainmentError, resolve_contained_target_dir

_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9_-]+")
_GENERAL_STEM_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SAFE_EXT_RE = re.compile(r"^\.[A-Za-z0-9]{1,12}$")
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
    """Raised when saving a received file or photograph fails safely."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class SavedFileInfo:
    """Metadata describing a successfully saved file."""

    path: Path
    filename: str
    size_bytes: int
    relative_path: str = ""

    def __post_init__(self) -> None:
        if not self.relative_path:
            object.__setattr__(self, "relative_path", self.filename)


def default_received_folder() -> Path:
    """Return the default writable folder under the current user's Pictures directory."""
    return Path.home() / "Pictures" / "SnapLink"


def _extract_leaf_without_ads(raw_filename: str | None) -> str:
    if not raw_filename:
        return ""
    cleaned = raw_filename.replace("\x00", "").strip()
    leaf = re.split(r"[\\/]+", cleaned)[-1]
    # Strip Windows drive prefix (e.g., "C:photo.jpg")
    if len(leaf) >= 2 and leaf[1] == ":" and leaf[0].isalpha():
        leaf = leaf[2:]
    # Strip NTFS Alternate Data Stream suffix (e.g., "doc.txt:Zone.Identifier")
    if ":" in leaf:
        leaf = leaf.split(":", 1)[0]
    # Strip trailing dots and spaces (Windows silently trims them on NTFS)
    return leaf.rstrip(" .")


def sanitize_filename_stem(raw_filename: str | None, fallback: str = "photo") -> str:
    """Extract and sanitize a filename stem, preventing path traversal and reserved names."""
    leaf = _extract_leaf_without_ads(raw_filename)
    if not leaf:
        return fallback

    stem = Path(leaf).stem
    stem = _UNSAFE_CHARS_RE.sub("_", stem).strip("._-")
    if not stem:
        return fallback

    stem = stem[:48].rstrip("._-") or fallback
    if stem.lower() in _RESERVED_WINDOWS_NAMES:
        stem = f"{stem}_file"
    return stem


def sanitize_general_filename(
    raw_filename: str | None,
    fallback_stem: str = "file",
) -> tuple[str, str, bool]:
    """Sanitize an arbitrary filename into (safe_stem, safe_ext, is_suspicious_ext)."""
    leaf = _extract_leaf_without_ads(raw_filename)
    if not leaf:
        return fallback_stem, ".bin", False

    path_obj = Path(leaf)
    raw_ext = path_obj.suffix.lower().rstrip(" .")
    raw_stem = path_obj.stem if raw_ext else leaf

    safe_stem = _GENERAL_STEM_UNSAFE_RE.sub("_", raw_stem).strip("._-")
    if not safe_stem:
        safe_stem = fallback_stem
    safe_stem = safe_stem[:64].rstrip("._-") or fallback_stem
    if safe_stem.lower() in _RESERVED_WINDOWS_NAMES:
        safe_stem = f"{safe_stem}_file"

    safe_ext = raw_ext if _SAFE_EXT_RE.match(raw_ext) else ""
    is_suspicious = safe_ext in SUSPICIOUS_EXTENSIONS
    return safe_stem, safe_ext, is_suspicious


def generate_unique_filename(
    stem: str,
    extension: str,
    sequence: int,
    timestamp: datetime | None = None,
) -> str:
    """Generate a collision-resistant timestamped filename for photos."""
    now = timestamp or datetime.now()
    ms = now.microsecond // 1000
    normalized_ext = (
        extension if (not extension or extension.startswith(".")) else f".{extension}"
    )
    return f"snaplink_{now:%Y%m%d_%H%M%S}_{ms:03d}_{sequence:04d}_{stem}{normalized_ext.lower()}"


class StorageService:
    """Atomically stores validated bytes and streams into a contained destination directory."""

    def __init__(self, destination_dir: Path | None = None) -> None:
        self._destination_dir = (destination_dir or default_received_folder()).expanduser().resolve()
        self._reserve_lock = threading.Lock()

    @property
    def destination_dir(self) -> Path:
        return self._destination_dir

    def set_destination_dir(self, destination_dir: Path) -> None:
        self._destination_dir = destination_dir.expanduser().resolve()

    def resolve_target_dir(self, subparts: tuple[str, ...] = ()) -> Path:
        try:
            return resolve_contained_target_dir(self._destination_dir, subparts)
        except ContainmentError as exc:
            raise StorageError("storage_containment_error", str(exc)) from exc
        except OSError as exc:
            raise StorageError("storage_dir_error", f"Cannot create destination folder: {exc}") from exc

    def check_free_space(self, target_dir: Path, required_payload_bytes: int) -> None:
        try:
            usage = shutil.disk_usage(target_dir)
        except OSError as exc:
            raise StorageError("storage_stat_error", f"Cannot inspect destination disk space: {exc}") from exc

        required_bytes = required_payload_bytes + _MIN_FREE_SPACE_MARGIN_BYTES
        if usage.free < required_bytes:
            raise StorageError(
                "insufficient_disk_space",
                f"Insufficient disk space ({usage.free} bytes free, need {required_bytes} bytes).",
            )

    def save_bytes_atomically(
        self,
        data: bytes,
        raw_filename: str | None,
        extension: str,
        sequence: int,
        *,
        subparts: tuple[str, ...] = (),
        preserve_original_name: bool = False,
    ) -> SavedFileInfo:
        """Write bytes atomically without overwriting existing files."""
        target_dir = self.resolve_target_dir(subparts)
        self.check_free_space(target_dir, len(data))

        if preserve_original_name:
            stem, safe_ext, _ = sanitize_general_filename(raw_filename)
            ext = extension if extension else safe_ext
        else:
            stem = sanitize_filename_stem(raw_filename)
            ext = extension

        now = datetime.now()
        target_path = self._reserve_non_colliding_path(
            target_dir,
            stem,
            ext,
            sequence,
            now,
            preserve_original_name=preserve_original_name,
        )
        tmp_path = target_dir / f".{target_path.name}.{uuid.uuid4().hex[:8]}.tmp"

        try:
            with open(tmp_path, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target_path)
        except PermissionError as exc:
            self._unlink_quietly(target_path)
            raise StorageError("storage_permission_denied", f"Permission denied writing file: {exc}") from exc
        except OSError as exc:
            self._unlink_quietly(target_path)
            raise StorageError("storage_write_error", f"Failed to save file to disk: {exc}") from exc
        finally:
            self._unlink_quietly(tmp_path)

        relpath = target_path.relative_to(Path(os.path.realpath(self._destination_dir))).as_posix()
        return SavedFileInfo(
            path=target_path,
            filename=target_path.name,
            size_bytes=len(data),
            relative_path=relpath,
        )

    def create_temp_stage_file(self, subparts: tuple[str, ...] = ()) -> tuple[Path, Path]:
        """Allocate a staging temp file inside the contained target directory."""
        target_dir = self.resolve_target_dir(subparts)
        tmp_path = target_dir / f".snaplink_stage_{uuid.uuid4().hex}.tmp"
        return target_dir, tmp_path

    def commit_staged_file(
        self,
        *,
        tmp_path: Path,
        target_dir: Path,
        raw_filename: str | None,
        extension: str,
        size_bytes: int,
        sequence: int,
        preserve_original_name: bool = True,
    ) -> SavedFileInfo:
        """Atomically rename a verified staged temp file into a collision-free target name."""
        if preserve_original_name:
            stem, safe_ext, _ = sanitize_general_filename(raw_filename)
            ext = extension if extension else safe_ext
        else:
            stem = sanitize_filename_stem(raw_filename)
            ext = extension

        target_path = self._reserve_non_colliding_path(
            target_dir,
            stem,
            ext,
            sequence,
            datetime.now(),
            preserve_original_name=preserve_original_name,
        )
        try:
            os.replace(tmp_path, target_path)
        except PermissionError as exc:
            self._unlink_quietly(target_path)
            raise StorageError("storage_permission_denied", f"Permission denied committing file: {exc}") from exc
        except OSError as exc:
            self._unlink_quietly(target_path)
            raise StorageError("storage_write_error", f"Failed to commit file to disk: {exc}") from exc

        relpath = target_path.relative_to(Path(os.path.realpath(self._destination_dir))).as_posix()
        return SavedFileInfo(
            path=target_path,
            filename=target_path.name,
            size_bytes=size_bytes,
            relative_path=relpath,
        )

    def _reserve_non_colliding_path(
        self,
        target_dir: Path,
        stem: str,
        extension: str,
        sequence: int,
        timestamp: datetime,
        *,
        preserve_original_name: bool,
    ) -> Path:
        norm_ext = extension if (not extension or extension.startswith(".")) else f".{extension}"
        norm_ext = norm_ext.lower()

        if preserve_original_name:
            candidates = [f"{stem}{norm_ext}"] + [f"{stem}_{i}{norm_ext}" for i in range(1, 1000)]
        else:
            base_name = generate_unique_filename(stem, norm_ext, sequence, timestamp)
            base_stem = Path(base_name).stem
            candidates = [base_name] + [f"{base_stem}_{i}{norm_ext}" for i in range(1, 1000)]

        with self._reserve_lock:
            for name in candidates:
                candidate = target_dir / name
                try:
                    # Exclusive file creation prevents race overwrites across concurrent threads
                    fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
                    os.close(fd)
                    return candidate
                except FileExistsError:
                    continue
                except OSError as exc:
                    raise StorageError("storage_write_error", f"Cannot allocate destination filename: {exc}") from exc

        raise StorageError("filename_collision", "Could not allocate a unique destination filename.")

    @staticmethod
    def _unlink_quietly(path: Path) -> None:
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
