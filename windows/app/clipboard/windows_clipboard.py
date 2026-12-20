"""Windows system clipboard integration for images (CF_DIB), Unicode text, and file drops."""

from __future__ import annotations

import hashlib
import io
import struct
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

import pywintypes
import win32clipboard
import win32con
from PIL import Image, ImageOps


class ClipboardError(RuntimeError):
    """Raised when writing data to the Windows clipboard fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def image_bytes_to_cf_dib(data: bytes) -> bytes:
    """Decode image bytes, normalize EXIF orientation, and convert to Windows CF_DIB bytes."""
    with Image.open(io.BytesIO(data)) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[3])
            rgb = background
        elif img.mode != "RGB":
            rgb = img.convert("RGB")
        else:
            rgb = img

        bmp_buffer = io.BytesIO()
        rgb.save(bmp_buffer, format="BMP")
        bmp_bytes = bmp_buffer.getvalue()

    if len(bmp_bytes) <= 14:
        raise ClipboardError("dib_encode_error", "Generated BMP buffer is unexpectedly small.")
    # CF_DIB is a standard BMP stream without the 14-byte BITMAPFILEHEADER.
    return bmp_bytes[14:]


def build_cf_hdrop_payload(paths: Sequence[Path]) -> bytes:
    """Build a Windows DROPFILES (CF_HDROP) byte buffer for existing local file paths."""
    resolved_strings = [str(Path(p).resolve()) for p in paths]
    if not resolved_strings:
        raise ClipboardError("empty_file_drop", "At least one file path is required for CF_HDROP.")
    # DROPFILES struct: pFiles=20, pt=(0,0), fNC=0, fWide=1 (UTF-16LE)
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    joined = ("\x00".join(resolved_strings) + "\x00\x00").encode("utf-16-le")
    return header + joined


def _write_win32_clipboard(
    clipboard_format: int,
    payload: bytes | str,
    max_attempts: int = 5,
    retry_delay_s: float = 0.035,
) -> None:
    """Write typed data to the interactive Windows clipboard with bounded contention retries."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        opened = False
        try:
            win32clipboard.OpenClipboard()
            opened = True
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(clipboard_format, payload)
            return
        except pywintypes.error as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                time.sleep(retry_delay_s * (attempt + 1))
        finally:
            if opened:
                try:
                    win32clipboard.CloseClipboard()
                except pywintypes.error:
                    pass

    raise ClipboardError(
        "clipboard_busy_or_unavailable",
        f"Failed to write to Windows clipboard after {max_attempts} attempts: {last_exc}",
    )


def _write_cf_dib_win32(dib_bytes: bytes) -> None:
    _write_win32_clipboard(win32con.CF_DIB, dib_bytes)


class ClipboardService:
    """Thread-safe, serialized Windows clipboard writer for images, Unicode text, and file drops."""

    def __init__(
        self,
        writer: Callable[[bytes], None] | None = None,
        typed_writer: Callable[[int, bytes | str], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._writer = writer or _write_cf_dib_win32
        self._typed_writer = typed_writer
        self._last_written_sha256: str | None = None
        self._last_written_at: float = 0.0

    def mark_local_write(self, content_sha256: str) -> None:
        """Record a content SHA-256 written by SnapLink for echo/loop suppression."""
        with self._lock:
            self._last_written_sha256 = content_sha256
            self._last_written_at = time.monotonic()

    def is_recent_local_write(self, content_sha256: str, window_seconds: float = 4.0) -> bool:
        """Return True if content_sha256 matches a recent local write by SnapLink."""
        with self._lock:
            if self._last_written_sha256 != content_sha256:
                return False
            return (time.monotonic() - self._last_written_at) <= window_seconds

    def copy_image_bytes(self, data: bytes) -> None:
        """Convert image bytes to CF_DIB and commit to the Windows clipboard under a lock."""
        try:
            dib_bytes = image_bytes_to_cf_dib(data)
        except ClipboardError:
            raise
        except Exception as exc:
            raise ClipboardError("dib_conversion_failed", f"Could not convert image for clipboard: {exc}") from exc

        dib_sha = hashlib.sha256(dib_bytes).hexdigest()
        with self._lock:
            self._writer(dib_bytes)
            self._last_written_sha256 = dib_sha
            self._last_written_at = time.monotonic()

    def copy_unicode_text(self, text: str) -> None:
        """Copy UTF-8/Unicode plain text to the Windows clipboard (CF_UNICODETEXT)."""
        if not text:
            raise ClipboardError("empty_text", "Cannot copy empty text to clipboard.")
        text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self._lock:
            if self._typed_writer is not None:
                self._typed_writer(win32con.CF_UNICODETEXT, text)
            else:
                _write_win32_clipboard(win32con.CF_UNICODETEXT, text)
            self._last_written_sha256 = text_sha
            self._last_written_at = time.monotonic()

    def copy_file_drop(self, paths: Sequence[Path]) -> None:
        """Copy file references to the Windows clipboard using CF_HDROP."""
        existing = [Path(p) for p in paths if Path(p).exists()]
        if not existing:
            raise ClipboardError("missing_file_for_drop", "File is no longer available on disk.")
        payload = build_cf_hdrop_payload(existing)
        drop_sha = hashlib.sha256(payload).hexdigest()
        with self._lock:
            if self._typed_writer is not None:
                self._typed_writer(win32con.CF_HDROP, payload)
            else:
                _write_win32_clipboard(win32con.CF_HDROP, payload)
            self._last_written_sha256 = drop_sha
            self._last_written_at = time.monotonic()
