"""Windows system clipboard image integration using Pillow and PyWin32 (CF_DIB)."""

from __future__ import annotations

import io
import threading
import time
from typing import Callable

import pywintypes
import win32clipboard
import win32con
from PIL import Image, ImageOps


class ClipboardError(RuntimeError):
    """Raised when writing an image to the Windows clipboard fails."""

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


def _write_cf_dib_win32(dib_bytes: bytes, max_attempts: int = 5, retry_delay_s: float = 0.035) -> None:
    """Write CF_DIB bytes to the interactive Windows clipboard with bounded contention retries."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        opened = False
        try:
            win32clipboard.OpenClipboard()
            opened = True
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_DIB, dib_bytes)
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
        f"Failed to write image to Windows clipboard after {max_attempts} attempts: {last_exc}",
    )


class ClipboardService:
    """Thread-safe, serialized Windows CF_DIB clipboard writer."""

    def __init__(
        self,
        writer: Callable[[bytes], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._writer = writer or _write_cf_dib_win32

    def copy_image_bytes(self, data: bytes) -> None:
        """Convert image bytes to CF_DIB and commit to the Windows clipboard under a lock."""
        try:
            dib_bytes = image_bytes_to_cf_dib(data)
        except ClipboardError:
            raise
        except Exception as exc:
            raise ClipboardError("dib_conversion_failed", f"Could not convert image for clipboard: {exc}") from exc

        with self._lock:
            self._writer(dib_bytes)
