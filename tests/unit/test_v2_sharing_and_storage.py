"""Unit tests for v2 general-file sanitization, smart folder organization, and v3 schema."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from windows.app.storage import organizer
from windows.app.storage.files import StorageService, sanitize_general_filename
from windows.app.storage.migrations import LATEST_SCHEMA_VERSION, get_schema_version
from windows.app.storage.organizer import (
    ContainmentError,
    compute_smart_subparts,
    is_reparse_or_symlink,
    resolve_contained_target_dir,
)
from windows.app.storage.transfer_registry import TransferRegistry


def test_sanitize_general_filename_blocks_ads_trailing_dots_and_flags_executables() -> None:
    stem, ext, susp = sanitize_general_filename(r"C:\Temp\notes.txt:Zone.Identifier")
    assert (stem, ext, susp) == ("notes", ".txt", False)

    stem2, ext2, susp2 = sanitize_general_filename("../../payload.exe. ")
    assert (stem2, ext2, susp2) == ("payload", ".exe", True)

    stem3, ext3, susp3 = sanitize_general_filename("CON.pdf")
    assert (stem3, ext3, susp3) == ("CON_file", ".pdf", False)

    stem4, ext4, susp4 = sanitize_general_filename("install_script.ps1")
    assert (stem4, ext4, susp4) == ("install_script", ".ps1", True)


def test_smart_folder_subparts_and_symlink_containment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ts = datetime(2026, 12, 20, 14, 30, 0)
    assert compute_smart_subparts("flat", kind="file", extension=".pdf", device_name="Pixel 8", timestamp=ts) == ()
    assert compute_smart_subparts("by_date", kind="file", extension=".pdf", device_name="Pixel 8", timestamp=ts) == (
        "2026-12-20",
    )
    assert compute_smart_subparts("by_type", kind="file", extension=".pdf", device_name="Pixel 8", timestamp=ts) == (
        "Documents",
    )
    assert compute_smart_subparts("by_device", kind="file", extension=".pdf", device_name="Pixel 8", timestamp=ts) == (
        "Pixel 8",
    )
    assert compute_smart_subparts(
        "by_date_type", kind="image", extension=".jpg", device_name="Pixel 8", timestamp=ts
    ) == ("2026-12-20", "Images")
    assert compute_smart_subparts(
        "by_device_date", kind="text", extension=".txt", device_name="My:Phone/1", timestamp=ts
    ) == ("My_Phone_1", "2026-12-20")

    # Verify reparse-point & symlink stat detection directly
    reparse_stat = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x0400)
    monkeypatch.setattr(os, "lstat", lambda _p: reparse_stat)
    assert is_reparse_or_symlink(tmp_path / "any") is True
    monkeypatch.undo()

    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    escaped_link = root / "Documents"

    created_real_link = False
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(escaped_link), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        created_real_link = proc.returncode == 0
    if not created_real_link:
        escaped_link.mkdir()
        monkeypatch.setattr(
            organizer,
            "is_reparse_or_symlink",
            lambda p: Path(p).name == "Documents",
        )

    with pytest.raises(ContainmentError):
        resolve_contained_target_dir(root, ("Documents",))


def test_storage_service_preserves_general_names_and_handles_collisions(tmp_path: Path) -> None:
    storage = StorageService(tmp_path)
    r1 = storage.save_bytes_atomically(b"one", "report.pdf", ".pdf", 1, preserve_original_name=True)
    r2 = storage.save_bytes_atomically(b"two", "report.pdf", ".pdf", 2, preserve_original_name=True)
    assert r1.filename == "report.pdf"
    assert r2.filename == "report_1.pdf"
    assert r1.path.read_bytes() == b"one"
    assert r2.path.read_bytes() == b"two"


def test_v3_migration_schema_version(tmp_path: Path) -> None:
    reg = TransferRegistry(tmp_path / "snaplink.db")
    try:
        assert get_schema_version(reg._conn) == LATEST_SCHEMA_VERSION
    finally:
        reg.close()
