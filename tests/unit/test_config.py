"""Unit tests for persistent configuration, validation clamping, and log redaction."""

import logging
from pathlib import Path

from windows.app.config import AppSettings, ConfigStore, _RedactingFilter


def test_config_store_round_trip_and_fallback(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    store = ConfigStore(config_path=cfg_path)

    defaults = store.load()
    assert defaults.port == 5050
    assert defaults.minimize_to_tray is False

    custom = AppSettings(
        destination_folder=str(tmp_path / "Photos"),
        port=5555,
        bind_interface="127.0.0.1",
        receiver_enabled=False,
        notifications_enabled=False,
        minimize_to_tray=False,
        launch_at_login=True,
        max_upload_mb=45,
    )
    store.save(custom)
    reloaded = store.load()
    assert reloaded.destination_folder == str(tmp_path / "Photos")
    assert reloaded.port == 5555
    assert reloaded.bind_interface == "127.0.0.1"
    assert reloaded.receiver_enabled is False
    assert reloaded.notifications_enabled is False
    assert reloaded.minimize_to_tray is False
    assert reloaded.launch_at_login is True
    assert reloaded.max_upload_mb == 45

    # Corrupt JSON safely falls back to defaults
    cfg_path.write_text("{corrupt-json", encoding="utf-8")
    fallback = store.load()
    assert fallback.port == 5050


def test_app_settings_clamps_out_of_range_values(tmp_path: Path) -> None:
    settings = AppSettings(
        destination_folder=str(tmp_path),
        port=80,
        max_upload_mb=999,
    )
    assert settings.port == 1024
    assert settings.max_upload_mb == 200


def test_log_redacting_filter_scrubs_secrets() -> None:
    filt = _RedactingFilter()
    record = logging.LogRecord(
        name="snaplink",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Pairing request token=supersecret123 cookie=abcDEF",
        args=(),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert "supersecret123" not in record.msg
    assert "abcDEF" not in record.msg
    assert "token=[REDACTED]" in record.msg


def test_config_store_ignores_obsolete_direct_usb_keys(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        '{"port": 5060, "use_https": true, "direct_usb_enabled": true, "direct_usb_backend": "usbdk"}',
        encoding="utf-8",
    )
    loaded = ConfigStore(config_path=cfg_path).load()
    assert loaded.port == 5060
    assert loaded.use_https is True
    assert not hasattr(loaded, "direct_usb_enabled")
