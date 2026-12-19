"""Persistent application settings, runtime data paths, logging, and Windows startup integration."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import uuid
from dataclasses import asdict, dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from shared.protocol.constants import APP_NAME, DEFAULT_PORT
from windows.app.storage.files import default_received_folder

_SECRET_LOG_RE = re.compile(
    r"(token|secret|cookie|authorization|password)=([^\s,&;]+)",
    re.IGNORECASE,
)


def get_app_data_dir() -> Path:
    """Return the OneDrive-safe local application data directory (%LOCALAPPDATA%\\SnapLink)."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME.lower()


@dataclass(slots=True)
class AppSettings:
    """User-configurable desktop receiver settings persisted across restarts."""

    destination_folder: str = ""
    port: int = DEFAULT_PORT
    bind_interface: str = "0.0.0.0"
    receiver_enabled: bool = True
    notifications_enabled: bool = True
    minimize_to_tray: bool = True
    launch_at_login: bool = False
    max_upload_mb: int = 30
    use_https: bool = True

    def __post_init__(self) -> None:
        if not self.destination_folder:
            self.destination_folder = str(default_received_folder())
        self.port = max(1024, min(65535, int(self.port)))
        self.max_upload_mb = max(1, min(200, int(self.max_upload_mb)))
        self.bind_interface = (self.bind_interface or "0.0.0.0").strip() or "0.0.0.0"

    @property
    def destination_path(self) -> Path:
        return Path(self.destination_folder).expanduser()

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


class ConfigStore:
    """Atomic JSON persistence for AppSettings."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = (config_path or (get_app_data_dir() / "config.json")).expanduser().resolve()

    def load(self) -> AppSettings:
        """Load persisted settings, falling back safely to defaults on missing or invalid JSON."""
        if not self.config_path.is_file():
            return AppSettings()

        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return AppSettings()
            return AppSettings(
                destination_folder=str(raw.get("destination_folder") or default_received_folder()),
                port=int(raw.get("port", DEFAULT_PORT)),
                bind_interface=str(raw.get("bind_interface", "0.0.0.0")),
                receiver_enabled=bool(raw.get("receiver_enabled", True)),
                notifications_enabled=bool(raw.get("notifications_enabled", True)),
                minimize_to_tray=bool(raw.get("minimize_to_tray", True)),
                launch_at_login=bool(raw.get("launch_at_login", False)),
                max_upload_mb=int(raw.get("max_upload_mb", 30)),
                use_https=bool(raw.get("use_https", True)),
            )
        except (OSError, ValueError, TypeError):
            return AppSettings()

    def save(self, settings: AppSettings) -> None:
        """Persist settings atomically using a temporary file and os.replace."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.parent / f".{self.config_path.name}.{uuid.uuid4().hex[:8]}.tmp"
        payload = json.dumps(asdict(settings), indent=2)
        try:
            with open(tmp_path, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.config_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


class _RedactingFilter(logging.Filter):
    """Scrub accidental token or secret key-value patterns from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_LOG_RE.sub(r"\1=[REDACTED]", record.msg)
        return True


def setup_logging(log_dir: Path | None = None) -> logging.Logger:
    """Configure rotating local file logging for SnapLink."""
    resolved_dir = (log_dir or (get_app_data_dir() / "logs")).expanduser().resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    log_file = resolved_dir / "snaplink.log"

    logger = logging.getLogger("snaplink")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = _RedactingFilter()

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    logger.addHandler(file_handler)

    if sys.stderr is not None:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(redactor)
        logger.addHandler(stream_handler)
    return logger


def default_startup_command() -> str:
    """Return the command registered for optional Windows launch-at-login."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" -m windows.app.main'


def set_launch_at_login(enabled: bool, command: str | None = None) -> bool:
    """Enable or disable HKCU Run startup registration on Windows."""
    if sys.platform != "win32":
        return False

    import winreg

    run_key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command or default_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
