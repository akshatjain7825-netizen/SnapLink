"""Windows DPAPI helpers for protecting locally stored private keys and HMAC secrets."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from shared.protocol.constants import APP_NAME


def protect_bytes(data: bytes, description: str = APP_NAME) -> bytes:
    """Encrypt bytes using the current Windows user's DPAPI key."""
    if sys.platform == "win32":
        import win32crypt

        return win32crypt.CryptProtectData(data, description, None, None, None, 0)
    return data


def unprotect_bytes(blob: bytes) -> bytes:
    """Decrypt bytes previously protected with Windows DPAPI."""
    if sys.platform == "win32":
        import win32crypt

        _desc, plaintext = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return plaintext
    return blob


def write_protected_file(path: Path, plaintext: bytes, description: str = APP_NAME) -> None:
    """Protect plaintext with DPAPI and write atomically to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = protect_bytes(plaintext, description=description)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "wb") as handle:
            handle.write(blob)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_protected_file(path: Path) -> bytes:
    """Read and decrypt a DPAPI-protected file."""
    return unprotect_bytes(path.read_bytes())
