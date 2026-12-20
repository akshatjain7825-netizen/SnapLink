"""Local-only offline OCR service using installed Tesseract or built-in Windows 11 WinRT OCR."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from shared.protocol.constants import MAX_OCR_IMAGE_DIMENSION
from windows.app.services.image_validator import ImageValidationError, validate_image_payload

ACCURACY_DISCLAIMER = (
    "Offline OCR runs locally with no cloud fallback. Accuracy may degrade on handwriting, "
    "low light, or skewed text — review and edit extracted text before saving or copying."
)

SETUP_INSTRUCTIONS = (
    "For additional OCR languages (such as Hindi) or standalone recognition, install free open-source "
    "Tesseract OCR for Windows with desired language packs (.traineddata) and restart SnapLink."
)

_TESSERACT_CANDIDATES = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)

_WINRT_LIST_SCRIPT = (
    "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null; "
    "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }"
)

_WINRT_OCR_SCRIPT = r"""
param([string]$ImgPath, [string]$LangTag)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$resolvedPath = (Resolve-Path -LiteralPath $ImgPath).Path
$fs = [System.IO.File]::OpenRead($resolvedPath)
try {
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
} finally {
    $fs.Dispose()
}

$engine = $null
if ($LangTag) {
    try {
        $langObj = [Windows.Globalization.Language]::new($LangTag)
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
    } catch {}
}
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    Write-Error "WINRT_OCR_UNAVAILABLE"
    exit 3
}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = $result.Lines | ForEach-Object { $_.Text }
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$lines -join "`n"
"""


class OcrError(RuntimeError):
    """Structured offline OCR error."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class OcrResult:
    """Offline text recognition output."""

    engine: str
    language: str
    text: str
    lines: list[str]
    char_count: int
    duration_ms: float
    accuracy_note: str


def _find_tesseract_exe() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA")
    candidates = list(_TESSERACT_CANDIDATES)
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "Tesseract-OCR" / "tesseract.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _list_tesseract_langs(exe_path: str) -> list[str]:
    try:
        proc = subprocess.run(
            [exe_path, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return []
        langs: list[str] = []
        for line in proc.stdout.splitlines():
            clean = line.strip()
            if not clean or clean.lower().startswith("list of available"):
                continue
            langs.append(clean)
        return langs
    except Exception:
        return []


def _list_winrt_ocr_langs() -> list[str]:
    if os.name != "nt":
        return []
    ps_bin = shutil.which("powershell.exe") or "powershell.exe"
    try:
        proc = subprocess.run(
            [ps_bin, "-NoProfile", "-NonInteractive", "-Command", _WINRT_LIST_SCRIPT],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def _normalize_image_for_ocr(image_bytes: bytes, *, max_upload_bytes: int) -> bytes:
    try:
        validate_image_payload(image_bytes, max_upload_bytes=max_upload_bytes)
    except ImageValidationError as exc:
        raise OcrError(exc.code, exc.message, 400) from exc

    with Image.open(io.BytesIO(image_bytes)) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        if img.width > MAX_OCR_IMAGE_DIMENSION or img.height > MAX_OCR_IMAGE_DIMENSION:
            img.thumbnail((MAX_OCR_IMAGE_DIMENSION, MAX_OCR_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
        # Upscale very small text images gently to aid offline line recognition
        if max(img.width, img.height) < 900:
            scale = min(2.0, 900.0 / max(1, max(img.width, img.height)))
            img = img.resize(
                (int(round(img.width * scale)), int(round(img.height * scale))),
                Image.Resampling.BICUBIC,
            )
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


class OfflineOcrService:
    """Bounded local OCR runner with transparent capability discovery and no cloud fallbacks."""

    def get_capabilities(self) -> dict[str, object]:
        tess_exe = _find_tesseract_exe()
        tess_langs = _list_tesseract_langs(tess_exe) if tess_exe else []
        winrt_langs = _list_winrt_ocr_langs()

        engines: list[str] = []
        if tess_exe:
            engines.append("tesseract")
        if winrt_langs:
            engines.append("windows_ocr")

        combined_langs: list[str] = []
        seen: set[str] = set()
        for lang in tess_langs + winrt_langs:
            if lang not in seen:
                seen.add(lang)
                combined_langs.append(lang)

        return {
            "available": bool(engines and combined_langs),
            "preferred_engine": engines[0] if engines else None,
            "engines": engines,
            "languages": combined_langs,
            "tesseract_installed": tess_exe is not None,
            "tesseract_languages": tess_langs,
            "windows_ocr_languages": winrt_langs,
            "setup_instructions": SETUP_INSTRUCTIONS,
            "accuracy_note": ACCURACY_DISCLAIMER,
        }

    def recognize_bytes(
        self,
        image_bytes: bytes,
        *,
        language: str = "en",
        max_upload_bytes: int = 30 * 1024 * 1024,
        timeout_seconds: float = 20.0,
    ) -> OcrResult:
        started_ns = time.perf_counter_ns()
        png_bytes = _normalize_image_for_ocr(image_bytes, max_upload_bytes=max_upload_bytes)
        caps = self.get_capabilities()
        if not caps["available"]:
            raise OcrError(
                "ocr_unavailable",
                f"No offline OCR engine is available. {SETUP_INSTRUCTIONS}",
                503,
            )

        req_lang = (language or "en").strip()
        tess_exe = _find_tesseract_exe()
        tess_langs: list[str] = caps["tesseract_languages"]  # type: ignore[assignment]
        winrt_langs: list[str] = caps["windows_ocr_languages"]  # type: ignore[assignment]

        # Match requested language cleanly across Tesseract ISO-639-2 or Windows BCP-47 tags
        resolved_tess = self._match_tesseract_lang(req_lang, tess_langs)
        resolved_winrt = self._match_winrt_lang(req_lang, winrt_langs)

        if tess_exe and resolved_tess:
            text = self._run_tesseract(tess_exe, png_bytes, resolved_tess, timeout_seconds)
            engine_used = "tesseract"
            lang_used = resolved_tess
        elif resolved_winrt:
            text = self._run_winrt_ocr(png_bytes, resolved_winrt, timeout_seconds)
            engine_used = "windows_ocr"
            lang_used = resolved_winrt
        else:
            avail_str = ", ".join(caps["languages"]) or "none"  # type: ignore[arg-type]
            raise OcrError(
                "language_unavailable",
                f"Offline OCR language '{req_lang}' is not installed (installed: {avail_str}). {SETUP_INSTRUCTIONS}",
                422,
            )

        lines = [ln for ln in text.splitlines() if ln.strip()]
        elapsed_ms = (time.perf_counter_ns() - started_ns) / 1_000_000.0
        return OcrResult(
            engine=engine_used,
            language=lang_used,
            text=text.strip(),
            lines=lines,
            char_count=len(text.strip()),
            duration_ms=round(elapsed_ms, 2),
            accuracy_note=ACCURACY_DISCLAIMER,
        )

    @staticmethod
    def _match_tesseract_lang(req: str, installed: list[str]) -> str | None:
        if not installed:
            return None
        low = req.lower()
        if low in {"en", "en-us", "en-gb", "eng"} and "eng" in installed:
            return "eng"
        if low in {"hi", "hin", "hi-in"} and "hin" in installed:
            return "hin"
        for lang in installed:
            if lang.lower() == low:
                return lang
        return None

    @staticmethod
    def _match_winrt_lang(req: str, installed: list[str]) -> str | None:
        if not installed:
            return None
        low = req.lower()
        if low in {"eng", "en"}:
            for candidate in ("en-US", "en-GB"):
                if candidate in installed:
                    return candidate
            for lang in installed:
                if lang.lower().startswith("en"):
                    return lang
        if low == "hin":
            for lang in installed:
                if lang.lower().startswith("hi"):
                    return lang
        for lang in installed:
            if lang.lower() == low or lang.lower().startswith(low + "-"):
                return lang
        return None

    @staticmethod
    def _run_tesseract(exe: str, png_bytes: bytes, lang: str, timeout_seconds: float) -> str:
        with tempfile.TemporaryDirectory(prefix="snaplink_ocr_") as tmp_dir:
            img_path = Path(tmp_dir) / "input.png"
            img_path.write_bytes(png_bytes)
            try:
                proc = subprocess.run(
                    [exe, str(img_path), "stdout", "-l", lang],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise OcrError("ocr_timeout", "Offline OCR timed out.", 504) from exc
            if proc.returncode != 0:
                raise OcrError("ocr_failed", f"Tesseract OCR exited with code {proc.returncode}.", 500)
            return proc.stdout

    @staticmethod
    def _run_winrt_ocr(png_bytes: bytes, lang_tag: str, timeout_seconds: float) -> str:
        ps_bin = shutil.which("powershell.exe") or "powershell.exe"
        with tempfile.TemporaryDirectory(prefix="snaplink_wocr_") as tmp_dir:
            img_path = Path(tmp_dir) / "input.png"
            script_path = Path(tmp_dir) / "ocr.ps1"
            img_path.write_bytes(png_bytes)
            script_path.write_text(_WINRT_OCR_SCRIPT, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [
                        ps_bin,
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(script_path),
                        "-ImgPath",
                        str(img_path),
                        "-LangTag",
                        lang_tag,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise OcrError("ocr_timeout", "Windows offline OCR timed out.", 504) from exc
            if proc.returncode != 0:
                raise OcrError("ocr_failed", f"Windows OCR failed (exit {proc.returncode}).", 500)
            return proc.stdout
