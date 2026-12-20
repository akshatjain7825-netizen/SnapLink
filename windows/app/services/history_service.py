"""Persistent transfer history search, retention, separate deletion, and one-click re-copy service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.protocol.constants import (
    DIRECTION_INBOUND,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.clipboard.windows_clipboard import ClipboardError
from windows.app.services.transfer_coordinator import TransferCoordinator
from windows.app.storage.transfer_registry import PersistedTransferRecord, TransferRegistry


class HistoryError(RuntimeError):
    """Structured error raised by HistoryService operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class HistoryService:
    """Provides searchable history queries, metadata retention, deletion, and serialized re-copy."""

    def __init__(self, coordinator: TransferCoordinator) -> None:
        self.coordinator = coordinator

    def _require_registry(self) -> TransferRegistry:
        if self.coordinator.transfer_registry is None:
            raise HistoryError("registry_unavailable", "Transfer history database is unavailable.")
        return self.coordinator.transfer_registry

    def search(
        self,
        *,
        device_id: str | None = None,
        direction: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PersistedTransferRecord]:
        registry = self.coordinator.transfer_registry
        if registry is None:
            return []
        return registry.search_transfers(
            device_id=device_id,
            direction=direction or None,
            kind=kind or None,
            status=status or None,
            query=query or None,
            limit=limit,
            offset=offset,
        )

    def recopy_to_clipboard(
        self,
        device_id: str,
        transfer_id: str,
        direction: str,
    ) -> str:
        """Re-copy a historical image, file, or stored text/link item using ClipboardService."""
        registry = self._require_registry()
        rec = registry.get_transfer(device_id, transfer_id, direction)
        if rec is None:
            raise HistoryError("record_not_found", "Transfer record was not found in history.")

        clipboard = self.coordinator.clipboard_service

        if rec.kind in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
            text = rec.text_content
            if text is None and rec.direction == "outbound":
                # Active outbound offers retain text_content until deleted/cleared.
                offers = registry.list_outbound_offers_for_device(device_id, include_terminal=True, limit=200)
                for offer in offers:
                    if offer.transfer_id == transfer_id and offer.text_content is not None:
                        text = offer.text_content
                        break
            if text is None:
                raise HistoryError(
                    "text_not_stored",
                    "Text content was not stored in history (metadata-only privacy mode is enabled).",
                )
            try:
                clipboard.copy_unicode_text(text)
            except ClipboardError as exc:
                raise HistoryError(exc.code, exc.message) from exc
            return f"Copied {rec.kind.upper()} to Windows clipboard."

        if not rec.saved_path:
            raise HistoryError("file_missing", "No file path is associated with this transfer record.")

        file_path = Path(rec.saved_path)
        if not file_path.is_file():
            raise HistoryError(
                "file_missing",
                f"File no longer exists or was moved: {file_path.name}",
            )

        try:
            if rec.kind == TRANSFER_KIND_IMAGE:
                clipboard.copy_image_bytes(file_path.read_bytes())
                return f"Copied image '{file_path.name}' to Windows clipboard."
            clipboard.copy_file_drop([file_path])
            return f"Copied file reference '{file_path.name}' to Windows clipboard."
        except ClipboardError as exc:
            raise HistoryError(exc.code, exc.message) from exc

    def delete_entry(
        self,
        device_id: str,
        transfer_id: str,
        direction: str,
        *,
        delete_file: bool = False,
    ) -> tuple[bool, bool]:
        """Delete a history entry and optionally unlink the inbound received file if inside root."""
        registry = self._require_registry()
        rec = registry.get_transfer(device_id, transfer_id, direction)
        if rec is None:
            return False, False

        file_deleted = False
        if delete_file and rec.direction == DIRECTION_INBOUND and rec.saved_path:
            dest_root = self.coordinator.storage_service.destination_dir.resolve()
            candidate = Path(rec.saved_path).resolve()
            try:
                candidate.relative_to(dest_root)
            except ValueError:
                candidate = None  # Never unlink paths outside SnapLink's managed destination root
            if candidate is not None and candidate.is_file():
                try:
                    candidate.unlink()
                    file_deleted = True
                except OSError:
                    file_deleted = False

        record_deleted = registry.delete_transfer(device_id, transfer_id, direction)
        return record_deleted, file_deleted

    def clear_history(self, device_id: str | None = None) -> int:
        """Delete SQLite transfer history records only (never deletes saved files)."""
        registry = self._require_registry()
        return registry.clear_transfers(device_id=device_id)

    def apply_retention(self, retention_days: int) -> int:
        """Prune transfer metadata records older than retention_days (0 disables pruning)."""
        if retention_days <= 0:
            return 0
        registry = self.coordinator.transfer_registry
        if registry is None:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(retention_days))).isoformat()
        return registry.prune_transfers_older_than(cutoff)
