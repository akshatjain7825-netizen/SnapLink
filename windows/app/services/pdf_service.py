"""Multi-page PDF creator service saving ordered document pages atomically."""

from __future__ import annotations

import hashlib
import io
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageOps

from shared.protocol.constants import (
    DIRECTION_INBOUND,
    MAX_PDF_PAGES,
    PROTOCOL_V2_VERSION,
    TRANSFER_KIND_PDF,
)
from windows.app.clipboard.windows_clipboard import ClipboardError
from windows.app.services.image_validator import ImageValidationError, validate_image_payload
from windows.app.services.transfer_coordinator import (
    TransferCoordinator,
    TransferResult,
    TransferTimingMs,
)
from windows.app.storage.files import StorageError, sanitize_general_filename
from windows.app.storage.organizer import compute_smart_subparts
from windows.app.storage.transfer_registry import PersistedTransferRecord

PAGE_SIZES_150_DPI: dict[str, tuple[int, int]] = {
    "a4": (1240, 1754),
    "letter": (1275, 1650),
}


class PdfServiceError(RuntimeError):
    """Structured error raised by PdfCreatorService."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PdfPageInput:
    raw_bytes: bytes
    rotation_deg: int = 0


def _fit_onto_page(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Center an RGB image cleanly onto a white 150-DPI page box preserving aspect ratio."""
    margin = 40
    avail_w = max(64, target_w - margin * 2)
    avail_h = max(64, target_h - margin * 2)
    copy = img.copy()
    copy.thumbnail((avail_w, avail_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
    ox = (target_w - copy.width) // 2
    oy = (target_h - copy.height) // 2
    canvas.paste(copy, (ox, oy))
    return canvas


class PdfCreatorService:
    """Creates ordered, EXIF-normalized multi-page PDF documents without overwriting existing files."""

    def __init__(self, coordinator: TransferCoordinator) -> None:
        self.coordinator = coordinator

    def create_and_save_pdf(
        self,
        *,
        pages: Sequence[PdfPageInput],
        transfer_id: str,
        filename: str | None,
        page_size: str = "fit",
        copy_file_ref: bool = False,
        device_id: str,
        device_name: str | None,
    ) -> TransferResult:
        total_start_ns = time.perf_counter_ns()
        cleaned_id = transfer_id.strip()
        if not cleaned_id or len(cleaned_id) > 128:
            raise PdfServiceError("invalid_transfer_id", "transfer_id must be 1..128 characters.", 400)

        if not pages:
            raise PdfServiceError("empty_pdf_pages", "At least one page is required.", 400)
        if len(pages) > MAX_PDF_PAGES:
            raise PdfServiceError("too_many_pages", f"Maximum {MAX_PDF_PAGES} pages per PDF.", 400)
        if page_size not in {"fit", "a4", "letter"}:
            raise PdfServiceError("invalid_page_size", "page_size must be fit, a4, or letter.", 400)

        total_input_bytes = sum(len(p.raw_bytes) for p in pages)
        if total_input_bytes > self.coordinator.max_batch_bytes:
            raise PdfServiceError(
                "payload_too_large",
                f"Combined pages ({total_input_bytes} B) exceed limit.",
                413,
            )

        digest = hashlib.sha256()
        for p in pages:
            digest.update(len(p.raw_bytes).to_bytes(8, "big"))
            digest.update(p.raw_bytes)
            digest.update(int(p.rotation_deg).to_bytes(2, "big", signed=True))
        request_sha = digest.hexdigest()

        # Persistent device-scoped idempotency
        registry = self.coordinator.transfer_registry
        if registry is not None:
            existing = registry.get_transfer(device_id, cleaned_id, DIRECTION_INBOUND)
            if existing is not None and existing.status == "success":
                saved_ok = bool(existing.saved_path and Path(existing.saved_path).is_file())
                if saved_ok:
                    clip_status = existing.clipboard_status or "skipped"
                    clip_ms = 0.0
                    if copy_file_ref and clip_status == "failed" and existing.saved_path:
                        try:
                            self.coordinator.clipboard_service.copy_file_drop([Path(existing.saved_path)])
                            clip_status = "ok"
                        except ClipboardError:
                            pass
                    return TransferResult(
                        transfer_id=cleaned_id,
                        protocol_version=PROTOCOL_V2_VERSION,
                        status="success",
                        image_validation_status="ok",
                        file_save_status="ok",
                        clipboard_status=clip_status,
                        deduplicated=True,
                        saved_filename=existing.saved_filename,
                        saved_path=existing.saved_path,
                        file_size=existing.file_size,
                        mime_type="application/pdf",
                        image_width=None,
                        image_height=None,
                        sha256=existing.sha256,
                        error_code=None,
                        error_message=None,
                        server_timing_ms=TransferTimingMs(0.0, 0.0, clip_ms, 0.0),
                        kind=TRANSFER_KIND_PDF,
                        direction=DIRECTION_INBOUND,
                        device_id=device_id,
                        storage_relpath=existing.storage_relpath,
                        original_filename=existing.original_filename,
                    )

        val_start_ns = time.perf_counter_ns()
        rendered_pages: list[Image.Image] = []
        try:
            for idx, page in enumerate(pages):
                try:
                    validate_image_payload(
                        page.raw_bytes,
                        max_upload_bytes=self.coordinator.max_upload_bytes,
                        max_pixels=self.coordinator.max_pixels,
                        max_dimension=self.coordinator.max_dimension,
                    )
                except ImageValidationError as exc:
                    raise PdfServiceError(exc.code, f"Page {idx + 1}: {exc.message}", 400) from exc

                with Image.open(io.BytesIO(page.raw_bytes)) as raw:
                    rgb = ImageOps.exif_transpose(raw).convert("RGB")
                rot = (((int(page.rotation_deg) % 360) + 360) % 360)
                if rot == 90:
                    rgb = rgb.transpose(Image.Transpose.ROTATE_270)
                elif rot == 180:
                    rgb = rgb.transpose(Image.Transpose.ROTATE_180)
                elif rot == 270:
                    rgb = rgb.transpose(Image.Transpose.ROTATE_90)

                if page_size in PAGE_SIZES_150_DPI:
                    tw, th = PAGE_SIZES_150_DPI[page_size]
                    rgb = _fit_onto_page(rgb, tw, th)

                rendered_pages.append(rgb)

            val_ms = (time.perf_counter_ns() - val_start_ns) / 1_000_000.0
            save_start_ns = time.perf_counter_ns()

            safe_stem, _ext, _ = sanitize_general_filename(filename or "SnapLink_Scan.pdf", fallback_stem="SnapLink_Scan")
            subparts = compute_smart_subparts(
                mode=self.coordinator.smart_folder_mode,
                kind=TRANSFER_KIND_PDF,
                extension=".pdf",
                device_name=device_name,
                date_format=self.coordinator.smart_folder_date_format,
            )

            seq = self.coordinator._next_sequence()
            target_dir, stage_path = self.coordinator.storage_service.create_temp_stage_file(
                subparts=subparts,
            )
            try:
                self.coordinator.storage_service.check_free_space(target_dir, total_input_bytes)
                rendered_pages[0].save(
                    stage_path,
                    format="PDF",
                    save_all=True,
                    append_images=rendered_pages[1:],
                    resolution=150.0,
                    title=safe_stem,
                )
                pdf_bytes = stage_path.read_bytes()
                pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
                pdf_size = len(pdf_bytes)
                saved = self.coordinator.storage_service.commit_staged_file(
                    tmp_path=stage_path,
                    target_dir=target_dir,
                    raw_filename=f"{safe_stem}.pdf",
                    extension=".pdf",
                    size_bytes=pdf_size,
                    sequence=seq,
                    preserve_original_name=True,
                )
            except StorageError as exc:
                raise PdfServiceError(exc.code, exc.message, 507 if exc.code == "insufficient_disk_space" else 500) from exc
            finally:
                if stage_path.exists():
                    try:
                        stage_path.unlink()
                    except OSError:
                        pass
        finally:
            for im in rendered_pages:
                try:
                    im.close()
                except Exception:
                    pass

        save_ms = (time.perf_counter_ns() - save_start_ns) / 1_000_000.0
        clip_start_ns = time.perf_counter_ns()
        clip_status = "skipped"
        if copy_file_ref:
            try:
                self.coordinator.clipboard_service.copy_file_drop([saved.path])
                clip_status = "ok"
            except ClipboardError:
                clip_status = "failed"
        clip_ms = (time.perf_counter_ns() - clip_start_ns) / 1_000_000.0
        total_ms = (time.perf_counter_ns() - total_start_ns) / 1_000_000.0

        now_iso = datetime.now(timezone.utc).isoformat()
        if registry is not None:
            registry.upsert_transfer(
                PersistedTransferRecord(
                    device_id=device_id,
                    transfer_id=cleaned_id,
                    direction=DIRECTION_INBOUND,
                    kind=TRANSFER_KIND_PDF,
                    batch_id=None,
                    status="success",
                    image_validation_status="ok",
                    file_save_status="ok",
                    clipboard_status=clip_status,
                    saved_filename=saved.filename,
                    storage_relpath=saved.relative_path,
                    saved_path=str(saved.path),
                    file_size=saved.size_bytes,
                    mime_type="application/pdf",
                    image_width=None,
                    image_height=None,
                    sha256=pdf_sha,
                    error_code=None,
                    error_message=None,
                    validate_ms=round(val_ms, 2),
                    save_ms=round(save_ms, 2),
                    clipboard_ms=round(clip_ms, 2),
                    total_ms=round(total_ms, 2),
                    created_at=now_iso,
                    updated_at=now_iso,
                    original_filename=f"{safe_stem}.pdf",
                )
            )

        res = TransferResult(
            transfer_id=cleaned_id,
            protocol_version=PROTOCOL_V2_VERSION,
            status="success",
            image_validation_status="ok",
            file_save_status="ok",
            clipboard_status=clip_status,
            deduplicated=False,
            saved_filename=saved.filename,
            saved_path=str(saved.path),
            file_size=saved.size_bytes,
            mime_type="application/pdf",
            image_width=None,
            image_height=None,
            sha256=pdf_sha,
            error_code=None,
            error_message=None,
            server_timing_ms=TransferTimingMs(
                round(val_ms, 2),
                round(save_ms, 2),
                round(clip_ms, 2),
                round(total_ms, 2),
            ),
            kind=TRANSFER_KIND_PDF,
            direction=DIRECTION_INBOUND,
            device_id=device_id,
            storage_relpath=saved.relative_path,
            original_filename=f"{safe_stem}.pdf",
        )
        self.coordinator._notify_completed(res)
        return res
