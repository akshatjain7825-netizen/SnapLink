"""Main PySide6 desktop window and system tray integration for SnapLink."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from shared.protocol.constants import (
    APP_NAME,
    PROTOCOL_VERSION,
    TRANSFER_KIND_FILE,
    TRANSFER_KIND_IMAGE,
    TRANSFER_KIND_PDF,
    TRANSFER_KIND_TEXT,
    TRANSFER_KIND_URL,
)
from windows.app.clipboard.windows_clipboard import ClipboardError, ClipboardService
from windows.app.config import AppSettings, ConfigStore, set_launch_at_login
from windows.app.network.discovery import NetworkEndpoint, discover_local_endpoints
from windows.app.network.usb_aoa_host import UsbAoaHost, UsbHostState, probe_direct_usb_capability
from windows.app.notifications.tray_notifier import TrayNotifier
from windows.app.security.certs import CertManager
from windows.app.security.device_store import DeviceRecord
from windows.app.security.pairing import PairingCoordinator
from windows.app.services.clipboard_sync import ClipboardSyncService
from windows.app.services.history_service import HistoryError, HistoryService
from windows.app.services.outbound_service import OutboundShareError, OutboundShareService
from windows.app.services.server_manager import ReceiverServerManager
from windows.app.services.transfer_coordinator import TransferCoordinator, TransferResult
from windows.app.storage.files import StorageService
from windows.app.ui.bridge import DesktopBridge, PendingPairingApproval
from windows.app.ui.shortcuts import DEFAULT_SHORTCUTS, SHORTCUT_LABELS, ShortcutManager
from windows.app.ui.theme import (
    ERROR,
    SUCCESS,
    TEXT_SECONDARY,
    WARNING,
    build_stylesheet,
    create_app_icon,
)

logger = logging.getLogger("snaplink.ui")


def load_exif_pixmap(image_path: Path, max_width: int, max_height: int) -> QPixmap | None:
    """Load an image with Pillow, apply EXIF orientation, and scale safely to a QPixmap."""
    if not image_path.is_file():
        return None
    try:
        with Image.open(image_path) as raw:
            draft_size = max(max_width, max_height) * 2
            if raw.format == "JPEG":
                try:
                    raw.draft("RGB", (draft_size, draft_size))
                except Exception:
                    pass
            transposed = ImageOps.exif_transpose(raw)
            transposed.thumbnail((draft_size, draft_size), Image.Resampling.LANCZOS)
            rgb = transposed.convert("RGB")
            w, h = rgb.size
            data = rgb.tobytes("raw", "RGB")
            qimg = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(qimg)
            return pixmap.scaled(
                max_width,
                max_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
    except Exception as exc:
        logger.warning("Failed to load preview for %s: %s", image_path, exc)
        return None


def _make_card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setProperty("class", "Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 16)
    layout.setSpacing(10)
    if title:
        heading = QLabel(title)
        heading.setProperty("class", "CardTitle")
        layout.addWidget(heading)
    return card, layout


def _format_local_timestamp(iso_value: str | None) -> str:
    if not iso_value:
        return "Never"
    try:
        dt = datetime.fromisoformat(iso_value).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return iso_value


class MainWindow(QMainWindow):
    """SnapLink dark-mode desktop window with Overview, Devices, Photos, Settings, and Tray."""

    def __init__(
        self,
        *,
        settings: AppSettings,
        config_store: ConfigStore,
        storage_service: StorageService,
        coordinator: TransferCoordinator,
        server_manager: ReceiverServerManager,
        bridge: DesktopBridge,
        pairing_coordinator: PairingCoordinator | None = None,
        cert_manager: CertManager | None = None,
        clipboard_service: ClipboardService | None = None,
        clipboard_sync_service: ClipboardSyncService | None = None,
        usb_aoa_host: UsbAoaHost | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._config_store = config_store
        self._storage_service = storage_service
        self._coordinator = coordinator
        self._server_manager = server_manager
        self._bridge = bridge
        self._pairing_coordinator = pairing_coordinator
        self._cert_manager = cert_manager
        self._clipboard_service = clipboard_service or coordinator.clipboard_service
        self._usb_aoa_host = usb_aoa_host
        self._recent_session_transfers: list[TransferResult] = []
        self._outbound_recipient_checks: dict[str, QCheckBox] = {}
        self._outbound_service = OutboundShareService(
            coordinator,
            pairing_coordinator.device_store if pairing_coordinator is not None else None,
            on_offer_changed=bridge.emit_outbound_changed,
        )
        self._history_service = HistoryService(coordinator)
        self._clipboard_sync = clipboard_sync_service or ClipboardSyncService(
            clipboard_service=self._clipboard_service,
            device_store=pairing_coordinator.device_store if pairing_coordinator is not None else None,
            enabled=settings.clipboard_sync_enabled,
            direction=settings.clipboard_sync_direction,
            selected_device_id=settings.clipboard_sync_device_id,
        )
        self._shortcut_inputs: dict[str, QLineEdit] = {}
        self._shortcut_manager = ShortcutManager(
            self,
            {
                "open_restore": self.restore_from_tray,
                "show_history": lambda: (self.restore_from_tray(), self._select_page(2)),
                "copy_latest": self._shortcut_copy_latest,
                "send_selected": lambda: (self.restore_from_tray(), self._select_page(1)),
                "toggle_sync_pause": self._toggle_clipboard_sync_pause,
            },
        )

        self._quitting = False
        self._latest_photo_path: Path | None = None
        scheme = "https" if settings.use_https else "http"
        self._primary_url: str = f"{scheme}://127.0.0.1:{settings.port}/"
        self._endpoints: list[NetworkEndpoint] = []
        self._last_discovered_ips: tuple[str, ...] = ()
        self._pairing_expires_utc: datetime | None = None

        self.setWindowTitle(f"{APP_NAME} — Photo Receiver")
        self.resize(960, 650)
        self.setMinimumSize(800, 560)
        self.setStyleSheet(build_stylesheet())
        self.setWindowIcon(create_app_icon(running=False))

        self._build_ui()
        self._build_tray()

        self._bridge.server_state_changed.connect(
            self._on_server_state_changed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._bridge.transfer_completed.connect(
            self._on_transfer_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._bridge.pairing_requested.connect(
            self._on_pairing_requested,
            Qt.ConnectionType.QueuedConnection,
        )
        self._bridge.devices_changed.connect(
            self.refresh_devices_list,
            Qt.ConnectionType.QueuedConnection,
        )
        self._bridge.outbound_changed.connect(
            self._on_outbound_changed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._bridge.usb_state_changed.connect(
            self._on_usb_state_changed,
            Qt.ConnectionType.QueuedConnection,
        )

        self._qr_timer = QTimer(self)
        self._qr_timer.setInterval(1000)
        self._qr_timer.timeout.connect(self._update_qr_countdown)
        self._qr_timer.start()

        self._net_watch_timer = QTimer(self)
        self._net_watch_timer.setInterval(10000)
        self._net_watch_timer.timeout.connect(self._check_network_changes)
        self._net_watch_timer.start()

        self.refresh_network_info()
        self._last_discovered_ips = tuple(sorted(ep.ip_address for ep in self._endpoints))
        self.refresh_devices_list()
        self.refresh_transfers_list()
        self.refresh_history_list()
        self.regenerate_pairing_qr()
        self._apply_server_state_ui(self._server_manager.state, "Ready")
        self._sync_settings_form()
        self._apply_shortcuts_from_settings(show_warnings=False)

        sys_clip = QGuiApplication.clipboard()
        if sys_clip is not None:
            sys_clip.dataChanged.connect(self._on_system_clipboard_changed)

    @property
    def settings(self) -> AppSettings:
        return self._settings

    def _build_ui(self) -> None:
        root = QWidget(objectName="CentralRoot")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        sidebar = QFrame(objectName="Sidebar")
        sidebar.setFixedWidth(205)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(14, 18, 14, 16)
        side_layout.setSpacing(6)

        brand_title = QLabel(APP_NAME)
        brand_title.setStyleSheet("font-size: 18px; font-weight: 700;")
        brand_sub = QLabel(f"Protocol v{PROTOCOL_VERSION}")
        brand_sub.setProperty("class", "Muted")
        side_layout.addWidget(brand_title)
        side_layout.addWidget(brand_sub)
        side_layout.addSpacing(14)

        self._nav_buttons: list[QPushButton] = []
        self._stack = QStackedWidget()

        nav_items = [
            ("Overview", self._build_overview_page()),
            ("Transfers", self._build_transfers_page()),
            ("History", self._build_history_page()),
            ("Devices", self._build_devices_page()),
            ("Received Photos", self._build_photos_page()),
            ("Settings", self._build_settings_page()),
        ]
        for idx, (label, page) in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setProperty("class", "NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_page(i))
            side_layout.addWidget(btn)
            self._nav_buttons.append(btn)
            self._stack.addWidget(page)

        side_layout.addStretch(1)

        self._side_status_label = QLabel("Receiver: Stopped")
        self._side_status_label.setProperty("class", "Muted")
        self._side_toggle_btn = QPushButton("Start Receiver")
        self._side_toggle_btn.setProperty("class", "PrimaryBtn")
        self._side_toggle_btn.clicked.connect(self.toggle_receiver)
        side_layout.addWidget(self._side_status_label)
        side_layout.addWidget(self._side_toggle_btn)

        outer.addWidget(sidebar)
        outer.addWidget(self._stack, 1)
        self._select_page(0)

    def _select_page(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for idx, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", idx == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _build_overview_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        title = QLabel("Overview")
        title.setProperty("class", "SectionTitle")
        layout.addWidget(title)

        net_card, net_layout = _make_card("Receiver & Network")
        top_row = QHBoxLayout()
        self._overview_status_pill = QLabel("Stopped")
        self._overview_status_pill.setStyleSheet(
            f"padding: 4px 10px; border-radius: 10px; background: #252730; color: {ERROR}; font-weight: 600;"
        )
        self._overview_port_label = QLabel(f"Port: {self._settings.port}")
        self._overview_port_label.setProperty("class", "Mono")
        self._overview_paired_label = QLabel("Paired Devices: 0")
        self._overview_paired_label.setProperty("class", "Muted")

        refresh_btn = QPushButton("Refresh Interfaces")
        refresh_btn.setProperty("class", "SecondaryBtn")
        refresh_btn.clicked.connect(self._on_refresh_interfaces_clicked)

        top_row.addWidget(self._overview_status_pill)
        top_row.addSpacing(8)
        top_row.addWidget(self._overview_port_label)
        top_row.addSpacing(12)
        top_row.addWidget(self._overview_paired_label)
        top_row.addStretch(1)
        top_row.addWidget(refresh_btn)
        net_layout.addLayout(top_row)

        url_row = QHBoxLayout()
        url_caption = QLabel("Connection URL:")
        url_caption.setProperty("class", "Muted")
        self._overview_url_label = QLabel(self._primary_url)
        self._overview_url_label.setProperty("class", "Mono")
        self._overview_url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        copy_btn = QPushButton("Copy URL")
        copy_btn.setProperty("class", "SecondaryBtn")
        copy_btn.clicked.connect(self._copy_primary_url)
        url_row.addWidget(url_caption)
        url_row.addWidget(self._overview_url_label, 1)
        url_row.addWidget(copy_btn)
        net_layout.addLayout(url_row)

        self._overview_interfaces_label = QLabel("Discovering active interfaces...")
        self._overview_interfaces_label.setProperty("class", "Muted")
        self._overview_interfaces_label.setWordWrap(True)
        net_layout.addWidget(self._overview_interfaces_label)

        self._overview_usb_label = QLabel("Direct USB (AOA): Disabled")
        self._overview_usb_label.setProperty("class", "Muted")
        self._overview_usb_label.setWordWrap(True)
        net_layout.addWidget(self._overview_usb_label)

        quick_row = QHBoxLayout()
        quick_send_file_btn = QPushButton("Send File to Phone...")
        quick_send_file_btn.setProperty("class", "PrimaryBtn")
        quick_send_file_btn.clicked.connect(lambda: self._select_page(1))
        quick_history_btn = QPushButton("Open History & Re-Copy")
        quick_history_btn.setProperty("class", "SecondaryBtn")
        quick_history_btn.clicked.connect(lambda: self._select_page(2))
        quick_row.addWidget(quick_send_file_btn)
        quick_row.addWidget(quick_history_btn)
        quick_row.addStretch(1)
        net_layout.addLayout(quick_row)
        layout.addWidget(net_card)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(14)

        latest_card, latest_layout = _make_card("Latest Received Photograph")
        self._overview_thumb = QLabel("No photograph received yet")
        self._overview_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._overview_thumb.setMinimumHeight(180)
        self._overview_thumb.setStyleSheet("background-color: #252730; border-radius: 8px; color: #A1A1AA;")
        self._overview_latest_meta = QLabel("Waiting for incoming transfer...")
        self._overview_latest_meta.setProperty("class", "Muted")
        self._overview_latest_meta.setWordWrap(True)
        self._overview_pipeline_status = QLabel("Save: —   |   Clipboard: —   |   Duration: —")
        self._overview_pipeline_status.setProperty("class", "Mono")
        latest_layout.addWidget(self._overview_thumb, 1)
        latest_layout.addWidget(self._overview_latest_meta)
        latest_layout.addWidget(self._overview_pipeline_status)

        qr_card, qr_layout = _make_card("Pair New Phone (QR)")
        qr_card.setFixedWidth(265)
        self._qr_image_label = QLabel("QR unavailable")
        self._qr_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_image_label.setFixedSize(210, 210)
        self._qr_image_label.setStyleSheet("background-color: #FFFFFF; border-radius: 8px;")
        self._qr_status_label = QLabel("Scan with phone camera")
        self._qr_status_label.setProperty("class", "Muted")
        self._qr_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        qr_btn_row = QHBoxLayout()
        self._new_qr_btn = QPushButton("New QR")
        self._new_qr_btn.setProperty("class", "SecondaryBtn")
        self._new_qr_btn.clicked.connect(self.regenerate_pairing_qr)
        self._ca_help_btn = QPushButton("HTTPS Cert")
        self._ca_help_btn.setProperty("class", "SecondaryBtn")
        self._ca_help_btn.clicked.connect(self.show_https_setup_dialog)
        qr_btn_row.addWidget(self._new_qr_btn)
        qr_btn_row.addWidget(self._ca_help_btn)

        qr_layout.addWidget(self._qr_image_label, 0, Qt.AlignmentFlag.AlignCenter)
        qr_layout.addWidget(self._qr_status_label)
        qr_layout.addLayout(qr_btn_row)

        bottom_row.addWidget(latest_card, 1)
        bottom_row.addWidget(qr_card)
        layout.addLayout(bottom_row, 1)
        return page

    def _build_transfers_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        header_row = QHBoxLayout()
        title = QLabel("Transfers — Send to Phone & Outbox")
        title.setProperty("class", "SectionTitle")
        open_root_btn = QPushButton("Open Destination Root")
        open_root_btn.setProperty("class", "SecondaryBtn")
        open_root_btn.clicked.connect(self.open_destination_folder)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setProperty("class", "SecondaryBtn")
        refresh_btn.clicked.connect(self.refresh_transfers_list)
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(open_root_btn)
        header_row.addWidget(refresh_btn)
        layout.addLayout(header_row)

        send_card, send_layout = _make_card("Send to Paired Phone(s)")
        recip_row = QHBoxLayout()
        recip_lbl = QLabel("Recipients:")
        recip_lbl.setProperty("class", "Muted")
        recip_row.addWidget(recip_lbl)
        self._outbound_recipients_host = QWidget()
        self._outbound_recipients_layout = QHBoxLayout(self._outbound_recipients_host)
        self._outbound_recipients_layout.setContentsMargins(0, 0, 0, 0)
        self._outbound_recipients_layout.setSpacing(10)
        recip_row.addWidget(self._outbound_recipients_host, 1)
        send_layout.addLayout(recip_row)

        self._outbound_text_input = QPlainTextEdit()
        self._outbound_text_input.setPlaceholderText("Type or paste text, code, or a link to share to selected phone(s)...")
        self._outbound_text_input.setFixedHeight(68)
        send_layout.addWidget(self._outbound_text_input)

        action_row = QHBoxLayout()
        send_file_btn = QPushButton("Send File to Phone...")
        send_file_btn.setProperty("class", "PrimaryBtn")
        send_file_btn.clicked.connect(self._send_file_to_phones_prompt)
        send_text_btn = QPushButton("Send Text / Link to Phone")
        send_text_btn.setProperty("class", "SecondaryBtn")
        send_text_btn.clicked.connect(self._send_text_to_phones)
        self._outbound_feedback = QLabel("")
        self._outbound_feedback.setProperty("class", "Muted")
        action_row.addWidget(send_file_btn)
        action_row.addWidget(send_text_btn)
        action_row.addWidget(self._outbound_feedback, 1)
        send_layout.addLayout(action_row)
        layout.addWidget(send_card)

        queue_heading = QLabel("Outbound Delivery Queue")
        queue_heading.setProperty("class", "CardTitle")
        layout.addWidget(queue_heading)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._transfers_container = QWidget()
        self._transfers_layout = QVBoxLayout(self._transfers_container)
        self._transfers_layout.setContentsMargins(0, 0, 0, 0)
        self._transfers_layout.setSpacing(8)
        scroll.setWidget(self._transfers_container)
        layout.addWidget(scroll, 1)
        return page

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        header_row = QHBoxLayout()
        title = QLabel("Transfer History & Re-Copy")
        title.setProperty("class", "SectionTitle")
        clear_btn = QPushButton("Clear History Records...")
        clear_btn.setProperty("class", "SecondaryBtn")
        clear_btn.clicked.connect(self._clear_history_prompt)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setProperty("class", "SecondaryBtn")
        refresh_btn.clicked.connect(self.refresh_history_list)
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(clear_btn)
        header_row.addWidget(refresh_btn)
        layout.addLayout(header_row)

        filter_row = QHBoxLayout()
        self._history_search_input = QLineEdit()
        self._history_search_input.setPlaceholderText("Search filename, folder, transfer ID, or stored text...")
        self._history_search_input.textChanged.connect(lambda _t: self.refresh_history_list())

        self._history_dir_combo = QComboBox()
        self._history_dir_combo.addItem("All Directions", "")
        self._history_dir_combo.addItem("Phone → Windows", "inbound")
        self._history_dir_combo.addItem("Windows → Phone", "outbound")
        self._history_dir_combo.currentIndexChanged.connect(lambda _i: self.refresh_history_list())

        self._history_kind_combo = QComboBox()
        self._history_kind_combo.addItem("All Types", "")
        self._history_kind_combo.addItem("Images", "image")
        self._history_kind_combo.addItem("Files", "file")
        self._history_kind_combo.addItem("Text", "text")
        self._history_kind_combo.addItem("Links", "url")
        self._history_kind_combo.currentIndexChanged.connect(lambda _i: self.refresh_history_list())

        filter_row.addWidget(self._history_search_input, 1)
        filter_row.addWidget(self._history_dir_combo)
        filter_row.addWidget(self._history_kind_combo)
        layout.addLayout(filter_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._history_container = QWidget()
        self._history_layout = QVBoxLayout(self._history_container)
        self._history_layout.setContentsMargins(0, 0, 0, 0)
        self._history_layout.setSpacing(8)
        scroll.setWidget(self._history_container)
        layout.addWidget(scroll, 1)
        return page

    def _build_devices_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        header_row = QHBoxLayout()
        title = QLabel("Paired Devices")
        title.setProperty("class", "SectionTitle")
        refresh_devices_btn = QPushButton("Refresh")
        refresh_devices_btn.setProperty("class", "SecondaryBtn")
        refresh_devices_btn.clicked.connect(self.refresh_devices_list)
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(refresh_devices_btn)
        layout.addLayout(header_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._devices_container = QWidget()
        self._devices_layout = QVBoxLayout(self._devices_container)
        self._devices_layout.setContentsMargins(0, 0, 0, 0)
        self._devices_layout.setSpacing(10)
        scroll.setWidget(self._devices_container)
        layout.addWidget(scroll, 1)
        return page

    def _build_photos_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        title = QLabel("Received Photographs")
        title.setProperty("class", "SectionTitle")
        layout.addWidget(title)

        card, card_layout = _make_card("Latest Photograph")
        self._photo_page_preview = QLabel("No photograph received in this session yet.")
        self._photo_page_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._photo_page_preview.setMinimumHeight(280)
        self._photo_page_preview.setStyleSheet("background-color: #252730; border-radius: 8px; color: #A1A1AA;")
        card_layout.addWidget(self._photo_page_preview, 1)

        self._photo_page_details = QLabel("Filename: —   |   Size: —   |   Dimensions: —")
        self._photo_page_details.setProperty("class", "Mono")
        self._photo_page_details.setWordWrap(True)
        card_layout.addWidget(self._photo_page_details)

        btn_row = QHBoxLayout()
        self._open_folder_btn = QPushButton("Open Destination Folder")
        self._open_folder_btn.setProperty("class", "SecondaryBtn")
        self._open_folder_btn.clicked.connect(self.open_destination_folder)

        self._open_latest_btn = QPushButton("Open Latest Photograph")
        self._open_latest_btn.setProperty("class", "PrimaryBtn")
        self._open_latest_btn.setEnabled(False)
        self._open_latest_btn.clicked.connect(self.open_latest_photograph)

        btn_row.addWidget(self._open_folder_btn)
        btn_row.addWidget(self._open_latest_btn)
        btn_row.addStretch(1)
        card_layout.addLayout(btn_row)

        layout.addWidget(card, 1)
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        outer_layout = QVBoxLayout(page)
        outer_layout.setContentsMargins(24, 22, 24, 22)
        outer_layout.setSpacing(12)

        title = QLabel("Settings")
        title.setProperty("class", "SectionTitle")
        outer_layout.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(14)

        card, card_layout = _make_card("Receiver, Security & Storage Configuration")
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        folder_row = QHBoxLayout()
        self._dest_input = QLineEdit()
        browse_btn = QPushButton("Browse...")
        browse_btn.setProperty("class", "SecondaryBtn")
        browse_btn.clicked.connect(self._browse_destination)
        folder_row.addWidget(self._dest_input, 1)
        folder_row.addWidget(browse_btn)
        form.addRow("Destination folder:", folder_row)

        self._port_spin = QSpinBox()
        self._port_spin.setRange(1024, 65535)
        form.addRow("Listening port:", self._port_spin)

        self._iface_combo = QComboBox()
        form.addRow("Bind interface:", self._iface_combo)

        self._max_size_spin = QSpinBox()
        self._max_size_spin.setRange(1, 200)
        self._max_size_spin.setSuffix(" MB")
        form.addRow("Maximum image size:", self._max_size_spin)

        self._max_file_spin = QSpinBox()
        self._max_file_spin.setRange(1, 4096)
        self._max_file_spin.setSuffix(" MB")
        form.addRow("Maximum general file size:", self._max_file_spin)

        self._history_retention_spin = QSpinBox()
        self._history_retention_spin.setRange(0, 3650)
        self._history_retention_spin.setSuffix(" days (0 = forever)")
        form.addRow("History retention:", self._history_retention_spin)

        self._folder_mode_combo = QComboBox()
        self._folder_mode_combo.addItem("Flat (v1 compatible)", "flat")
        self._folder_mode_combo.addItem("By Date (YYYY-MM-DD)", "by_date")
        self._folder_mode_combo.addItem("By File Type", "by_type")
        self._folder_mode_combo.addItem("By Device Name", "by_device")
        self._folder_mode_combo.addItem("By Date / File Type", "by_date_type")
        self._folder_mode_combo.addItem("By Device / Date", "by_device_date")
        form.addRow("Smart folder organization:", self._folder_mode_combo)

        self._suspicious_policy_combo = QComboBox()
        self._suspicious_policy_combo.addItem("Save with security warning", "warn")
        self._suspicious_policy_combo.addItem("Block executable/script files", "deny")
        form.addRow("Executable / script policy:", self._suspicious_policy_combo)

        self._https_chk = QCheckBox("Use trusted local HTTPS (required for live mobile camera)")
        self._enabled_chk = QCheckBox("Enable receiver automatically on launch")
        self._notify_chk = QCheckBox("Show desktop notifications when transfers arrive")
        self._tray_chk = QCheckBox("Minimize / close window to system tray")
        self._autostart_chk = QCheckBox("Launch SnapLink when Windows signs in")
        self._auto_text_clip_chk = QCheckBox("Automatically copy incoming text/links to clipboard")
        self._save_text_history_chk = QCheckBox("Save text/link content in history (off = metadata only)")

        form.addRow("Security:", self._https_chk)
        form.addRow("", self._enabled_chk)
        form.addRow("", self._notify_chk)
        form.addRow("", self._tray_chk)
        form.addRow("", self._autostart_chk)
        form.addRow("", self._auto_text_clip_chk)
        form.addRow("", self._save_text_history_chk)
        card_layout.addLayout(form)

        actions_row = QHBoxLayout()
        save_btn = QPushButton("Save & Apply Settings")
        save_btn.setProperty("class", "PrimaryBtn")
        save_btn.clicked.connect(self._save_and_apply_settings)

        export_ca_btn = QPushButton("Export CA Certificate...")
        export_ca_btn.setProperty("class", "SecondaryBtn")
        export_ca_btn.setEnabled(self._cert_manager is not None)
        export_ca_btn.clicked.connect(self.export_ca_certificate)

        reset_sc_btn = QPushButton("Reset Shortcuts")
        reset_sc_btn.setProperty("class", "SecondaryBtn")
        reset_sc_btn.clicked.connect(self._reset_shortcuts_defaults)

        self._settings_feedback = QLabel("")
        self._settings_feedback.setProperty("class", "Muted")
        actions_row.addWidget(save_btn)
        actions_row.addWidget(export_ca_btn)
        actions_row.addWidget(reset_sc_btn)
        actions_row.addWidget(self._settings_feedback, 1)
        card_layout.addLayout(actions_row)

        sync_card, sync_layout = _make_card("Opt-In Clipboard Sync (Selected Phone Only, Off by Default)")
        sync_form = QFormLayout()
        sync_form.setSpacing(8)
        self._clip_sync_chk = QCheckBox("Enable clipboard synchronization with selected paired device")
        self._clip_sync_device_combo = QComboBox()
        self._clip_sync_dir_combo = QComboBox()
        self._clip_sync_dir_combo.addItem("Bidirectional (PC ↔ Phone)", "both")
        self._clip_sync_dir_combo.addItem("Windows → Phone only", "pc_to_phone")
        self._clip_sync_dir_combo.addItem("Phone → Windows only", "phone_to_pc")
        self._clip_sync_pause_btn = QPushButton("Pause Sync")
        self._clip_sync_pause_btn.setProperty("class", "SecondaryBtn")
        self._clip_sync_pause_btn.clicked.connect(self._toggle_clipboard_sync_pause)

        sync_form.addRow("", self._clip_sync_chk)
        sync_form.addRow("Target phone:", self._clip_sync_device_combo)
        sync_form.addRow("Sync direction:", self._clip_sync_dir_combo)
        sync_form.addRow("Live state:", self._clip_sync_pause_btn)
        sync_layout.addLayout(sync_form)

        usb_card, usb_layout = _make_card("Direct USB (AOA 2.0, No TCP/IP — Requires UsbDk or WinUSB)")
        usb_form = QFormLayout()
        usb_form.setSpacing(8)
        self._direct_usb_chk = QCheckBox("Enable Direct USB AOA host listener (isolated from Wi-Fi/HTTPS)")
        self._direct_usb_backend_combo = QComboBox()
        self._direct_usb_backend_combo.addItem("Auto (UsbDk if installed, else WinUSB)", "auto")
        self._direct_usb_backend_combo.addItem("WinUSB / libusb1", "winusb")
        self._direct_usb_backend_combo.addItem("UsbDk (when installed)", "usbdk")
        self._direct_usb_status_label = QLabel("Status: Disabled")
        self._direct_usb_status_label.setProperty("class", "Mono")
        self._direct_usb_status_label.setWordWrap(True)
        self._direct_usb_diag_label = QLabel("")
        self._direct_usb_diag_label.setProperty("class", "Muted")
        self._direct_usb_diag_label.setWordWrap(True)
        usb_btn_row = QHBoxLayout()
        usb_probe_btn = QPushButton("Re-Probe USB (Read-Only)")
        usb_probe_btn.setProperty("class", "SecondaryBtn")
        usb_probe_btn.clicked.connect(self._probe_direct_usb_ui)
        usb_btn_row.addWidget(usb_probe_btn)
        usb_btn_row.addStretch(1)
        usb_form.addRow("", self._direct_usb_chk)
        usb_form.addRow("USB backend:", self._direct_usb_backend_combo)
        usb_form.addRow("Live state:", self._direct_usb_status_label)
        usb_form.addRow("Diagnostics:", self._direct_usb_diag_label)
        usb_layout.addLayout(usb_form)
        usb_layout.addLayout(usb_btn_row)

        sc_card, sc_layout = _make_card("Keyboard Shortcuts (App-Scoped & Optional Global Hotkeys)")
        sc_form = QFormLayout()
        sc_form.setSpacing(8)
        self._global_hotkeys_chk = QCheckBox("Register system-wide Windows hotkeys (never overrides Ctrl+C / Ctrl+V)")
        sc_form.addRow("Global hotkeys:", self._global_hotkeys_chk)
        for action_key, label_text in SHORTCUT_LABELS.items():
            inp = QLineEdit()
            inp.setPlaceholderText("e.g. Ctrl+Shift+S (leave empty to disable)")
            self._shortcut_inputs[action_key] = inp
            sc_form.addRow(f"{label_text}:", inp)
        sc_layout.addLayout(sc_form)

        layout.addWidget(card)
        layout.addWidget(sync_card)
        layout.addWidget(usb_card)
        layout.addWidget(sc_card)
        layout.addStretch(1)
        scroll.setWidget(inner)
        outer_layout.addWidget(scroll, 1)
        return page

    def _build_tray(self) -> None:
        self._tray_icon = QSystemTrayIcon(create_app_icon(running=False), self)
        self._tray_icon.setToolTip(f"{APP_NAME} — Stopped")

        menu = QMenu(self)
        self._tray_status_action = QAction("Receiver: Stopped", menu)
        self._tray_status_action.setEnabled(False)
        menu.addAction(self._tray_status_action)
        menu.addSeparator()

        restore_action = QAction("Open SnapLink", menu)
        restore_action.triggered.connect(self.restore_from_tray)
        menu.addAction(restore_action)

        self._tray_toggle_action = QAction("Start Receiver", menu)
        self._tray_toggle_action.triggered.connect(self.toggle_receiver)
        menu.addAction(self._tray_toggle_action)

        folder_action = QAction("Open Received Folder", menu)
        folder_action.triggered.connect(self.open_destination_folder)
        menu.addAction(folder_action)

        menu.addSeparator()
        exit_action = QAction("Exit", menu)
        exit_action.triggered.connect(self.quit_application)
        menu.addAction(exit_action)

        self._tray_icon.setContextMenu(menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_icon.show()

        self._notifier = TrayNotifier(self._tray_icon, enabled=self._settings.notifications_enabled)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _resolve_ssl_kwargs(self) -> dict[str, str | None]:
        if not self._settings.use_https or self._cert_manager is None:
            return {"ssl_certfile": None, "ssl_keyfile": None}
        ips = [ep.ip_address for ep in discover_local_endpoints()]
        bundle = self._cert_manager.ensure_server_cert(ip_addresses=ips)
        return {
            "ssl_certfile": str(bundle.server_cert_path),
            "ssl_keyfile": str(bundle.server_key_path),
        }

    def toggle_receiver(self) -> None:
        if self._server_manager.is_running:
            self._server_manager.stop()
        else:
            ssl_kwargs = self._resolve_ssl_kwargs()
            ok, msg = self._server_manager.start(
                self._settings.bind_interface,
                self._settings.port,
                **ssl_kwargs,
            )
            if not ok:
                QMessageBox.warning(self, APP_NAME, msg)

    def _on_refresh_interfaces_clicked(self) -> None:
        self.refresh_network_info()
        self.regenerate_pairing_qr()

    def _check_network_changes(self) -> None:
        current_endpoints = discover_local_endpoints()
        current_ips = tuple(sorted(ep.ip_address for ep in current_endpoints))
        if current_ips == self._last_discovered_ips:
            return
        self._last_discovered_ips = current_ips
        self.refresh_network_info()
        self.regenerate_pairing_qr()
        if self._server_manager.is_running and self._settings.use_https and self._cert_manager is not None:
            ssl_kwargs = self._resolve_ssl_kwargs()
            self._server_manager.restart(
                self._settings.bind_interface,
                self._settings.port,
                **ssl_kwargs,
            )

    def refresh_network_info(self) -> None:
        self._endpoints = discover_local_endpoints()
        port = self._settings.port
        scheme = "https" if (self._settings.use_https and self._cert_manager is not None) else "http"

        if self._settings.bind_interface != "0.0.0.0":
            self._primary_url = f"{scheme}://{self._settings.bind_interface}:{port}/"
        elif self._endpoints:
            self._primary_url = f"{self._endpoints[0].url(port, scheme=scheme)}/"
        else:
            self._primary_url = f"{scheme}://127.0.0.1:{port}/"

        self._overview_port_label.setText(f"Port: {port} ({scheme.upper()})")
        self._overview_url_label.setText(self._primary_url)

        if self._endpoints:
            lines = [f"[{ep.category}] {ep.interface_name}: {ep.url(port, scheme=scheme)}/" for ep in self._endpoints]
            self._overview_interfaces_label.setText("Active interfaces:\n" + "\n".join(lines))
        else:
            self._overview_interfaces_label.setText(
                "No active non-virtual IPv4 interfaces detected. Using localhost only."
            )

        current_bind = self._settings.bind_interface
        self._iface_combo.blockSignals(True)
        self._iface_combo.clear()
        self._iface_combo.addItem("All active interfaces (0.0.0.0)", "0.0.0.0")
        for ep in self._endpoints:
            self._iface_combo.addItem(f"{ep.interface_name} ({ep.ip_address})", ep.ip_address)
        idx = self._iface_combo.findData(current_bind)
        if idx >= 0:
            self._iface_combo.setCurrentIndex(idx)
        self._iface_combo.blockSignals(False)

    def regenerate_pairing_qr(self) -> None:
        if self._pairing_coordinator is None:
            self._qr_image_label.setText("Pairing disabled")
            self._qr_status_label.setText("No pairing store configured")
            return

        info, pairing_url, png_bytes = self._pairing_coordinator.issue_pairing_session(self._primary_url)
        self._pairing_expires_utc = info.expires_at_utc

        qimg = QImage.fromData(png_bytes, "PNG")
        pixmap = QPixmap.fromImage(qimg).scaled(
            200,
            200,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._qr_image_label.setPixmap(pixmap)
        self._qr_image_label.setToolTip(pairing_url)
        self._update_qr_countdown()

    def _update_qr_countdown(self) -> None:
        if self._pairing_expires_utc is None or self._pairing_coordinator is None:
            return
        remaining = int((self._pairing_expires_utc - datetime.now(timezone.utc)).total_seconds())
        if remaining <= 0:
            self._qr_status_label.setText("QR expired — click New QR")
        else:
            mins, secs = divmod(remaining, 60)
            self._qr_status_label.setText(f"Scan with phone ({mins}:{secs:02d} left)")

    def refresh_devices_list(self) -> None:
        while self._devices_layout.count():
            item = self._devices_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if self._pairing_coordinator is None:
            self._overview_paired_label.setText("Paired Devices: 0")
            empty = QLabel("Device pairing store is not configured.")
            empty.setProperty("class", "Muted")
            self._devices_layout.addWidget(empty)
            self._devices_layout.addStretch(1)
            return

        store = self._pairing_coordinator.device_store
        devices = store.list_devices(include_revoked=True)
        active_count = store.active_device_count()
        self._overview_paired_label.setText(f"Paired Devices: {active_count}")

        if not devices:
            card, card_layout = _make_card("No Paired Devices Yet")
            note = QLabel(
                "Scan the QR code on the Overview page with your Android phone to pair it.\n"
                "Once paired and approved here, your phone can transfer photos without further prompts."
            )
            note.setProperty("class", "Muted")
            note.setWordWrap(True)
            card_layout.addWidget(note)
            self._devices_layout.addWidget(card)
            self._devices_layout.addStretch(1)
            return

        for dev in devices:
            self._devices_layout.addWidget(self._build_device_card(dev))
        self._devices_layout.addStretch(1)
        self._refresh_outbound_recipients(devices)

    def _refresh_outbound_recipients(self, devices: list[DeviceRecord]) -> None:
        previously_checked = {
            did for did, chk in self._outbound_recipient_checks.items() if chk.isChecked()
        }
        while self._outbound_recipients_layout.count():
            item = self._outbound_recipients_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._outbound_recipient_checks.clear()

        active = [d for d in devices if not d.is_revoked]
        if not active:
            lbl = QLabel("No active paired phones available.")
            lbl.setProperty("class", "Muted")
            self._outbound_recipients_layout.addWidget(lbl)
            self._outbound_recipients_layout.addStretch(1)
            return

        for idx, dev in enumerate(active):
            chk = QCheckBox(dev.name)
            if dev.device_id in previously_checked or (not previously_checked and idx == 0 and len(active) == 1):
                chk.setChecked(True)
            self._outbound_recipients_layout.addWidget(chk)
            self._outbound_recipient_checks[dev.device_id] = chk
        self._outbound_recipients_layout.addStretch(1)

        if hasattr(self, "_clip_sync_device_combo"):
            cur_dev = self._settings.clipboard_sync_device_id
            self._clip_sync_device_combo.blockSignals(True)
            self._clip_sync_device_combo.clear()
            self._clip_sync_device_combo.addItem("(None selected)", "")
            for dev in active:
                self._clip_sync_device_combo.addItem(dev.name, dev.device_id)
            idx = self._clip_sync_device_combo.findData(cur_dev)
            if idx >= 0:
                self._clip_sync_device_combo.setCurrentIndex(idx)
            self._clip_sync_device_combo.blockSignals(False)

    def _build_device_card(self, dev: DeviceRecord) -> QFrame:
        card, card_layout = _make_card()
        top = QHBoxLayout()

        name_label = QLabel(dev.name)
        name_label.setStyleSheet("font-size: 14px; font-weight: 600;")

        activity = dev.activity_label()
        badge_color = ERROR if dev.is_revoked else (SUCCESS if activity == "Recently active" else TEXT_SECONDARY)
        status_label = QLabel(activity)
        status_label.setStyleSheet(
            f"padding: 3px 9px; border-radius: 8px; background: #252730; color: {badge_color}; font-weight: 600;"
        )

        top.addWidget(name_label)
        top.addSpacing(8)
        top.addWidget(status_label)
        top.addStretch(1)

        rename_btn = QPushButton("Rename")
        rename_btn.setProperty("class", "SecondaryBtn")
        rename_btn.clicked.connect(lambda _c=False, d=dev: self._rename_device_prompt(d))
        top.addWidget(rename_btn)

        if not dev.is_revoked:
            revoke_btn = QPushButton("Revoke")
            revoke_btn.setProperty("class", "SecondaryBtn")
            revoke_btn.setStyleSheet(f"color: {ERROR};")
            revoke_btn.clicked.connect(lambda _c=False, d=dev: self._revoke_device_prompt(d))
            top.addWidget(revoke_btn)
        else:
            remove_btn = QPushButton("Remove")
            remove_btn.setProperty("class", "SecondaryBtn")
            remove_btn.clicked.connect(lambda _c=False, d=dev: self._remove_device(d))
            top.addWidget(remove_btn)

        meta = QLabel(
            f"ID: {dev.device_id[:12]}...   |   "
            f"Paired: {_format_local_timestamp(dev.paired_at)}   |   "
            f"Last seen: {_format_local_timestamp(dev.last_seen_at)}"
            + (f" ({dev.last_seen_ip})" if dev.last_seen_ip else "")
        )
        meta.setProperty("class", "Muted")
        meta.setWordWrap(True)

        card_layout.addLayout(top)
        card_layout.addWidget(meta)
        return card

    def _rename_device_prompt(self, dev: DeviceRecord) -> None:
        if self._pairing_coordinator is None:
            return
        new_name, ok = QInputDialog.getText(
            self,
            "Rename Device",
            "Device name:",
            text=dev.name,
        )
        if ok and new_name.strip():
            self._pairing_coordinator.device_store.rename_device(dev.device_id, new_name.strip())
            self.refresh_devices_list()

    def _revoke_device_prompt(self, dev: DeviceRecord) -> None:
        if self._pairing_coordinator is None:
            return
        answer = QMessageBox.question(
            self,
            "Revoke Device",
            f"Revoke '{dev.name}'? It will no longer be able to upload photographs until re-paired.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._pairing_coordinator.device_store.revoke_device(dev.device_id)
            self._clipboard_sync.revoke_device(dev.device_id)
            if self._settings.clipboard_sync_device_id == dev.device_id:
                self._settings.clipboard_sync_enabled = False
                self._settings.clipboard_sync_device_id = ""
                self._config_store.save(self._settings)
                self._sync_settings_form()
            self.refresh_devices_list()

    def _remove_device(self, dev: DeviceRecord) -> None:
        if self._pairing_coordinator is None:
            return
        self._pairing_coordinator.device_store.remove_device(dev.device_id)
        self.refresh_devices_list()

    def _on_pairing_requested(self, device_name: str, client_ip: str, pending: object) -> None:
        if not isinstance(pending, PendingPairingApproval):
            return
        self.restore_from_tray()
        answer = QMessageBox.question(
            self,
            "Approve Device Pairing",
            f"A mobile device wants to pair with {APP_NAME}:\n\n"
            f"Device Name: {device_name}\n"
            f"IP Address: {client_ip}\n\n"
            "Allow this device to upload photographs to your clipboard?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        approved = answer == QMessageBox.StandardButton.Yes
        pending.resolve(approved)
        if approved:
            self.refresh_devices_list()
            self.regenerate_pairing_qr()

    def export_ca_certificate(self) -> None:
        if self._cert_manager is None:
            return
        default_file = str(Path.home() / "Downloads" / "SnapLink-CA.crt")
        dest_str, _filter = QFileDialog.getSaveFileName(
            self,
            "Export SnapLink Local CA Certificate",
            default_file,
            "Certificate Files (*.crt *.pem)",
        )
        if dest_str:
            self._cert_manager.export_ca_cert(Path(dest_str))
            QMessageBox.information(
                self,
                APP_NAME,
                f"Saved CA certificate to:\n{dest_str}\n\n"
                "Transfer this public .crt file to your Android phone and install it under:\n"
                "Settings → Security → Encryption & credentials → Install a certificate → CA certificate.",
            )

    def show_https_setup_dialog(self) -> None:
        fingerprint = ""
        if self._cert_manager is not None:
            bundle = self._cert_manager.ensure_server_cert(
                ip_addresses=[ep.ip_address for ep in self._endpoints]
            )
            fingerprint = f"\n\nCA SHA-256 Fingerprint:\n{bundle.ca_fingerprint_sha256}"
        QMessageBox.information(
            self,
            "Trusted Local HTTPS for Android Camera",
            "Live mobile browser camera access (getUserMedia) requires a trusted HTTPS origin.\n\n"
            "1. Click 'Export CA Certificate...' in Settings (or visit /ca.crt on your phone).\n"
            "2. On Android: Settings → Security → Encryption & credentials → Install a certificate → CA certificate.\n"
            "3. Select SnapLink-CA.crt.\n\n"
            "Once installed, your phone trusts SnapLink's local HTTPS certificates across Wi-Fi, Hotspot, and USB tethering."
            f"{fingerprint}",
        )

    def _copy_primary_url(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._primary_url)

    def _browse_destination(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Destination Folder",
            self._dest_input.text() or str(self._settings.destination_path),
        )
        if chosen:
            self._dest_input.setText(chosen)

    def _sync_settings_form(self) -> None:
        self._dest_input.setText(self._settings.destination_folder)
        self._port_spin.setValue(self._settings.port)
        self._max_size_spin.setValue(self._settings.max_upload_mb)
        self._max_file_spin.setValue(self._settings.max_file_mb)
        self._history_retention_spin.setValue(self._settings.history_retention_days)
        self._https_chk.setChecked(self._settings.use_https)
        self._enabled_chk.setChecked(self._settings.receiver_enabled)
        self._notify_chk.setChecked(self._settings.notifications_enabled)
        self._tray_chk.setChecked(self._settings.minimize_to_tray)
        self._autostart_chk.setChecked(self._settings.launch_at_login)
        self._auto_text_clip_chk.setChecked(self._settings.auto_copy_received_text)
        self._save_text_history_chk.setChecked(self._settings.save_text_history_content)
        idx = self._iface_combo.findData(self._settings.bind_interface)
        if idx >= 0:
            self._iface_combo.setCurrentIndex(idx)
        f_idx = self._folder_mode_combo.findData(self._settings.smart_folder_mode)
        if f_idx >= 0:
            self._folder_mode_combo.setCurrentIndex(f_idx)
        p_idx = self._suspicious_policy_combo.findData(self._settings.suspicious_file_policy)
        if p_idx >= 0:
            self._suspicious_policy_combo.setCurrentIndex(p_idx)
        self._clip_sync_chk.setChecked(self._settings.clipboard_sync_enabled)
        d_idx = self._clip_sync_dir_combo.findData(self._settings.clipboard_sync_direction)
        if d_idx >= 0:
            self._clip_sync_dir_combo.setCurrentIndex(d_idx)
        cdev_idx = self._clip_sync_device_combo.findData(self._settings.clipboard_sync_device_id)
        if cdev_idx >= 0:
            self._clip_sync_device_combo.setCurrentIndex(cdev_idx)
        self._direct_usb_chk.setChecked(self._settings.direct_usb_enabled)
        ub_idx = self._direct_usb_backend_combo.findData(self._settings.direct_usb_backend)
        if ub_idx >= 0:
            self._direct_usb_backend_combo.setCurrentIndex(ub_idx)
        self._global_hotkeys_chk.setChecked(self._settings.global_hotkeys_enabled)
        for key, inp in self._shortcut_inputs.items():
            inp.setText(self._settings.shortcuts.get(key, DEFAULT_SHORTCUTS.get(key, "")))
        self._clip_sync_pause_btn.setText("Resume Sync" if self._clipboard_sync.paused else "Pause Sync")

    def _save_and_apply_settings(self) -> None:
        folder_text = self._dest_input.text().strip()
        if not folder_text:
            self._settings_feedback.setText("Destination folder cannot be empty.")
            return

        dest_path = Path(folder_text).expanduser()
        try:
            dest_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._settings_feedback.setText(f"Cannot access folder: {exc}")
            return

        old_host = self._settings.bind_interface
        old_port = self._settings.port
        old_https = self._settings.use_https
        old_autostart = self._settings.launch_at_login

        from windows.app.ui.shortcuts import validate_shortcut_map

        raw_shortcuts = {k: inp.text() for k, inp in self._shortcut_inputs.items()}
        try:
            validated_shortcuts = validate_shortcut_map(raw_shortcuts)
        except ValueError as exc:
            self._settings_feedback.setText(str(exc))
            QMessageBox.warning(self, APP_NAME, str(exc))
            return

        new_settings = AppSettings(
            destination_folder=str(dest_path),
            port=self._port_spin.value(),
            bind_interface=str(self._iface_combo.currentData() or "0.0.0.0"),
            receiver_enabled=self._enabled_chk.isChecked(),
            notifications_enabled=self._notify_chk.isChecked(),
            minimize_to_tray=self._tray_chk.isChecked(),
            launch_at_login=self._autostart_chk.isChecked(),
            max_upload_mb=self._max_size_spin.value(),
            use_https=self._https_chk.isChecked(),
            max_file_mb=self._max_file_spin.value(),
            max_batch_items=self._settings.max_batch_items,
            max_batch_mb=self._settings.max_batch_mb,
            smart_folder_mode=str(self._folder_mode_combo.currentData() or "flat"),
            smart_folder_date_format=self._settings.smart_folder_date_format,
            suspicious_file_policy=str(self._suspicious_policy_combo.currentData() or "warn"),
            save_text_history_content=self._save_text_history_chk.isChecked(),
            auto_copy_received_text=self._auto_text_clip_chk.isChecked(),
            history_retention_days=self._history_retention_spin.value(),
            clipboard_sync_enabled=self._clip_sync_chk.isChecked(),
            clipboard_sync_direction=str(self._clip_sync_dir_combo.currentData() or "both"),
            clipboard_sync_device_id=str(self._clip_sync_device_combo.currentData() or ""),
            clipboard_sync_images=self._settings.clipboard_sync_images,
            direct_usb_enabled=self._direct_usb_chk.isChecked(),
            direct_usb_backend=str(self._direct_usb_backend_combo.currentData() or "auto"),
            global_hotkeys_enabled=self._global_hotkeys_chk.isChecked(),
            shortcuts=validated_shortcuts,
        )

        self._config_store.save(new_settings)
        self._settings = new_settings
        self._clipboard_sync.configure(
            enabled=new_settings.clipboard_sync_enabled,
            direction=new_settings.clipboard_sync_direction,
            selected_device_id=new_settings.clipboard_sync_device_id,
        )
        self._apply_shortcuts_from_settings(show_warnings=True)
        self._history_service.apply_retention(new_settings.history_retention_days)
        self._storage_service.set_destination_dir(new_settings.destination_path)
        self._coordinator.max_upload_bytes = new_settings.max_upload_bytes
        self._coordinator.max_file_bytes = new_settings.max_file_bytes
        self._coordinator.smart_folder_mode = new_settings.smart_folder_mode
        self._coordinator.suspicious_file_policy = new_settings.suspicious_file_policy
        self._coordinator.save_text_history_content = new_settings.save_text_history_content
        self._coordinator.auto_copy_received_text = new_settings.auto_copy_received_text
        self._notifier.enabled = new_settings.notifications_enabled

        if new_settings.launch_at_login != old_autostart:
            set_launch_at_login(new_settings.launch_at_login)

        self._apply_direct_usb_settings(new_settings)
        self.refresh_network_info()
        self.regenerate_pairing_qr()

        if self._server_manager.is_running and (
            old_host != new_settings.bind_interface
            or old_port != new_settings.port
            or old_https != new_settings.use_https
        ):
            ssl_kwargs = self._resolve_ssl_kwargs()
            ok, msg = self._server_manager.restart(
                new_settings.bind_interface,
                new_settings.port,
                **ssl_kwargs,
            )
            self._settings_feedback.setText(f"Settings saved. {msg}" if ok else f"Saved, but restart failed: {msg}")
        else:
            self._settings_feedback.setText("Settings saved and applied.")

    def _on_server_state_changed(self, state: str, message: str) -> None:
        self._apply_server_state_ui(state, message)

    def _apply_server_state_ui(self, state: str, message: str) -> None:
        running = state == "running"
        color = SUCCESS if running else (WARNING if state == "starting" else ERROR)
        label = "Running" if running else ("Starting" if state == "starting" else ("Error" if state == "error" else "Stopped"))

        self._overview_status_pill.setText(label)
        self._overview_status_pill.setStyleSheet(
            f"padding: 4px 10px; border-radius: 10px; background: #252730; color: {color}; font-weight: 600;"
        )
        self._overview_status_pill.setToolTip(message)
        self._side_status_label.setText(f"Receiver: {label}")
        self._side_toggle_btn.setText("Stop Receiver" if running else "Start Receiver")

        icon = create_app_icon(running=running)
        self.setWindowIcon(icon)
        self._tray_icon.setIcon(icon)
        self._tray_icon.setToolTip(f"{APP_NAME} — {label} ({message})")
        self._tray_status_action.setText(f"Receiver: {label}")
        self._tray_toggle_action.setText("Stop Receiver" if running else "Start Receiver")

    def _on_transfer_completed(self, result: object) -> None:
        if not isinstance(result, TransferResult):
            return

        self._recent_session_transfers.insert(0, result)
        del self._recent_session_transfers[40:]

        if result.kind == TRANSFER_KIND_IMAGE and result.saved_path:
            photo_path = Path(result.saved_path)
            self._latest_photo_path = photo_path
            self._open_latest_btn.setEnabled(photo_path.is_file())

            thumb = load_exif_pixmap(photo_path, 320, 190)
            if thumb is not None:
                self._overview_thumb.setPixmap(thumb)
                self._overview_thumb.setText("")

            large = load_exif_pixmap(photo_path, 520, 320)
            if large is not None:
                self._photo_page_preview.setPixmap(large)
                self._photo_page_preview.setText("")

            size_str = f"{(result.file_size or 0) / 1024:.1f} KB" if result.file_size else "—"
            dims_str = (
                f"{result.image_width} × {result.image_height}"
                if result.image_width and result.image_height
                else "—"
            )
            self._overview_latest_meta.setText(
                f"{result.saved_filename or '—'}  ({size_str}, {dims_str})"
            )
            self._photo_page_details.setText(
                f"Filename: {result.saved_filename or '—'}   |   "
                f"Size: {size_str}   |   Dimensions: {dims_str}"
            )
        elif result.kind in {TRANSFER_KIND_TEXT, TRANSFER_KIND_URL}:
            label = "Link" if result.kind == TRANSFER_KIND_URL else "UTF-8 Text"
            self._overview_latest_meta.setText(
                f"{label} ({result.file_size or 0} bytes)"
            )
        elif result.kind == TRANSFER_KIND_PDF:
            size_str = f"{(result.file_size or 0) / 1024:.1f} KB" if result.file_size else "—"
            self._overview_latest_meta.setText(
                f"PDF: {result.saved_filename or '—'}  ({size_str})"
            )
        elif result.kind == TRANSFER_KIND_FILE:
            warn = "  [Warning: executable/script]" if result.warning_code else ""
            size_str = f"{(result.file_size or 0) / 1024:.1f} KB" if result.file_size else "—"
            self._overview_latest_meta.setText(
                f"File: {result.saved_filename or '—'}  ({size_str}){warn}"
            )

        self._overview_pipeline_status.setText(
            f"Save: {result.file_save_status}   |   "
            f"Clipboard: {result.clipboard_status}   |   "
            f"Server: {result.server_timing_ms.total_ms:.1f} ms"
        )

        self._notifier.notify_transfer(result)
        self.refresh_devices_list()
        self.refresh_transfers_list()
        self.refresh_history_list()

    def _on_outbound_changed(self) -> None:
        self.refresh_transfers_list()
        self.refresh_history_list()

    def _selected_outbound_recipient_ids(self) -> list[str]:
        return [did for did, chk in self._outbound_recipient_checks.items() if chk.isChecked()]

    def _send_file_to_phones_prompt(self) -> None:
        recipients = self._selected_outbound_recipient_ids()
        if not recipients:
            self._outbound_feedback.setText("Select at least one paired phone recipient first.")
            return
        file_str, _ = QFileDialog.getOpenFileName(
            self,
            "Select File to Send to Phone(s)",
            str(Path.home()),
            "All Files (*.*)",
        )
        if not file_str:
            return
        try:
            offers = self._outbound_service.create_file_offers(Path(file_str), recipients)
            self._outbound_feedback.setText(f"Queued '{Path(file_str).name}' for {len(offers)} phone(s).")
            self.refresh_transfers_list()
            self.refresh_history_list()
        except OutboundShareError as exc:
            QMessageBox.warning(self, APP_NAME, exc.message)

    def _send_text_to_phones(self) -> None:
        recipients = self._selected_outbound_recipient_ids()
        if not recipients:
            self._outbound_feedback.setText("Select at least one paired phone recipient first.")
            return
        text = self._outbound_text_input.toPlainText()
        if not text.strip():
            self._outbound_feedback.setText("Enter text or a URL to send.")
            return
        try:
            offers = self._outbound_service.create_text_offers(text, recipients)
            self._outbound_text_input.clear()
            self._outbound_feedback.setText(f"Sent text offer to {len(offers)} phone(s).")
            self.refresh_transfers_list()
            self.refresh_history_list()
        except OutboundShareError as exc:
            QMessageBox.warning(self, APP_NAME, exc.message)

    def _cancel_outbound_offer(self, offer_id: str) -> None:
        self._outbound_service.cancel_offer(offer_id)
        self.refresh_transfers_list()
        self.refresh_history_list()

    def refresh_transfers_list(self) -> None:
        while self._transfers_layout.count():
            item = self._transfers_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        device_names: dict[str, str] = {}
        if self._pairing_coordinator is not None:
            for d in self._pairing_coordinator.device_store.list_devices(include_revoked=True):
                device_names[d.device_id] = d.name

        offers = []
        if self._coordinator.transfer_registry is not None:
            offers = self._coordinator.transfer_registry.list_recent_outbound_offers(limit=40)

        if not offers:
            card, card_layout = _make_card("No Outbound Offers Yet")
            note = QLabel("Files and text sent from Windows to your paired phones appear here with live delivery state.")
            note.setProperty("class", "Muted")
            card_layout.addWidget(note)
            self._transfers_layout.addWidget(card)
            self._transfers_layout.addStretch(1)
            return

        for offer in offers:
            card, card_layout = _make_card()
            top = QHBoxLayout()
            kind_badge = QLabel(offer.kind.upper())
            kind_badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 6px; background: #252730; font-weight: 600;"
            )
            title_lbl = QLabel(offer.title)
            title_lbl.setStyleSheet("font-weight: 600;")

            status_color = (
                SUCCESS if offer.status in {"downloaded", "acknowledged"}
                else (ERROR if offer.status in {"declined", "canceled", "expired", "source_missing", "source_changed"} else WARNING)
            )
            status_lbl = QLabel(offer.status.upper())
            status_lbl.setStyleSheet(
                f"padding: 2px 8px; border-radius: 6px; background: #252730; color: {status_color}; font-weight: 600;"
            )

            top.addWidget(kind_badge)
            top.addSpacing(6)
            top.addWidget(title_lbl, 1)
            top.addWidget(status_lbl)

            if offer.status in {"pending", "downloading", "downloaded"}:
                cancel_btn = QPushButton("Cancel")
                cancel_btn.setProperty("class", "SecondaryBtn")
                cancel_btn.clicked.connect(lambda _c=False, oid=offer.offer_id: self._cancel_outbound_offer(oid))
                top.addWidget(cancel_btn)

            target_name = device_names.get(offer.target_device_id, offer.target_device_id[:10])
            size_kb = float(offer.file_size) / 1024.0
            meta_lbl = QLabel(
                f"To: {target_name}  |  Size: {size_kb:.1f} KB  |  "
                f"Served: {offer.bytes_served} B  |  Created: {_format_local_timestamp(offer.created_at)}"
            )
            meta_lbl.setProperty("class", "Muted")
            meta_lbl.setWordWrap(True)

            card_layout.addLayout(top)
            card_layout.addWidget(meta_lbl)
            self._transfers_layout.addWidget(card)
        self._transfers_layout.addStretch(1)

    def refresh_history_list(self) -> None:
        while self._history_layout.count():
            item = self._history_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        device_names: dict[str, str] = {}
        if self._pairing_coordinator is not None:
            for d in self._pairing_coordinator.device_store.list_devices(include_revoked=True):
                device_names[d.device_id] = d.name

        query = self._history_search_input.text().strip() if hasattr(self, "_history_search_input") else ""
        direction = str(self._history_dir_combo.currentData() or "") if hasattr(self, "_history_dir_combo") else ""
        kind = str(self._history_kind_combo.currentData() or "") if hasattr(self, "_history_kind_combo") else ""

        records = self._history_service.search(
            direction=direction or None,
            kind=kind or None,
            query=query or None,
            limit=60,
        )

        if not records:
            card, card_layout = _make_card("No Matching History")
            note = QLabel("Transfers matching your filter will appear here once completed or queued.")
            note.setProperty("class", "Muted")
            card_layout.addWidget(note)
            self._history_layout.addWidget(card)
            self._history_layout.addStretch(1)
            return

        for rec in records:
            card, card_layout = _make_card()
            top = QHBoxLayout()
            dir_badge = QLabel("PC → PHONE" if rec.direction == "outbound" else "PHONE → PC")
            dir_badge.setStyleSheet(
                "padding: 2px 7px; border-radius: 6px; background: #252730; color: #A1A1AA; font-weight: 600;"
            )
            kind_badge = QLabel(rec.kind.upper())
            kind_badge.setStyleSheet(
                "padding: 2px 8px; border-radius: 6px; background: #252730; font-weight: 600;"
            )
            title = rec.saved_filename or rec.original_filename or f"{rec.kind.upper()} ({rec.file_size or 0} B)"
            title_lbl = QLabel(title)
            title_lbl.setStyleSheet("font-weight: 600;")

            top.addWidget(dir_badge)
            top.addSpacing(4)
            top.addWidget(kind_badge)
            top.addSpacing(6)
            top.addWidget(title_lbl, 1)

            if rec.warning_code:
                warn_lbl = QLabel("Executable/Script")
                warn_lbl.setStyleSheet(f"color: {WARNING}; font-weight: 600;")
                top.addWidget(warn_lbl)

            recopy_btn = QPushButton("Re-Copy")
            recopy_btn.setProperty("class", "PrimaryBtn")
            recopy_btn.clicked.connect(
                lambda _c=False, d=rec.device_id, tid=rec.transfer_id, dr=rec.direction: self._recopy_history_item(d, tid, dr)
            )
            top.addWidget(recopy_btn)

            if rec.saved_path:
                path_obj = Path(rec.saved_path)
                open_dir_btn = QPushButton("Folder")
                open_dir_btn.setProperty("class", "SecondaryBtn")
                open_dir_btn.clicked.connect(
                    lambda _c=False, p=path_obj: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
                )
                top.addWidget(open_dir_btn)

            del_btn = QPushButton("Delete...")
            del_btn.setProperty("class", "SecondaryBtn")
            del_btn.clicked.connect(
                lambda _c=False, d=rec.device_id, tid=rec.transfer_id, dr=rec.direction, sp=rec.saved_path: self._delete_history_prompt(d, tid, dr, sp)
            )
            top.addWidget(del_btn)

            dev_label = device_names.get(rec.device_id, rec.device_id[:10])
            size_kb = float(rec.file_size or 0) / 1024.0
            meta_lbl = QLabel(
                f"Device: {dev_label}  |  Status: {rec.status}  |  "
                f"Clipboard: {rec.clipboard_status or '—'}  |  Size: {size_kb:.1f} KB  |  "
                f"{rec.total_ms:.1f} ms  |  {_format_local_timestamp(rec.created_at)}"
            )
            meta_lbl.setProperty("class", "Muted")
            meta_lbl.setWordWrap(True)

            card_layout.addLayout(top)
            card_layout.addWidget(meta_lbl)
            self._history_layout.addWidget(card)
        self._history_layout.addStretch(1)

    def _recopy_history_item(self, device_id: str, transfer_id: str, direction: str) -> None:
        try:
            msg = self._history_service.recopy_to_clipboard(device_id, transfer_id, direction)
            self._notifier.notify_text(f"{APP_NAME} — Re-Copy", msg)
        except HistoryError as exc:
            QMessageBox.warning(self, APP_NAME, exc.message)

    def _delete_history_prompt(
        self,
        device_id: str,
        transfer_id: str,
        direction: str,
        saved_path: str | None,
    ) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Delete History Entry")
        box.setText("Choose how to remove this transfer record:")
        rec_only_btn = box.addButton("Remove Record Only", QMessageBox.ButtonRole.AcceptRole)
        both_btn = None
        if direction == "inbound" and saved_path:
            both_btn = box.addButton("Delete Record & Received File", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked == rec_only_btn:
            self._history_service.delete_entry(device_id, transfer_id, direction, delete_file=False)
            self.refresh_history_list()
        elif both_btn is not None and clicked == both_btn:
            self._history_service.delete_entry(device_id, transfer_id, direction, delete_file=True)
            self.refresh_history_list()

    def _clear_history_prompt(self) -> None:
        answer = QMessageBox.question(
            self,
            "Clear Transfer History",
            "Clear all transfer history metadata records from the database?\n\nSaved files on disk will NOT be deleted.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._history_service.clear_history()
            self.refresh_history_list()

    def _copy_file_to_clipboard(self, file_path: Path) -> None:
        try:
            self._clipboard_service.copy_file_drop([file_path])
        except ClipboardError as exc:
            QMessageBox.warning(self, APP_NAME, exc.message)

    def open_destination_folder(self) -> None:
        dest = self._storage_service.destination_dir
        dest.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))

    def open_latest_photograph(self) -> None:
        if self._latest_photo_path and self._latest_photo_path.is_file():
            if os.name == "nt":
                os.startfile(str(self._latest_photo_path))  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._latest_photo_path)))

    def _on_system_clipboard_changed(self) -> None:
        sys_clip = QGuiApplication.clipboard()
        if sys_clip is None:
            return
        text = sys_clip.text()
        if text:
            self._clipboard_sync.publish_pc_text(text)

    def _toggle_clipboard_sync_pause(self) -> None:
        paused = self._clipboard_sync.set_paused(not self._clipboard_sync.paused)
        self._clip_sync_pause_btn.setText("Resume Sync" if paused else "Pause Sync")
        self._notifier.notify_text(
            f"{APP_NAME} — Clipboard Sync",
            "Clipboard sync paused." if paused else "Clipboard sync resumed.",
        )

    def _apply_direct_usb_settings(self, settings: AppSettings) -> None:
        """Start, reconfigure, or stop UsbAoaHost without affecting Wi-Fi/HTTPS/PWA/clipboard."""
        host = self._usb_aoa_host
        if host is None:
            self._probe_direct_usb_ui()
            return
        try:
            old_mode = host.backend_mode
            host.set_backend_mode(settings.direct_usb_backend)
            if settings.direct_usb_enabled:
                if host.is_running and old_mode != settings.direct_usb_backend:
                    host.stop()
                host.start_background(attempt_switch=True)
            else:
                host.stop()
        except Exception as exc:
            logger.warning("Direct USB toggle failed (LAN/HTTPS unaffected): %s", exc)
            self._direct_usb_diag_label.setText(f"USB error: {exc}")

    def _on_usb_state_changed(self, state: object) -> None:
        if not isinstance(state, UsbHostState):
            return
        summary = f"Direct USB (AOA): {state.status.capitalize()} — {state.message}"
        self._overview_usb_label.setText(summary)
        auth_txt = f" | Auth: {state.authenticated_device}" if state.authenticated_device else ""
        self._direct_usb_status_label.setText(f"{state.status}{auth_txt}")
        detail = state.message
        if state.backend_source:
            detail += f" [{state.backend_source}]"
        if state.last_error and state.last_error not in detail:
            detail += f" (Last error: {state.last_error})"
        self._direct_usb_diag_label.setText(detail)

    def _probe_direct_usb_ui(self) -> None:
        mode = str(self._direct_usb_backend_combo.currentData() or self._settings.direct_usb_backend)
        try:
            cap = probe_direct_usb_capability(backend_mode=mode)
            self._direct_usb_status_label.setText(
                f"{cap.status} | backend={cap.backend_source or 'none'} | UsbDk={'yes' if cap.usbdk_detected else 'no'}"
            )
            self._direct_usb_diag_label.setText(cap.reason)
            self._overview_usb_label.setText(
                f"Direct USB (AOA): {'Ready' if cap.available else cap.status} — {cap.reason}"
            )
        except Exception as exc:
            self._direct_usb_diag_label.setText(f"Probe failed: {exc}")

    def _shortcut_copy_latest(self) -> None:
        records = self._history_service.search(limit=1)
        if not records:
            return
        rec = records[0]
        self._recopy_history_item(rec.device_id, rec.transfer_id, rec.direction)

    def _reset_shortcuts_defaults(self) -> None:
        for key, inp in self._shortcut_inputs.items():
            inp.setText(DEFAULT_SHORTCUTS.get(key, ""))
        self._global_hotkeys_chk.setChecked(False)
        self._settings_feedback.setText("Shortcut fields reset to defaults (click Save & Apply).")

    def _apply_shortcuts_from_settings(self, *, show_warnings: bool) -> None:
        try:
            warnings_out = self._shortcut_manager.apply(
                self._settings.shortcuts,
                enable_global=self._settings.global_hotkeys_enabled,
            )
            if show_warnings and warnings_out:
                QMessageBox.information(self, APP_NAME, "\n".join(warnings_out))
        except ValueError as exc:
            if show_warnings:
                QMessageBox.warning(self, APP_NAME, str(exc))

    def quit_application(self) -> None:
        self._quitting = True
        self._shortcut_manager.clear()
        self._server_manager.stop()
        if self._pairing_coordinator is not None:
            self._pairing_coordinator.device_store.close()
        self._tray_icon.hide()
        app = QGuiApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._quitting and self._settings.minimize_to_tray and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            return
        self._shortcut_manager.clear()
        self._server_manager.stop()
        if self._pairing_coordinator is not None:
            self._pairing_coordinator.device_store.close()
        self._tray_icon.hide()
        super().closeEvent(event)
