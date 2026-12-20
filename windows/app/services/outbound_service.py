"""Scoped laptop-to-phone outbound sharing service with range downloads and delivery verification."""

from __future__ import annotations

import hashlib
import mimetypes
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Sequence
from urllib.parse import quote

from shared.protocol.constants import (
    DEFAULT_MAX_TEXT_BYTES,
    DIRECTION_OUTBOUND,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.security.device_store import DeviceStore
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.transfer_registry import (
    PersistedOutboundOffer,
    PersistedTransferRecord,
    TransferRegistry,
)

_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class OutboundShareError(RuntimeError):
    """Structured error raised by OutboundShareService."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class OfferDownloadSlice:
    """Validated file/bytes slice ready for range-aware streaming."""

    offer: PersistedOutboundOffer
    source_path: Path | None
    inline_bytes: bytes | None
    start: int
    end: int
    total_size: int
    is_partial: bool
    filename: str
    mime_type: str
    sha256: str | None


def build_content_disposition(filename: str) -> str:
    """Build an attachment Content-Disposition header safe against header injection."""
    cleaned = re.sub(r'[\r\n"\\]+', "_", filename or "download.bin").strip() or "download.bin"
    ascii_fallback = cleaned.encode("ascii", "ignore").decode("ascii").strip() or "download.bin"
    encoded = quote(cleaned, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _hash_file_streaming(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _parse_range_header(range_header: str | None, total_size: int) -> tuple[int, int, bool]:
    if not range_header:
        return 0, total_size - 1, False
    match = _RANGE_RE.match(range_header.strip())
    if not match:
        raise OutboundShareError("invalid_range", "Malformed Range header.", 416)
    raw_start, raw_end = match.group(1), match.group(2)
    if not raw_start and not raw_end:
        raise OutboundShareError("invalid_range", "Empty byte range.", 416)

    if not raw_start:
        # Suffix byte range: bytes=-N
        suffix = int(raw_end)
        if suffix <= 0:
            raise OutboundShareError("invalid_range", "Suffix range must be positive.", 416)
        start = max(0, total_size - suffix)
        end = total_size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else (total_size - 1)
        if start >= total_size or end < start:
            raise OutboundShareError("invalid_range", "Requested byte range is out of bounds.", 416)
        end = min(end, total_size - 1)

    return start, end, True


class OutboundShareService:
    """Manages explicit laptop-to-phone scoped offers, range downloads, and acknowledgements."""

    def __init__(
        self,
        coordinator: TransferCoordinator,
        device_store: DeviceStore | None,
        *,
        on_offer_changed: Callable[[], None] | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.device_store = device_store
        self._on_offer_changed = on_offer_changed

    def _notify(self) -> None:
        if self._on_offer_changed is not None:
            try:
                self._on_offer_changed()
            except Exception:
                pass

    def _require_registry(self) -> TransferRegistry:
        if self.coordinator.transfer_registry is None:
            raise OutboundShareError("registry_unavailable", "Transfer registry unavailable.", 503)
        return self.coordinator.transfer_registry

    def _validate_recipients(self, target_device_ids: Sequence[str]) -> list[str]:
        seen: list[str] = []
        for raw_id in target_device_ids:
            did = raw_id.strip()
            if not did or did in seen:
                continue
            if self.device_store is not None:
                dev = self.device_store.get_device(did)
                if dev is None:
                    raise OutboundShareError("device_not_found", f"Recipient device '{did}' not found.", 404)
                if dev.is_revoked:
                    raise OutboundShareError("device_revoked", f"Recipient '{dev.name}' is revoked.", 409)
            seen.append(did)
        if not seen:
            raise OutboundShareError("no_recipients", "Select at least one active paired phone.", 400)
        return seen

    def prune_expired_offers(self) -> int:
        registry = self.coordinator.transfer_registry
        if registry is None:
            return 0
        now_iso = datetime.now(timezone.utc).isoformat()
        expired = registry.mark_expired_outbound_offers(now_iso)
        for offer in expired:
            registry.update_transfer_status(
                offer.target_device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "expired",
                error_code="offer_expired",
                error_message="Outbound offer expired before delivery completed.",
            )
        return len(expired)

    def _check_source_integrity(
        self,
        offer: PersistedOutboundOffer,
        registry: TransferRegistry,
    ) -> PersistedOutboundOffer:
        if offer.kind not in {TRANSFER_KIND_FILE, TRANSFER_KIND_IMAGE}:
            return offer
        if offer.status not in {"pending", "downloading", "downloaded"}:
            return offer
        if not offer.source_path:
            updated = registry.update_outbound_offer_status(offer.offer_id, "source_missing")
            registry.update_transfer_status(
                offer.target_device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "error",
                error_code="source_missing",
                error_message="Source file no longer exists on Windows.",
            )
            return updated or offer

        path = Path(offer.source_path)
        if not path.is_file():
            updated = registry.update_outbound_offer_status(offer.offer_id, "source_missing")
            registry.update_transfer_status(
                offer.target_device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "error",
                error_code="source_missing",
                error_message="Source file was moved or deleted on Windows.",
            )
            return updated or offer

        stat = path.stat()
        if (
            (offer.source_size is not None and stat.st_size != offer.source_size)
            or (offer.source_mtime_ns is not None and stat.st_mtime_ns != offer.source_mtime_ns)
        ):
            updated = registry.update_outbound_offer_status(offer.offer_id, "source_changed")
            registry.update_transfer_status(
                offer.target_device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "error",
                error_code="source_changed",
                error_message="Source file changed on Windows after the offer was queued.",
            )
            return updated or offer
        return offer

    def create_file_offers(
        self,
        file_path: Path,
        target_device_ids: Sequence[str],
        *,
        expires_seconds: int = 86400,
    ) -> list[PersistedOutboundOffer]:
        registry = self._require_registry()
        recipients = self._validate_recipients(target_device_ids)

        resolved = Path(file_path).expanduser().resolve()
        if not resolved.is_file():
            raise OutboundShareError("source_not_found", f"Selected file does not exist: {resolved}", 404)

        stat = resolved.stat()
        size = int(stat.st_size)
        if size <= 0:
            raise OutboundShareError("empty_file", "Cannot send an empty file.", 400)
        if size > self.coordinator.max_file_bytes:
            raise OutboundShareError(
                "payload_too_large",
                f"File ({size} bytes) exceeds limit of {self.coordinator.max_file_bytes} bytes.",
                413,
            )

        digest = _hash_file_streaming(resolved)
        mime_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
        kind = TRANSFER_KIND_IMAGE if mime_type.startswith("image/") else TRANSFER_KIND_FILE

        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=expires_seconds)
        now_iso = now.isoformat()

        created: list[PersistedOutboundOffer] = []
        for did in recipients:
            offer_id = uuid.uuid4().hex
            transfer_id = f"out-{offer_id[:16]}"
            offer = PersistedOutboundOffer(
                offer_id=offer_id,
                target_device_id=did,
                transfer_id=transfer_id,
                kind=kind,
                title=resolved.name,
                mime_type=mime_type,
                file_size=size,
                sha256=digest,
                source_path=str(resolved),
                source_mtime_ns=stat.st_mtime_ns,
                source_size=size,
                text_content=None,
                status="pending",
                bytes_served=0,
                expires_at=expires.isoformat(),
                created_at=now_iso,
                updated_at=now_iso,
                acknowledged_at=None,
            )
            saved = registry.create_outbound_offer(offer)
            registry.upsert_transfer(
                PersistedTransferRecord(
                    device_id=did,
                    transfer_id=transfer_id,
                    direction=DIRECTION_OUTBOUND,
                    kind=kind,
                    batch_id=None,
                    status="pending",
                    image_validation_status="skipped",
                    file_save_status="ok",
                    clipboard_status="skipped",
                    saved_filename=resolved.name,
                    storage_relpath=resolved.name,
                    saved_path=str(resolved),
                    file_size=size,
                    mime_type=mime_type,
                    image_width=None,
                    image_height=None,
                    sha256=digest,
                    error_code=None,
                    error_message=None,
                    validate_ms=0.0,
                    save_ms=0.0,
                    clipboard_ms=0.0,
                    total_ms=0.0,
                    created_at=now_iso,
                    updated_at=now_iso,
                    original_filename=resolved.name,
                )
            )
            created.append(saved)

        self._notify()
        return created

    def create_text_offers(
        self,
        text: str,
        target_device_ids: Sequence[str],
        *,
        expires_seconds: int = 86400,
    ) -> list[PersistedOutboundOffer]:
        registry = self._require_registry()
        recipients = self._validate_recipients(target_device_ids)

        if not text:
            raise OutboundShareError("empty_text", "Text payload cannot be empty.", 400)
        raw_bytes = text.encode("utf-8")
        if len(raw_bytes) > DEFAULT_MAX_TEXT_BYTES:
            raise OutboundShareError(
                "payload_too_large",
                f"Text exceeds maximum of {DEFAULT_MAX_TEXT_BYTES} bytes.",
                413,
            )

        kind = TRANSFER_KIND_URL if _URL_RE.match(text.strip()) else TRANSFER_KIND_TEXT
        digest = hashlib.sha256(raw_bytes).hexdigest()
        first_line = text.strip().splitlines()[0][:64]
        title = first_line or ("Shared Link" if kind == TRANSFER_KIND_URL else "Shared Text")

        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=expires_seconds)
        now_iso = now.isoformat()
        save_text = bool(self.coordinator.save_text_history_content)

        created: list[PersistedOutboundOffer] = []
        for did in recipients:
            offer_id = uuid.uuid4().hex
            transfer_id = f"out-{offer_id[:16]}"
            offer = PersistedOutboundOffer(
                offer_id=offer_id,
                target_device_id=did,
                transfer_id=transfer_id,
                kind=kind,
                title=title,
                mime_type="text/plain; charset=utf-8",
                file_size=len(raw_bytes),
                sha256=digest,
                source_path=None,
                source_mtime_ns=None,
                source_size=None,
                text_content=text,
                status="pending",
                bytes_served=0,
                expires_at=expires.isoformat(),
                created_at=now_iso,
                updated_at=now_iso,
                acknowledged_at=None,
            )
            saved = registry.create_outbound_offer(offer)
            registry.upsert_transfer(
                PersistedTransferRecord(
                    device_id=did,
                    transfer_id=transfer_id,
                    direction=DIRECTION_OUTBOUND,
                    kind=kind,
                    batch_id=None,
                    status="pending",
                    image_validation_status="skipped",
                    file_save_status="skipped",
                    clipboard_status="skipped",
                    saved_filename=title,
                    storage_relpath=None,
                    saved_path=None,
                    file_size=len(raw_bytes),
                    mime_type="text/plain; charset=utf-8",
                    image_width=None,
                    image_height=None,
                    sha256=digest,
                    error_code=None,
                    error_message=None,
                    validate_ms=0.0,
                    save_ms=0.0,
                    clipboard_ms=0.0,
                    total_ms=0.0,
                    created_at=now_iso,
                    updated_at=now_iso,
                    original_filename=title,
                    text_preview_optin=save_text,
                    text_content=text if save_text else None,
                )
            )
            created.append(saved)

        self._notify()
        return created

    def list_inbox_offers(
        self,
        device_id: str,
        *,
        include_terminal: bool = False,
    ) -> list[PersistedOutboundOffer]:
        self.prune_expired_offers()
        registry = self._require_registry()
        offers = registry.list_outbound_offers_for_device(
            device_id,
            include_terminal=include_terminal,
        )
        checked = [self._check_source_integrity(o, registry) for o in offers]
        if not include_terminal:
            return [o for o in checked if o.status in {"pending", "downloading", "downloaded"}]
        return checked

    def prepare_offer_download(
        self,
        offer_id: str,
        device_id: str,
        range_header: str | None = None,
    ) -> OfferDownloadSlice:
        self.prune_expired_offers()
        registry = self._require_registry()
        offer = registry.get_outbound_offer(offer_id)
        if offer is None or offer.target_device_id != device_id:
            raise OutboundShareError("offer_not_found", "Offer not found.", 404)

        offer = self._check_source_integrity(offer, registry)
        if offer.status == "expired":
            raise OutboundShareError("offer_expired", "Offer has expired.", 410)
        if offer.status in {"canceled", "declined"}:
            raise OutboundShareError("offer_unavailable", f"Offer was {offer.status}.", 409)
        if offer.status == "source_missing":
            raise OutboundShareError("source_missing", "Source file no longer exists on Windows.", 404)
        if offer.status == "source_changed":
            raise OutboundShareError("source_changed", "Source file changed on Windows after offer was sent.", 409)

        if offer.kind in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
            inline = (offer.text_content or "").encode("utf-8")
            total_size = len(inline)
            start, end, is_partial = _parse_range_header(range_header, total_size)
            updated = registry.update_outbound_offer_status(offer.offer_id, "downloading")
            self._notify()
            return OfferDownloadSlice(
                offer=updated or offer,
                source_path=None,
                inline_bytes=inline,
                start=start,
                end=end,
                total_size=total_size,
                is_partial=is_partial,
                filename=f"{offer.title}.txt",
                mime_type="text/plain; charset=utf-8",
                sha256=offer.sha256,
            )

        if not offer.source_path:
            raise OutboundShareError("source_missing", "Source path unavailable.", 404)
        src_path = Path(offer.source_path)
        total_size = offer.file_size
        start, end, is_partial = _parse_range_header(range_header, total_size)
        updated = registry.update_outbound_offer_status(offer.offer_id, "downloading")
        self._notify()
        return OfferDownloadSlice(
            offer=updated or offer,
            source_path=src_path,
            inline_bytes=None,
            start=start,
            end=end,
            total_size=total_size,
            is_partial=is_partial,
            filename=offer.title,
            mime_type=offer.mime_type or "application/octet-stream",
            sha256=offer.sha256,
        )

    def complete_offer_stream(self, offer_id: str, bytes_sent: int, reached_eof: bool) -> None:
        registry = self.coordinator.transfer_registry
        if registry is None:
            return
        offer = registry.get_outbound_offer(offer_id)
        if offer is None or offer.status in {"acknowledged", "declined", "canceled", "expired"}:
            return
        new_bytes = max(offer.bytes_served, bytes_sent)
        new_status = "downloaded" if reached_eof else "downloading"
        registry.update_outbound_offer_status(offer_id, new_status, bytes_served=new_bytes)
        if new_status == "downloaded":
            registry.update_transfer_status(
                offer.target_device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "downloaded",
            )
        self._notify()

    def acknowledge_offer(
        self,
        offer_id: str,
        device_id: str,
        action: str,
    ) -> PersistedOutboundOffer:
        self.prune_expired_offers()
        registry = self._require_registry()
        offer = registry.get_outbound_offer(offer_id)
        if offer is None or offer.target_device_id != device_id:
            raise OutboundShareError("offer_not_found", "Offer not found.", 404)
        if offer.status == "expired":
            raise OutboundShareError("offer_expired", "Offer has expired.", 410)
        if offer.status == "canceled":
            raise OutboundShareError("offer_canceled", "Offer was canceled on Windows.", 409)

        cleaned = action.strip().lower()
        if cleaned not in {"downloaded", "acknowledged", "declined"}:
            raise OutboundShareError("invalid_action", "Action must be downloaded, acknowledged, or declined.", 400)

        now_iso = datetime.now(timezone.utc).isoformat()
        if cleaned == "acknowledged":
            updated = registry.update_outbound_offer_status(
                offer_id,
                "acknowledged",
                bytes_served=offer.file_size,
                acknowledged_at=now_iso,
            )
            registry.update_transfer_status(
                device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "success",
            )
        elif cleaned == "declined":
            updated = registry.update_outbound_offer_status(
                offer_id,
                "declined",
                acknowledged_at=now_iso,
            )
            registry.update_transfer_status(
                device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "declined",
            )
        else:
            updated = registry.update_outbound_offer_status(
                offer_id,
                "downloaded",
                bytes_served=offer.file_size,
            )
            registry.update_transfer_status(
                device_id,
                offer.transfer_id,
                DIRECTION_OUTBOUND,
                "downloaded",
            )

        self._notify()
        return updated or offer

    def cancel_offer(self, offer_id: str) -> PersistedOutboundOffer | None:
        registry = self._require_registry()
        offer = registry.get_outbound_offer(offer_id)
        if offer is None:
            return None
        if offer.status in {"acknowledged", "declined", "canceled", "expired"}:
            return offer
        updated = registry.update_outbound_offer_status(offer_id, "canceled")
        registry.update_transfer_status(
            offer.target_device_id,
            offer.transfer_id,
            DIRECTION_OUTBOUND,
            "canceled",
        )
        self._notify()
        return updated
