"""Dark-mode design tokens, QSS stylesheet, and crisp programmatic app icons."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

BG_PRIMARY = "#101114"
BG_SECONDARY = "#1C1E25"
BG_ELEVATED = "#252730"
ACCENT = "#6366F1"
ACCENT_HOVER = "#5254E0"
TEXT_PRIMARY = "#F4F4F5"
TEXT_SECONDARY = "#A1A1AA"
SUCCESS = "#22C55E"
WARNING = "#F59E0B"
ERROR = "#EF4444"
BORDER = "#30323B"


def build_stylesheet() -> str:
    """Return the SnapLink dark-mode Qt stylesheet."""
    return f"""
    QMainWindow, QWidget#CentralRoot {{
        background-color: {BG_PRIMARY};
        color: {TEXT_PRIMARY};
        font-family: "Segoe UI", system-ui, sans-serif;
        font-size: 13px;
    }}
    QFrame#Sidebar {{
        background-color: {BG_SECONDARY};
        border-right: 1px solid {BORDER};
    }}
    QFrame.Card {{
        background-color: {BG_SECONDARY};
        border: 1px solid {BORDER};
        border-radius: 10px;
    }}
    QFrame.SubCard {{
        background-color: {BG_ELEVATED};
        border: 1px solid {BORDER};
        border-radius: 8px;
    }}
    QLabel {{
        color: {TEXT_PRIMARY};
        background: transparent;
    }}
    QLabel.Muted {{
        color: {TEXT_SECONDARY};
    }}
    QLabel.SectionTitle {{
        font-size: 16px;
        font-weight: 600;
        color: {TEXT_PRIMARY};
    }}
    QLabel.CardTitle {{
        font-size: 13px;
        font-weight: 600;
        color: {TEXT_PRIMARY};
    }}
    QLabel.Mono {{
        font-family: "Cascadia Code", "Consolas", monospace;
    }}
    QPushButton.NavButton {{
        text-align: left;
        padding: 10px 14px;
        border: none;
        border-radius: 8px;
        background-color: transparent;
        color: {TEXT_SECONDARY};
        font-weight: 500;
    }}
    QPushButton.NavButton:hover {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
    }}
    QPushButton.NavButton[active="true"] {{
        background-color: {ACCENT};
        color: #FFFFFF;
        font-weight: 600;
    }}
    QPushButton.PrimaryBtn {{
        background-color: {ACCENT};
        color: #FFFFFF;
        border: none;
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
        min-height: 20px;
    }}
    QPushButton.PrimaryBtn:hover {{
        background-color: {ACCENT_HOVER};
    }}
    QPushButton.PrimaryBtn:disabled {{
        background-color: {BG_ELEVATED};
        color: {TEXT_SECONDARY};
    }}
    QPushButton.SecondaryBtn {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER};
        border-radius: 8px;
        padding: 7px 14px;
        font-weight: 500;
        min-height: 20px;
    }}
    QPushButton.SecondaryBtn:hover {{
        border-color: {ACCENT};
    }}
    QPushButton.SecondaryBtn:disabled {{
        color: {TEXT_SECONDARY};
    }}
    QLineEdit, QSpinBox, QComboBox {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER};
        border-radius: 7px;
        padding: 6px 10px;
        min-height: 20px;
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
        border-color: {ACCENT};
    }}
    QComboBox QAbstractItemView {{
        background-color: {BG_ELEVATED};
        color: {TEXT_PRIMARY};
        selection-background-color: {ACCENT};
        border: 1px solid {BORDER};
    }}
    QCheckBox {{
        color: {TEXT_PRIMARY};
        spacing: 8px;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1px solid {BORDER};
        background-color: {BG_ELEVATED};
    }}
    QCheckBox::indicator:checked {{
        background-color: {ACCENT};
        border-color: {ACCENT};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    """


def create_app_icon(running: bool = True) -> QIcon:
    """Create a crisp programmatic SnapLink icon with status indicator dot."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # Rounded dark indigo badge
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(ACCENT))
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)

    # Minimal camera / link viewfinder frame
    pen = QPen(QColor("#FFFFFF"))
    pen.setWidth(4)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(16, 18, 32, 26, 6, 6)
    painter.drawEllipse(26, 25, 12, 12)

    # Status dot (green if running, muted red if stopped)
    painter.setPen(QPen(QColor(BG_PRIMARY), 2))
    painter.setBrush(QColor(SUCCESS if running else ERROR))
    painter.drawEllipse(44, 44, 16, 16)

    painter.end()
    return QIcon(pixmap)
