"""Application-scoped QShortcut and optional Win32 RegisterHotKey manager (no keylogging)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

DEFAULT_SHORTCUTS: dict[str, str] = {
    "open_restore": "Ctrl+Shift+S",
    "show_history": "Ctrl+Shift+H",
    "copy_latest": "Ctrl+Shift+L",
    "send_selected": "Ctrl+Shift+U",
    "toggle_sync_pause": "Ctrl+Shift+P",
}

SHORTCUT_LABELS: dict[str, str] = {
    "open_restore": "Open / Restore SnapLink",
    "show_history": "Open Transfer History",
    "copy_latest": "Re-Copy Latest Received Item",
    "send_selected": "Open Send to Phone",
    "toggle_sync_pause": "Pause / Resume Clipboard Sync",
}

RESERVED_COMBOS = frozenset(
    {
        "CTRL+C",
        "CTRL+V",
        "CTRL+X",
        "CTRL+A",
        "CTRL+Z",
        "CTRL+Y",
        "ALT+F4",
    }
)


def normalize_shortcut_text(raw: str) -> str:
    """Normalize key sequence text cleanly (returns '' when empty/disabled)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return ""
    seq = QKeySequence(cleaned)
    return seq.toString(QKeySequence.SequenceFormat.PortableText)


def validate_shortcut_map(shortcuts: dict[str, str]) -> dict[str, str]:
    """Validate and normalize shortcut bindings, rejecting reserved OS combos and duplicates."""
    normalized: dict[str, str] = {}
    seen_combos: dict[str, str] = {}

    for action in DEFAULT_SHORTCUTS:
        raw_val = shortcuts.get(action, DEFAULT_SHORTCUTS[action])
        norm = normalize_shortcut_text(raw_val)
        if norm:
            upper = norm.upper().replace(" ", "")
            if upper in RESERVED_COMBOS:
                raise ValueError(f"Shortcut '{norm}' is reserved for system/clipboard actions.")
            if upper in seen_combos:
                other = SHORTCUT_LABELS.get(seen_combos[upper], seen_combos[upper])
                raise ValueError(f"Shortcut '{norm}' conflicts with '{other}'.")
            seen_combos[upper] = action
        normalized[action] = norm
    return normalized


def _parse_win32_hotkey(combo: str) -> tuple[int, int] | None:
    """Parse a portable key sequence into (win32_modifiers, virtual_key)."""
    if not combo:
        return None
    parts = [p.strip().upper() for p in combo.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0x4000  # MOD_NOREPEAT
    key_part = parts[-1]
    for mod in parts[:-1]:
        if mod in {"CTRL", "CONTROL"}:
            mods |= 0x0002
        elif mod == "SHIFT":
            mods |= 0x0004
        elif mod == "ALT":
            mods |= 0x0001
        elif mod in {"META", "WIN", "SUPER"}:
            mods |= 0x0008
        else:
            return None

    if len(key_part) == 1 and ("A" <= key_part <= "Z" or "0" <= key_part <= "9"):
        vk = ord(key_part)
    elif key_part.startswith("F") and key_part[1:].isdigit():
        fnum = int(key_part[1:])
        if not (1 <= fnum <= 12):
            return None
        vk = 0x70 + (fnum - 1)
    else:
        return None
    return mods, vk


@dataclass
class _Win32HotkeyFilter(QAbstractNativeEventFilter):
    callbacks: dict[int, Callable[[], None]]

    def __post_init__(self) -> None:
        super().__init__()

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312:  # WM_HOTKEY
                    cb = self.callbacks.get(int(msg.wParam))
                    if cb is not None:
                        cb()
                        return True, 0
            except Exception:
                pass
        return False, 0


class ShortcutManager:
    """Registers window-scoped QShortcuts and optional Win32 RegisterHotKey bindings cleanly."""

    def __init__(self, parent_widget: QWidget, handlers: dict[str, Callable[[], None]]) -> None:
        self._parent = parent_widget
        self._handlers = handlers
        self._qshortcuts: list[QShortcut] = []
        self._registered_hotkey_ids: list[int] = []
        self._hotkey_filter: _Win32HotkeyFilter | None = None

    def apply(self, shortcuts: dict[str, str], *, enable_global: bool = False) -> list[str]:
        """Clear previous bindings and install validated shortcuts. Returns any global warnings."""
        self.clear()
        validated = validate_shortcut_map(shortcuts)
        warnings_out: list[str] = []

        for action, combo in validated.items():
            if not combo:
                continue
            handler = self._handlers.get(action)
            if handler is None:
                continue
            sc = QShortcut(QKeySequence(combo), self._parent)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(handler)
            self._qshortcuts.append(sc)

        if enable_global and os.name == "nt":
            hwnd = int(self._parent.winId())
            user32 = ctypes.windll.user32
            callbacks: dict[int, Callable[[], None]] = {}
            idx = 9100
            for action, combo in validated.items():
                if not combo:
                    continue
                handler = self._handlers.get(action)
                parsed = _parse_win32_hotkey(combo)
                if handler is None or parsed is None:
                    continue
                mods, vk = parsed
                idx += 1
                if user32.RegisterHotKey(hwnd, idx, mods, vk):
                    self._registered_hotkey_ids.append(idx)
                    callbacks[idx] = handler
                else:
                    warnings_out.append(f"Global hotkey '{combo}' unavailable (already used by Windows/another app).")
            if callbacks:
                from PySide6.QtCore import QCoreApplication

                app = QCoreApplication.instance()
                if app is not None:
                    self._hotkey_filter = _Win32HotkeyFilter(callbacks)
                    app.installNativeEventFilter(self._hotkey_filter)

        return warnings_out

    def clear(self) -> None:
        for sc in self._qshortcuts:
            sc.setEnabled(False)
            sc.deleteLater()
        self._qshortcuts.clear()

        if os.name == "nt" and self._registered_hotkey_ids:
            try:
                hwnd = int(self._parent.winId())
                user32 = ctypes.windll.user32
                for hk_id in self._registered_hotkey_ids:
                    user32.UnregisterHotKey(hwnd, hk_id)
            except Exception:
                pass
            self._registered_hotkey_ids.clear()

        if self._hotkey_filter is not None:
            try:
                from PySide6.QtCore import QCoreApplication

                app = QCoreApplication.instance()
                if app is not None:
                    app.removeNativeEventFilter(self._hotkey_filter)
            except Exception:
                pass
            self._hotkey_filter = None
