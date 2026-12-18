"""Unit tests for filename sanitization and atomic local storage."""

from datetime import datetime
from pathlib import Path

import pytest

from windows.app.storage.files import (
    StorageService,
    generate_unique_filename,
    sanitize_filename_stem,
)


def test_sanitize_filename_stem_prevents_traversal_and_reserved_names() -> None:
    assert sanitize_filename_stem("../../etc/passwd") == "passwd"
    assert sanitize_filename_stem(r"C:\Users\alice\Desktop\my photo!.jpg") == "my_photo"
    assert sanitize_filename_stem("C:secret.png") == "secret"
    assert sanitize_filename_stem("CON.jpg") == "CON_file"
    assert sanitize_filename_stem("nul") == "nul_file"
    assert sanitize_filename_stem("...\x00...") == "photo"
    assert sanitize_filename_stem("a" * 80 + ".jpg") == "a" * 48


def test_generate_unique_filename_format() -> None:
    ts = datetime(2026, 12, 18, 16, 20, 5, 123456)
    name = generate_unique_filename("camera_shot", ".JPG", 7, timestamp=ts)
    assert name == "snaplink_20261218_162005_123_0007_camera_shot.jpg"


def test_storage_service_saves_exact_bytes_and_prevents_collisions(tmp_path: Path) -> None:
    storage = StorageService(destination_dir=tmp_path)
    payload_a = b"\xff\xd8\xff\xe0exact-original-bytes-a"
    payload_b = b"\xff\xd8\xff\xe0exact-original-bytes-b"

    saved_a = storage.save_bytes_atomically(payload_a, "photo.jpg", ".jpg", sequence=1)
    saved_b = storage.save_bytes_atomically(payload_b, "photo.jpg", ".jpg", sequence=1)

    assert saved_a.path != saved_b.path
    assert saved_a.path.read_bytes() == payload_a
    assert saved_b.path.read_bytes() == payload_b
    # No lingering .tmp files
    assert not any(p.name.endswith(".tmp") for p in tmp_path.iterdir())
