# -*- coding: utf-8 -*-
"""ShipmentTrack 原生主窗口。"""
from pathlib import Path
import sys

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QPauseAnimation,
    QPropertyAnimation,
    QSequentialAnimationGroup,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.runtime_bridge import run_excel as merge_and_reconcile_excel
from modules.runtime_access import workspace
from modules.fedex_manual_pod import refresh_pod_audit, update_tracking_result_file
from modules.pod_files import move_pod_files, update_tracking_pod_paths
from modules import app_updater
from modules.settings_store import SettingsStore
from ui.components import (
    AppInfoPopup,
    CircularProgress,
    OpenFileButton,
    PathField,
    ToggleSwitch,
    position_popup,
)
from ui.settings_page import SettingsPage
from ui.fedex_manual_dialog import FedExManualDialog
from ui.excel_issue_dialog import ExcelIssuesDialog, DroplistSheetCheckDialog
from ui.unrecognized_files_dialog import UnrecognizedFilesDialog
from ui.styles import APP_STYLE
from ui.workers import PauseController, TaskWorker
from units import detect_browser_path, get_resource_path


APP_ICON = str(get_resource_path() / "assets" / "app_icon.png")
APP_VERSION = app_updater.CURRENT_VERSION
APP_FEATURES = (
    "查询 FedEx、DHL、UPS、EI、DSV 运单状态",
    "下载已送达货件 POD",
    "合并检验表与 Droplist",
)
CARRIER_NAMES = ("FedEx", "DHL", "UPS", "EI", "DSV")


class MainWindow(QMainWindow):
    def __init__(self, parent=None, settings_store=None):
        super().__init__(parent)
        self.store = settings_store or SettingsStore()
        self.settings = self.store.load_settings()
        if not self.settings.get("browser_path"):
            detected = detect_browser_path(self.settings.get("browser_type", "edge"))
            if detected:
                self.settings["browser_path"] = detected
                self.store.save_settings(self.settings)

        self._tracking_worker = None
        self._tracking_pause = None
        self._tracking_is_paused = False
        self._excel_worker = None
        self._update_check_worker = None
        self._update_download_worker = None
        self._update_manual = False
        self._service_check_worker = None
        self._page_animation = None
        self._page_overlay = None
        self._page_transitioning = False
        self._tracking_output_paths = {}
        self._fedex_manual_jobs = []
        self._fedex_manual_dialog = None
        self._audit_refresh_worker = None
        self._excel_output_paths = {}
        self._tracking_run_output_dir = None
        self._tracking_counts = {
            "total": 0, "delivered": 0, "transit": 0, "attention": 0
        }
        self._carrier_timings = {
            carrier: {"total": 0.0, "count": 0} for carrier in CARRIER_NAMES
        }
        self._tracking_elapsed = QElapsedTimer()
        self._tracking_timer = QTimer(self)
        self._tracking_timer.setInterval(500)
        self._tracking_timer.timeout.connect(self._update_tracking_elapsed)
        self._workspace = workspace()
        self._build_ui()
        self._apply_workspace()
        self._service_check_timer = QTimer(self)
        self._service_check_timer.setInterval(30 * 1000)
        self._service_check_timer.timeout.connect(self._refresh_service_state)
        self._service_check_timer.start()

    def _build_ui(self):
        self.setWindowTitle("ShipmentTrack")
        self.setWindowIcon(QIcon(APP_ICON))
        self.resize(1600, 1000)
        self.setMinimumSize(1080, 700)
        self.setStyleSheet(APP_STYLE)

        root = QWidget()
        root.setObjectName("appRoot")
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._build_sidebar())

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 14, 20, 12)
        content_layout.setSpacing(10)
        self.page_title = QLabel("跟踪")
        self.page_title.setObjectName("pageTitle")
        content_layout.addWidget(self.page_title)
        self.stack = QStackedWidget()
        self.tracking_page = self._build_tracking_page()
        self.tracking_page.setMinimumHeight(720)
        self.tracking_scroll = QScrollArea()
        self.tracking_scroll.setObjectName("trackingScroll")
        self.tracking_scroll.setFrameShape(QFrame.NoFrame)
        self.tracking_scroll.setWidgetResizable(True)
        self.tracking_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tracking_scroll.setWidget(self.tracking_page)
        self.excel_page = self._build_excel_page()
        self.settings_page = SettingsPage(self.store)
        self.settings_page.saved.connect(self._on_settings_saved)
        self.settings_page.message.connect(self._show_status)
        self.stack.addWidget(self.tracking_scroll)
        self.stack.addWidget(self.excel_page)
        self.stack.addWidget(self.settings_page)
        content_layout.addWidget(self.stack, 1)
        root_layout.addWidget(content, 1)

        self.setCentralWidget(root)
        self.statusBar().showMessage("就绪")

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(168)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 18, 12, 14)
        layout.setSpacing(7)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        for index, title in enumerate(("跟踪", "Excel 合并与核对", "设置")):
            button = QPushButton(title)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, page=index: self._switch_page(page, self.nav_buttons[page].text())
            )
            self.nav_group.addButton(button, index)
            self.nav_buttons.append(button)
            layout.addWidget(button)
        self.nav_buttons[0].setChecked(True)
        layout.addStretch(1)

        return sidebar

    def _apply_workspace(self):
        self._workspace = workspace()
        simple = self._workspace == 1
        self.nav_buttons[1].setText("Excel 合并" if simple else "Excel 合并与核对")
        self.excel_title.setText("Excel 合并" if simple else "合并并核对")
        self.excel_run_button.setText("开始合并" if simple else "开始合并与核对")
        self.excel_table.setVisible(not simple)
        self.open_droplist_check.setVisible(not simple)
        if self.stack.currentIndex() == 1:
            self.page_title.setText(self.nav_buttons[1].text())

    def show_changelog(self):
        self.app_info_popup.hide()
        notes = "\n".join(f"• {note}" for note in app_updater.CURRENT_CHANGELOG)
        QMessageBox.information(
            self,
            f"ShipmentTrack v{APP_VERSION} 更新日志",
            notes,
        )

    def check_for_updates(self, manual=False):
        if app_updater.FINAL_BUILD:
            return
        self.app_info_popup.hide()
        if self._update_check_worker and self._update_check_worker.isRunning():
            if manual:
                self._show_status("正在检查更新")
            return
        self._update_manual = bool(manual)

        def task(log, progress, item):
            item(app_updater.fetch_update_manifest())

        self._update_check_worker = TaskWorker(task, self)
        self._update_check_worker.item.connect(self._handle_update_manifest)
        self._update_check_worker.finished_ok.connect(self._finish_update_check)
        self._update_check_worker.start()

    def _handle_update_manifest(self, manifest):
        if not manifest:
            if self._update_manual:
                QMessageBox.information(self, "ShipmentTrack", "当前已是最新版本。")
            return
        notes = "\n".join(f"• {note}" for note in manifest.get("notes", ()))
        answer = QMessageBox.question(
            self,
            "发现新版本",
            f"ShipmentTrack v{manifest['version']} 已发布。\n\n{notes}\n\n现在下载并更新吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer == QMessageBox.Yes:
            self._download_application_update(manifest)

    def _finish_update_check(self, ok, error):
        if not ok and self._update_manual:
            QMessageBox.warning(self, "ShipmentTrack", error or "检查更新失败。")
        self._update_check_worker = None

    def _download_application_update(self, manifest):
        self._show_status(f"正在下载 ShipmentTrack v{manifest['version']}")

        def task(log, progress, item, paused):
            item(app_updater.download_update(manifest))

        self._update_download_worker = TaskWorker(task, self)
        self._update_download_worker.item.connect(self._apply_application_update)
        self._update_download_worker.finished_ok.connect(self._finish_update_download)
        self._update_download_worker.start()

    def _apply_application_update(self, downloaded_exe):
        try:
            app_updater.stage_update(downloaded_exe)
        except Exception as exc:
            QMessageBox.warning(self, "ShipmentTrack", f"无法应用更新：\n{exc}")
            return
        QMessageBox.information(self, "ShipmentTrack", "更新已下载，程序将关闭并自动重启。")
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()

    def _finish_update_download(self, ok, error):
        if not ok:
            QMessageBox.warning(self, "ShipmentTrack", error or "下载更新失败。")
        self._update_download_worker = None

    def _refresh_service_state(self):
        """Refresh the signed runtime state; the adapter skips network until due."""
        if self._service_check_worker and self._service_check_worker.isRunning():
            return

        def task(log, progress, item):
            import license as license_mod
            item(license_mod.verify(license_mod.get_current_machine_id(), force=True))

        self._service_check_worker = TaskWorker(task, self, protected=False)
        self._service_check_worker.item.connect(self._handle_service_state)
        self._service_check_worker.finished_ok.connect(self._finish_service_check)
        self._service_check_worker.start()

    def _handle_service_state(self, result):
        ok, _mode, _error = result
        if ok:
            if self._workspace != workspace():
                self._apply_workspace()
            return
        self._service_check_timer.stop()
        QMessageBox.critical(
            self,
            "ShipmentTrack",
            "当前操作无法完成，请稍后重试。",
        )
        QTimer.singleShot(0, self.close)

    def _finish_service_check(self, ok, _error):
        if not ok:
            self._handle_service_state((False, "unavailable", None))
        self._service_check_worker = None

    def _build_tracking_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        overview = QFrame()
        overview.setObjectName("card")
        overview_layout = QHBoxLayout(overview)
        overview_layout.setContentsMargins(18, 9, 18, 9)
        overview_layout.setSpacing(16)
        self.delivery_ring = CircularProgress()
        overview_layout.addWidget(self.delivery_ring)
        ring_text = QVBoxLayout()
        ring_text.setSpacing(3)
        ring_title = QLabel("送达进度")
        ring_title.setObjectName("sectionTitle")
        self.overview_state_label = QLabel("等待查询")
        self.overview_state_label.setObjectName("muted")
        ring_text.addWidget(ring_title)
        ring_text.addWidget(self.overview_state_label)
        overview_layout.addLayout(ring_text)
        overview_layout.addSpacing(16)
        separator = QFrame()
        separator.setFrameShape(QFrame.VLine)
        separator.setStyleSheet("color:#DDE6ED;")
        overview_layout.addWidget(separator)
        elapsed = QVBoxLayout()
        elapsed.setSpacing(3)
        elapsed_title = QLabel("用时")
        elapsed_title.setObjectName("muted")
        self.elapsed_label = QLabel("00:00")
        self.elapsed_label.setObjectName("sectionTitle")
        elapsed.addWidget(elapsed_title)
        elapsed.addWidget(self.elapsed_label)
        overview_layout.addLayout(elapsed, 1)
        average_cards = QHBoxLayout()
        average_cards.setSpacing(8)
        self.carrier_average_labels = {}
        for carrier in CARRIER_NAMES:
            card = QFrame()
            card.setObjectName("averageCard")
            card.setFixedSize(68, 56)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(8, 6, 8, 6)
            card_layout.setSpacing(1)
            name = QLabel(carrier)
            name.setObjectName("averageCarrier")
            value = QLabel("--")
            value.setObjectName("averageValue")
            card_layout.addWidget(name)
            card_layout.addWidget(value)
            self.carrier_average_labels[carrier] = value
            average_cards.addWidget(card)
        overview_layout.addLayout(average_cards)
        overview_layout.addStretch(1)
        layout.addWidget(overview)

        query_card = QFrame()
        query_card.setObjectName("card")
        query_layout = QVBoxLayout(query_card)
        query_layout.setContentsMargins(16, 10, 16, 10)
        query_layout.setSpacing(7)
        query_title = QLabel("新建查询")
        query_title.setObjectName("sectionTitle")
        query_layout.addWidget(query_title)
        fields = QHBoxLayout()
        fields.setSpacing(12)
        input_box = QVBoxLayout()
        input_box.addWidget(self._field_label("运单 Excel"))
        self.tracking_input = PathField(
            self.settings.get("tracking_input_file", ""), mode="file"
        )
        input_box.addWidget(self.tracking_input)
        fields.addLayout(input_box, 5)
        output_box = QVBoxLayout()
        output_box.addWidget(self._field_label("输出文件夹"))
        self.tracking_output = PathField(
            self.settings.get("tracking_output_dir", ""), mode="dir"
        )
        output_box.addWidget(self.tracking_output)
        fields.addLayout(output_box, 5)
        mode_box = QVBoxLayout()
        mode_box.addWidget(self._field_label("下载"))
        mode_row = QHBoxLayout()
        self.pod_switch = ToggleSwitch()
        self.pod_switch.setObjectName("podSwitch")
        self.pod_switch.setChecked(not bool(self.settings.get("only_arrival")))
        self.pod_switch.setToolTip("其他承运商自动下载；FedEx 送达后进入 POD 任务中心")
        mode_row.addWidget(self.pod_switch)
        mode_row.addWidget(QLabel("POD"))
        mode_row.addStretch(1)
        mode_box.addLayout(mode_row)
        fields.addLayout(mode_box, 3)
        self.run_button = QPushButton("开始查询")
        self.run_button.setObjectName("primaryButton")
        self.run_button.clicked.connect(self._start_tracking)
        query_controls = QVBoxLayout()
        query_controls.addWidget(self.run_button)
        self.pause_tracking_button = QPushButton("暂停查询")
        self.pause_tracking_button.clicked.connect(self._request_tracking_pause)
        self.pause_tracking_button.setEnabled(False)
        query_controls.addWidget(self.pause_tracking_button)
        fields.addLayout(query_controls, 0)
        query_layout.addLayout(fields)
        progress_row = QHBoxLayout()
        self.tracking_progress = QProgressBar()
        self.tracking_progress.setRange(0, 100)
        self.tracking_progress.setValue(0)
        self.tracking_progress_text = QLabel("0%")
        self.tracking_progress_text.setObjectName("muted")
        progress_row.addWidget(self.tracking_progress, 1)
        progress_row.addWidget(self.tracking_progress_text)
        query_layout.addLayout(progress_row)
        self._tracking_progress_anim = self._make_progress_animation(self.tracking_progress)
        layout.addWidget(query_card)

        results_shell = QWidget()
        results_shell_layout = QHBoxLayout(results_shell)
        results_shell_layout.setContentsMargins(0, 0, 0, 0)
        results_shell_layout.setSpacing(10)

        results_card = QFrame()
        results_card.setObjectName("card")
        results_layout = QVBoxLayout(results_card)
        results_layout.setContentsMargins(14, 10, 14, 10)
        results_layout.setSpacing(6)
        results_title = QLabel("查询明细")
        results_title.setObjectName("sectionTitle")
        filter_row = QHBoxLayout()
        filter_row.addWidget(results_title)
        filter_row.addStretch(1)
        self.tracking_filter_group = QButtonGroup(self)
        self.tracking_filter_group.setExclusive(True)
        self.tracking_filter_buttons = {}
        for key, text in (
            ("", "全部"),
            ("delivered", "已送达"),
            ("transit", "运输中"),
            ("attention", "需要关注"),
        ):
            button = QPushButton(text)
            button.setObjectName("filterChip")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, bucket=key: self._set_tracking_filter(bucket)
            )
            self.tracking_filter_group.addButton(button)
            self.tracking_filter_buttons[key] = button
            filter_row.addWidget(button)
        self.tracking_filter_buttons[""].setChecked(True)
        self._tracking_filter_bucket = ""
        self.tracking_search = QLineEdit()
        self.tracking_search.setPlaceholderText("搜索运单号")
        self.tracking_search.setMaximumWidth(210)
        self.tracking_search.textChanged.connect(self._filter_tracking_rows)
        filter_row.addWidget(self.tracking_search)
        results_layout.addLayout(filter_row)
        self.tracking_table = QTableWidget(0, 7)
        self.tracking_table.setObjectName("trackingTable")
        self.tracking_table.setHorizontalHeaderLabels(
            ("运单号", "承运商", "状态", "抵达时间", "用时(秒)", "POD", "备注")
        )
        self.tracking_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tracking_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tracking_table.setAlternatingRowColors(False)
        self.tracking_table.setShowGrid(False)
        self.tracking_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tracking_table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # At the 1080x700 minimum window the results card must be allowed to
        # shrink without pushing the action bar over the table. At normal and
        # maximized sizes the stretch below still gives the table the extra room.
        self.tracking_table.setMinimumHeight(220)
        self.tracking_table.verticalHeader().setVisible(False)
        self.tracking_table.verticalHeader().setDefaultSectionSize(36)
        self.tracking_table.cellClicked.connect(self._handle_tracking_cell_click)
        self.tracking_table.cellDoubleClicked.connect(self._show_tracking_detail)
        header = self.tracking_table.horizontalHeader()
        for column in (0, 1, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.resizeSection(2, 202)
        header.setSectionResizeMode(6, QHeaderView.Stretch)
        results_layout.addWidget(self.tracking_table, 1)
        self.tracking_log_title = QLabel("运行日志")
        self.tracking_log_title.setObjectName("muted")
        results_layout.addWidget(self.tracking_log_title)
        self.tracking_log = QPlainTextEdit()
        self.tracking_log.setObjectName("trackingLog")
        self.tracking_log.setReadOnly(True)
        self.tracking_log.setMinimumHeight(80)
        self.tracking_log.setMaximumHeight(86)
        self.tracking_log.setPlaceholderText("运行日志")
        results_layout.addWidget(self.tracking_log)
        results_shell_layout.addWidget(results_card, 1)

        self.tracking_actions_bar = QFrame()
        self.tracking_actions_bar.setObjectName("trackingActionsBar")
        self.tracking_actions_bar.setMinimumWidth(190)
        self.tracking_actions_bar.setMaximumWidth(220)
        actions_layout = QVBoxLayout(self.tracking_actions_bar)
        actions_layout.setContentsMargins(14, 14, 14, 14)
        actions_layout.setSpacing(10)
        self.tracking_actions_title = QLabel("结果操作")
        self.tracking_actions_title.setObjectName("sectionTitle")
        actions_layout.addWidget(self.tracking_actions_title)
        self.tracking_actions_toggle = QPushButton("收起")
        self.tracking_actions_toggle.setObjectName("smallButton")
        self.tracking_actions_toggle.setStyleSheet("padding: 0 3px;")
        self.tracking_actions_toggle.clicked.connect(
            lambda: self._set_tracking_actions_collapsed(
                not self._tracking_actions_collapsed, manual=True
            )
        )
        actions_layout.addWidget(self.tracking_actions_toggle)
        self.open_tracking_result = OpenFileButton("打开结果")
        self.open_cleaned_result = OpenFileButton("打开清洗文件")
        self.open_pod_audit = OpenFileButton("打开 POD 抽查")
        self.organize_pods_button = QPushButton("一键整理 POD")
        self.organize_pods_button.setObjectName("smallButton")
        self.organize_pods_button.setToolTip(
            "将结果中的 POD PDF 直接移到目标目录；不会移动、删除或重命名来源文件夹。"
        )
        self.organize_pods_button.setEnabled(False)
        self.organize_pods_button.clicked.connect(self._organize_pods)
        self.open_fedex_manual = QPushButton("FedEx POD 任务中心")
        self.open_fedex_manual.setObjectName("smallButton")
        self.open_fedex_manual.setEnabled(False)
        self.open_fedex_manual.clicked.connect(self._open_fedex_manual)
        actions_layout.addWidget(self.open_tracking_result)
        actions_layout.addWidget(self.open_cleaned_result)
        actions_layout.addWidget(self.open_pod_audit)
        actions_layout.addWidget(self.organize_pods_button)
        actions_layout.addWidget(self.open_fedex_manual)
        actions_layout.addStretch(1)
        self._tracking_action_widgets = (
            self.tracking_actions_title,
            self.open_tracking_result,
            self.open_cleaned_result,
            self.open_pod_audit,
            self.organize_pods_button,
            self.open_fedex_manual,
        )
        self._tracking_actions_collapsed = False
        self._tracking_actions_manual = False
        self._tracking_actions_last_width = 0
        results_shell_layout.addWidget(self.tracking_actions_bar, 0)
        layout.addWidget(results_shell, 1)
        return page

    def _set_tracking_actions_collapsed(self, collapsed, manual=False):
        self._tracking_actions_collapsed = bool(collapsed)
        if manual:
            self._tracking_actions_manual = True
        for widget in self._tracking_action_widgets:
            widget.setVisible(not self._tracking_actions_collapsed)
        self.tracking_actions_toggle.setText(
            "操作" if self._tracking_actions_collapsed else "收起"
        )
        if self._tracking_actions_collapsed:
            self.tracking_actions_bar.layout().setContentsMargins(5, 14, 5, 14)
            self.tracking_actions_bar.setFixedWidth(58)
        else:
            self.tracking_actions_bar.layout().setContentsMargins(14, 14, 14, 14)
            self.tracking_actions_bar.setMinimumWidth(190)
            self.tracking_actions_bar.setMaximumWidth(220)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "tracking_actions_bar"):
            return
        if self.width() == self._tracking_actions_last_width:
            return
        self._tracking_actions_last_width = self.width()
        narrow = self.width() < 1360
        # A resize resets the responsive state; the user can still toggle it
        # afterwards without any overlay being introduced.
        if narrow != self._tracking_actions_collapsed:
            self._tracking_actions_manual = False
            self._set_tracking_actions_collapsed(narrow)

    def _build_excel_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        input_card = QFrame()
        input_card.setObjectName("card")
        input_layout = QVBoxLayout(input_card)
        input_layout.setContentsMargins(18, 16, 18, 16)
        input_layout.setSpacing(10)
        title = QLabel("合并并核对")
        self.excel_title = title
        title.setObjectName("sectionTitle")
        input_layout.addWidget(title)
        for label, attribute, value, mode in (
            ("检验表文件夹", "inspect_input", self.settings.get("inspect_input_dir", ""), "dir"),
            ("Droplist 文件夹", "droplist_input", self.settings.get("droplist_input_dir", ""), "dir"),
            ("输出文件夹", "excel_output", self.settings.get("excel_output_dir", ""), "dir"),
        ):
            row = QHBoxLayout()
            caption = self._field_label(label)
            caption.setFixedWidth(112)
            field = PathField(value, mode=mode)
            setattr(self, attribute, field)
            row.addWidget(caption)
            row.addWidget(field, 1)
            input_layout.addLayout(row)
        action_row = QHBoxLayout()
        self.excel_progress = QProgressBar()
        self.excel_progress.setRange(0, 100)
        self.excel_progress.setValue(0)
        self.excel_progress_text = QLabel("0%")
        self.excel_progress_text.setObjectName("muted")
        self.excel_run_button = QPushButton("开始合并与核对")
        self.excel_run_button.setObjectName("primaryButton")
        self.excel_run_button.clicked.connect(self._start_excel)
        action_row.addWidget(self.excel_progress, 1)
        action_row.addWidget(self.excel_progress_text)
        action_row.addSpacing(10)
        action_row.addWidget(self.excel_run_button)
        input_layout.addLayout(action_row)
        self._excel_progress_anim = self._make_progress_animation(self.excel_progress)
        layout.addWidget(input_card)

        results_card = QFrame()
        results_card.setObjectName("card")
        results_layout = QVBoxLayout(results_card)
        results_layout.setContentsMargins(18, 15, 18, 15)
        results_layout.setSpacing(10)
        summary_row = QHBoxLayout()
        self.excel_summary = QLabel("尚未运行")
        self.excel_summary.setObjectName("muted")
        summary_row.addWidget(self.excel_summary, 1)
        self.open_inspect_output = OpenFileButton("打开合并检验表")
        self.open_droplist_output = OpenFileButton("打开合并 Droplist")
        self.open_droplist_check = QPushButton("Droplist 自检")
        self.open_droplist_check.setEnabled(False)
        self.open_droplist_check.clicked.connect(self._show_droplist_sheet_checks)
        summary_row.addWidget(self.open_inspect_output)
        summary_row.addWidget(self.open_droplist_output)
        summary_row.addWidget(self.open_droplist_check)
        results_layout.addLayout(summary_row)
        self.excel_table = QTableWidget(0, 6)
        self.excel_table.setObjectName("excelTable")
        self.excel_table.setHorizontalHeaderLabels(
            ("日期", "类型", "检验表数量", "Droplist 数量", "差异", "结果")
        )
        self.excel_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.excel_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.excel_table.cellClicked.connect(self._show_excel_shipment_issues)
        self.excel_table.setShowGrid(False)
        self.excel_table.setMinimumHeight(390)
        self.excel_table.verticalHeader().setVisible(False)
        self.excel_table.verticalHeader().setDefaultSectionSize(40)
        self.excel_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        results_layout.addWidget(self.excel_table, 1)
        layout.addWidget(results_card, 1)
        return page

    @staticmethod
    def _field_label(text):
        label = QLabel(text)
        label.setObjectName("muted")
        return label

    def _switch_page(self, index, title):
        if (
            self._page_transitioning
            or self.stack.currentIndex() == index
            or not 0 <= index < self.stack.count()
        ):
            return
        self._page_transitioning = True
        for button in self.nav_buttons:
            button.setEnabled(False)

        overlay = QLabel(self.stack)
        overlay.setAttribute(Qt.WA_TransparentForMouseEvents)
        overlay.setGeometry(self.stack.rect())
        overlay.setStyleSheet("background: #F4F7FA; border: none;")
        overlay.show()
        overlay.raise_()
        overlay_effect = QGraphicsOpacityEffect(overlay)
        overlay_effect.setOpacity(0.0)
        overlay.setGraphicsEffect(overlay_effect)
        self._page_overlay = overlay

        cover = QPropertyAnimation(overlay_effect, b"opacity")
        cover.setDuration(130)
        cover.setStartValue(0.0)
        cover.setEndValue(1.0)
        cover.setEasingCurve(QEasingCurve.OutCubic)
        cover.finished.connect(lambda: self._swap_page_under_cover(index, title))

        settle = QPauseAnimation(50)
        reveal = QPropertyAnimation(overlay_effect, b"opacity")
        reveal.setDuration(220)
        reveal.setStartValue(1.0)
        reveal.setEndValue(0.0)
        reveal.setEasingCurve(QEasingCurve.InOutCubic)

        group = QSequentialAnimationGroup(self)
        group.addAnimation(cover)
        group.addAnimation(settle)
        group.addAnimation(reveal)
        group.finished.connect(lambda: self._finish_page_transition(overlay))
        self._page_animation = group
        group.start()

    def _swap_page_under_cover(self, index, title):
        self.stack.setCurrentIndex(index)
        self.page_title.setText(title)
        self._refresh_output_buttons(index)
        self.stack.currentWidget().update()

    def _finish_page_transition(self, overlay):
        overlay.hide()
        overlay.deleteLater()
        self._page_overlay = None
        self._page_transitioning = False
        for button in self.nav_buttons:
            button.setEnabled(True)

    def _refresh_output_buttons(self, index):
        if index == 0:
            pairs = (
                (self.open_tracking_result, "result"),
                (self.open_cleaned_result, "cleaned"),
                (self.open_pod_audit, "audit"),
            )
            paths = self._tracking_output_paths
        elif index == 1:
            pairs = (
                (self.open_inspect_output, "inspect"),
                (self.open_droplist_output, "droplist"),
            )
            paths = self._excel_output_paths
        else:
            return
        for button, key in pairs:
            button.set_path(paths.get(key, ""))

    @staticmethod
    def _make_progress_animation(progress_bar):
        animation = QPropertyAnimation(progress_bar, b"value", progress_bar)
        animation.setDuration(240)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        return animation

    def _animate_progress(self, progress_bar, animation, label, value):
        value = max(0, min(100, int(value)))
        animation.stop()
        animation.setStartValue(progress_bar.value())
        animation.setEndValue(value)
        animation.start()
        label.setText(f"{value}%")

    def _start_tracking(self):
        if self._tracking_pause is not None and self._tracking_worker and self._tracking_worker.isRunning():
            if self._tracking_is_paused:
                self._tracking_pause.resume()
                self._tracking_is_paused = False
                self.run_button.setText("查询中…")
                self.run_button.setEnabled(False)
                self.pause_tracking_button.setText("暂停查询")
                self.pause_tracking_button.setEnabled(True)
            return
        if not self._authorization_ready():
            return
        if self._tracking_worker and self._tracking_worker.isRunning():
            return
        input_file = self.tracking_input.value()
        output_dir = self.tracking_output.value()
        if not input_file or not Path(input_file).is_file():
            QMessageBox.warning(self, "ShipmentTrack", "请选择有效的运单 Excel。")
            return
        if not output_dir:
            QMessageBox.warning(self, "ShipmentTrack", "请选择输出文件夹。")
            return

        settings = dict(self.settings)
        settings["tracking_input_file"] = input_file
        settings["tracking_output_dir"] = output_dir
        settings["only_arrival"] = not self.pod_switch.isChecked()
        self.store.save_settings(settings)
        self.settings = settings
        self._tracking_run_output_dir = Path(output_dir).expanduser().absolute()
        self.tracking_table.setRowCount(0)
        self.tracking_log.clear()
        for button in (
            self.open_tracking_result,
            self.open_cleaned_result,
            self.open_pod_audit,
        ):
            button.set_path("")
        self._tracking_output_paths = {}
        self._fedex_manual_jobs = []
        self.open_fedex_manual.setEnabled(False)
        self.organize_pods_button.setEnabled(False)
        self._tracking_counts = {
            "total": 0, "delivered": 0, "transit": 0, "attention": 0
        }
        self._carrier_timings = {
            carrier: {"total": 0.0, "count": 0} for carrier in CARRIER_NAMES
        }
        for label in self.carrier_average_labels.values():
            label.setText("--")
        self._update_tracking_stats()
        self.overview_state_label.setText("正在查询")
        self.elapsed_label.setText("00:00")
        self._tracking_elapsed.start()
        self._tracking_timer.start()
        self._set_tracking_running(True)
        self._tracking_pause = PauseController()
        self._animate_progress(self.tracking_progress, self._tracking_progress_anim, self.tracking_progress_text, 0)

        run_settings = dict(settings)
        delivery_statuses = self.store.load_delivery_statuses()

        def task(log, progress, item, paused):
            from modules.runtime_bridge import run_tracking
            return run_tracking(
                input_file=run_settings["tracking_input_file"],
                output_dir=run_settings["tracking_output_dir"],
                ei_login_enabled=bool(run_settings.get("tracking_ei_email"))
                and bool(run_settings.get("tracking_ei_password")),
                ei_email=run_settings.get("tracking_ei_email", ""),
                ei_password=run_settings.get("tracking_ei_password", ""),
                fedex_api_key=run_settings.get("fedex_api_key", ""),
                fedex_api_secret=run_settings.get("fedex_api_secret", ""),
                browser_type=run_settings.get("browser_type", "edge"),
                browser_path=run_settings.get("browser_path", ""),
                minimize_browser=bool(run_settings.get("minimize_browser", True)),
                save_pdf=not bool(run_settings.get("only_arrival", False)),
                log=log,
                progress=progress,
                result=item,
                delivery_statuses=delivery_statuses,
                audit_rates=run_settings.get("pod_audit_rates"),
                pause_controller=self._tracking_pause,
                paused=paused,
            )

        self._tracking_worker = TaskWorker(task, self)
        self._tracking_worker.log.connect(self.tracking_log.appendPlainText)
        self._tracking_worker.paused.connect(self._tracking_paused)
        self._tracking_worker.progress.connect(
            lambda value: self._animate_progress(self.tracking_progress, self._tracking_progress_anim, self.tracking_progress_text, value)
        )
        self._tracking_worker.item.connect(self._append_tracking_result)
        self._tracking_worker.finished_ok.connect(self._tracking_finished)
        self._tracking_worker.start()

    def _append_tracking_result(self, result):
        if (
            str(result.get("快递公司", "")).casefold() == "fedex"
            and result.get("is_delivered")
            and self.pod_switch.isChecked()
        ):
            number = str(result.get("运单号", ""))
            if number and number not in self._fedex_manual_jobs:
                self._fedex_manual_jobs.append(number)
        row = self.tracking_table.rowCount()
        self.tracking_table.insertRow(row)
        values = [
            result.get("运单号", ""),
            result.get("快递公司", ""),
            result.get("状态", ""),
            result.get("抵达时间", ""),
            result.get("用时(秒)", ""),
            "",
            result.get("备注", ""),
        ]
        for column, value in enumerate(values):
            self.tracking_table.setItem(row, column, QTableWidgetItem(str(value)))

        pod_paths = [
            str(result.get(key, "") or "")
            for key in ("POD文件", "POD详情文件")
        ]
        pod_paths = [path for path in pod_paths if path and Path(path).is_file()]
        pod_exists = bool(pod_paths)
        pod_item = self.tracking_table.item(row, 5)
        pod_item.setText("●" if pod_exists else "·")
        pod_item.setTextAlignment(Qt.AlignCenter)
        pod_item.setData(Qt.UserRole, pod_paths)
        pod_item.setForeground(QColor("#21A366" if pod_exists else "#AAB6BF"))
        if len(pod_paths) == 2:
            pod_item.setToolTip("点击打开 FedEx 查询主页和详情页")
        else:
            pod_item.setToolTip("点击打开 POD" if pod_exists else "没有 POD")

        carrier_key = str(result.get("快递公司", "")).strip().casefold()
        if carrier_key == "dgf":
            carrier_key = "dhl"
        if carrier_key == "dgf":
            carrier_key = "dhl"
        carrier = next(
            (name for name in CARRIER_NAMES if name.casefold() == carrier_key),
            None,
        )
        try:
            elapsed = float(result.get("用时(秒)", ""))
        except (TypeError, ValueError):
            elapsed = -1
        if carrier and elapsed >= 0:
            self._carrier_timings[carrier]["total"] += elapsed
            self._carrier_timings[carrier]["count"] += 1

        status = str(result.get("状态", "")).casefold()
        remark = str(result.get("备注", ""))
        self._tracking_counts["total"] += 1
        if "40" in remark or "人工复核" in remark or status in {"error", "blocked", "unknown"}:
            bucket = "attention"
            color = QColor("#AD6B09")
        elif result.get("is_delivered") is True or status in {"delivered", "completed"}:
            bucket = "delivered"
            color = QColor("#29845A")
        else:
            bucket = "transit"
            color = QColor("#3175B8")
        status_background = {
            "delivered": QColor("#E8F6EE"),
            "transit": QColor("#EAF2FB"),
            "attention": QColor("#FFF4DD"),
        }[bucket]
        self._tracking_counts[bucket] += 1
        self.tracking_table.item(row, 0).setData(Qt.UserRole, bucket)
        self.tracking_table.item(row, 2).setToolTip(str(values[2]))
        self.tracking_table.item(row, 2).setForeground(color)
        self.tracking_table.item(row, 2).setBackground(status_background)
        self.tracking_table.item(row, 2).setTextAlignment(Qt.AlignCenter)
        for column in (1, 3, 4, 5):
            self.tracking_table.item(row, column).setTextAlignment(Qt.AlignCenter)
        self.tracking_table.item(row, 6).setToolTip(str(result.get("备注", "")))
        self._update_tracking_stats()
        self._filter_tracking_rows()
        self.tracking_table.scrollToBottom()

    def _update_tracking_stats(self):
        self.delivery_ring.set_progress(
            self._tracking_counts["delivered"],
            self._tracking_counts["total"],
        )
        labels = {
            "": ("全部", self._tracking_counts["total"]),
            "delivered": ("已送达", self._tracking_counts["delivered"]),
            "transit": ("运输中", self._tracking_counts["transit"]),
            "attention": ("需要关注", self._tracking_counts["attention"]),
        }
        for key, (label, count) in labels.items():
            self.tracking_filter_buttons[key].setText(f"{label} {count}")

    def _set_tracking_filter(self, bucket):
        self._tracking_filter_bucket = bucket
        self._filter_tracking_rows()

    def _filter_tracking_rows(self, *_args):
        query = self.tracking_search.text().strip().casefold()
        wanted = self._tracking_filter_bucket
        for row in range(self.tracking_table.rowCount()):
            number_item = self.tracking_table.item(row, 0)
            number = number_item.text().casefold() if number_item else ""
            bucket = number_item.data(Qt.UserRole) if number_item else ""
            self.tracking_table.setRowHidden(
                row,
                bool(query and query not in number) or bool(wanted and bucket != wanted),
            )

    def _handle_tracking_cell_click(self, row, column):
        if column != 5:
            return
        item = self.tracking_table.item(row, column)
        paths = item.data(Qt.UserRole) if item else []
        if isinstance(paths, str):
            paths = [paths]
        for path in paths or []:
            if path and Path(path).is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _show_tracking_detail(self, row, _column):
        values = []
        headers = ("运单号", "承运商", "状态", "抵达时间", "用时(秒)", "POD", "备注")
        for column, header in enumerate(headers):
            item = self.tracking_table.item(row, column)
            values.append(f"{header}：{item.text() if item else ''}")
        QMessageBox.information(self, "运单详情", "\n".join(values))

    def _set_tracking_running(self, running):
        self.run_button.setEnabled(not running)
        self.tracking_input.setEnabled(not running)
        self.tracking_output.setEnabled(not running)
        self.pod_switch.setEnabled(not running)
        if running:
            self.run_button.setText("查询中…")
            self.run_button.setToolTip("")
            self.pause_tracking_button.setEnabled(True)
            self.pause_tracking_button.setText("暂停查询")
        else:
            self.run_button.setText("开始查询")
            self.pause_tracking_button.setEnabled(False)

    def _request_tracking_pause(self):
        if self._tracking_pause is not None and not self._tracking_is_paused:
            self._tracking_pause.request_pause()
            self.pause_tracking_button.setEnabled(False)
            self.pause_tracking_button.setText("暂停中…")

    def _tracking_paused(self):
        self._tracking_is_paused = True
        self.run_button.setEnabled(True)
        self.run_button.setText("继续查询")
        self.run_button.setToolTip("继续处理尚未查询的运单")
        self.pause_tracking_button.setEnabled(False)

    def _update_tracking_elapsed(self):
        if not self._tracking_elapsed.isValid():
            return
        seconds = max(0, self._tracking_elapsed.elapsed() // 1000)
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        self.elapsed_label.setText(
            f"{hours:d}:{minutes:02d}:{seconds:02d}"
            if hours else f"{minutes:02d}:{seconds:02d}"
        )

    def _update_carrier_averages(self):
        for carrier, label in self.carrier_average_labels.items():
            timing = self._carrier_timings[carrier]
            if timing["count"]:
                label.setText(f"{timing['total'] / timing['count']:.2f}")
            else:
                label.setText("--")

    def _tracking_finished(self, ok, error):
        self._tracking_timer.stop()
        self._update_tracking_elapsed()
        self._set_tracking_running(False)
        self._tracking_is_paused = False
        self._tracking_pause = None
        if ok:
            self.open_fedex_manual.setEnabled(bool(self._fedex_manual_jobs))
            self._animate_progress(self.tracking_progress, self._tracking_progress_anim, self.tracking_progress_text, 100)
            self._show_status("查询完成")
            self.overview_state_label.setText("查询完成")
            self._update_carrier_averages()
            output_dir = self._tracking_run_output_dir or Path(
                self.tracking_output.value()
            ).expanduser().absolute()
            self._tracking_output_paths = {
                "result": output_dir / "tracking_result.xlsx",
                "cleaned": output_dir / "tracking_list_cleaned_sorted.xlsx",
                "audit": output_dir / "pod_audit.xlsx",
            }
            self._refresh_output_buttons(0)
            self.organize_pods_button.setEnabled(self._tracking_table_has_pods())
        else:
            self._show_status("查询失败")
            self.overview_state_label.setText("查询失败")
            QMessageBox.critical(self, "ShipmentTrack", error or "查询失败")
        self._tracking_worker = None
        self._tracking_run_output_dir = None

    def _open_fedex_manual(self):
        if self._fedex_manual_dialog and self._fedex_manual_dialog.isVisible():
            self._fedex_manual_dialog.raise_()
            return
        if not self._fedex_manual_jobs:
            QMessageBox.information(self, "ShipmentTrack", "本次没有已送达的 FedEx 运单。")
            return
        output_dir = Path(self.tracking_output.value()) / "pdf" / "FedEx"
        self._fedex_manual_dialog = FedExManualDialog(
            self._fedex_manual_jobs,
            output_dir,
            self.settings.get("browser_type", "edge"),
            self.settings.get("browser_path", ""),
            None,
            auto_batch_limit=self.settings.get("fedex_auto_batch_limit", 10),
        )
        self._fedex_manual_dialog.completed.connect(self._manual_fedex_completed)
        self._fedex_manual_dialog.queue_finished.connect(self._refresh_manual_pod_audit)
        self._fedex_manual_dialog.show()
        self._fedex_manual_dialog.raise_()

    def _manual_fedex_completed(self, pod_result):
        number = pod_result.number
        for row in range(self.tracking_table.rowCount()):
            number_item = self.tracking_table.item(row, 0)
            carrier_item = self.tracking_table.item(row, 1)
            if not number_item or not carrier_item:
                continue
            if number_item.text() != number or carrier_item.text().casefold() != "fedex":
                continue
            item = self.tracking_table.item(row, 5)
            item.setText("●")
            item.setData(Qt.UserRole, [pod_result.main_pdf, pod_result.detail_pdf])
            item.setForeground(QColor("#21A366"))
            item.setToolTip("点击打开 FedEx 查询主页和详情页")
        result_path = self._tracking_output_paths.get("result")
        if result_path:
            try:
                update_tracking_result_file(result_path, pod_result)
            except Exception as exc:
                self._show_status(f"POD 已保存，但更新结果 Excel 失败：{exc}")
                return
        self._show_status(f"FedEx {number} 两份网页 POD 已保存")
        self.organize_pods_button.setEnabled(True)

    def _tracking_table_has_pods(self):
        for row in range(self.tracking_table.rowCount()):
            item = self.tracking_table.item(row, 5)
            paths = item.data(Qt.UserRole) if item else []
            if isinstance(paths, str):
                paths = [paths]
            for path in paths or []:
                candidate = Path(str(path or "")).expanduser()
                if candidate.is_file() and candidate.suffix.casefold() == ".pdf":
                    return True
        return False

    def _organize_pods(self):
        destination = str(self.settings.get("pod_archive_dir") or "").strip()
        if not destination:
            QMessageBox.warning(
                self, "ShipmentTrack", "请先在设置的“POD 整理目录”中选择目标文件夹。"
            )
            return
        entries = []
        rejected = []
        for row in range(self.tracking_table.rowCount()):
            carrier_item = self.tracking_table.item(row, 1)
            pod_item = self.tracking_table.item(row, 5)
            carrier = carrier_item.text() if carrier_item else "POD"
            paths = pod_item.data(Qt.UserRole) if pod_item else []
            if isinstance(paths, str):
                paths = [paths]
            for path in paths or []:
                candidate = Path(str(path or "")).expanduser()
                if candidate.is_file() and candidate.suffix.casefold() == ".pdf":
                    entries.append((carrier, str(candidate)))
                elif str(path or "").strip():
                    rejected.append(str(candidate))
        if not entries:
            message = "当前结果中没有可整理的 POD PDF 文件。"
            if rejected:
                message += f"\n已安全忽略 {len(rejected)} 个目录、非 PDF 或不存在的路径。"
            QMessageBox.information(self, "ShipmentTrack", message)
            return
        result = move_pod_files(entries, destination)
        mapping = {old.casefold(): new for old, new in result.moved}
        for row in range(self.tracking_table.rowCount()):
            item = self.tracking_table.item(row, 5)
            paths = item.data(Qt.UserRole) if item else []
            if isinstance(paths, str):
                paths = [paths]
            if item and paths:
                item.setData(Qt.UserRole, [mapping.get(str(path).casefold(), path) for path in paths])
        result_file = self._tracking_output_paths.get("result")
        if result_file:
            update_tracking_pod_paths(result_file, result.moved)
        message = f"已将 {len(result.moved)} 份 POD PDF 直接移到目标文件夹：\n{Path(destination).expanduser()}"
        if result.skipped:
            message += f"\n跳过 {len(result.skipped)} 份"
        if rejected:
            message += f"\n安全忽略 {len(rejected)} 个目录、非 PDF 或不存在的路径"
        if result.errors:
            message += f"\n失败 {len(result.errors)} 份，请检查文件是否被占用"
        QMessageBox.information(self, "ShipmentTrack", message)

    def _refresh_manual_pod_audit(self):
        result_path = self._tracking_output_paths.get("result")
        if not result_path or not Path(result_path).is_file():
            return
        audit_path = Path(result_path).parent / "pod_audit.xlsx"
        rates = self.store.load_settings().get("pod_audit_rates")

        def task(log, progress, item):
            count = refresh_pod_audit(result_path, audit_path, rates)
            item(count)

        self._audit_refresh_worker = TaskWorker(task, self)
        self._audit_refresh_worker.item.connect(
            lambda count: self._show_status(f"POD 抽查已更新：{count} 份")
        )
        self._audit_refresh_worker.finished_ok.connect(
            lambda ok, error: self._manual_audit_finished(ok, error, audit_path)
        )
        self._audit_refresh_worker.start()

    def _manual_audit_finished(self, ok, error, audit_path):
        if ok:
            self._tracking_output_paths["audit"] = audit_path
            self._refresh_output_buttons(0)
        else:
            self._show_status(f"POD 抽查更新失败：{error}")
        self._audit_refresh_worker = None

    def _start_excel(self):
        if not self._authorization_ready():
            return
        if self._excel_worker and self._excel_worker.isRunning():
            return
        inspect_dir = self.inspect_input.value()
        droplist_dir = self.droplist_input.value()
        output_dir = self.excel_output.value()
        if inspect_dir and not Path(inspect_dir).is_dir():
            QMessageBox.warning(self, "ShipmentTrack", "请选择有效的检验表文件夹。")
            return
        if droplist_dir and not Path(droplist_dir).is_dir():
            QMessageBox.warning(self, "ShipmentTrack", "请选择有效的 Droplist 文件夹。")
            return
        if not inspect_dir and not droplist_dir:
            QMessageBox.warning(self, "ShipmentTrack", "检验表和 Droplist 至少选择一个文件夹。")
            return
        if not output_dir:
            QMessageBox.warning(self, "ShipmentTrack", "请选择输出文件夹。")
            return

        settings = dict(self.settings)
        settings.update({
            "inspect_input_dir": inspect_dir,
            "droplist_input_dir": droplist_dir,
            "excel_output_dir": output_dir,
        })
        self.store.save_settings(settings)
        self.settings = settings
        rules = self.store.load_mappings()
        self.excel_run_button.setEnabled(False)
        self.excel_run_button.setText("处理中…")
        self.excel_table.setRowCount(0)
        self.excel_summary.setText("正在处理")
        self.open_inspect_output.set_path("")
        self.open_droplist_output.set_path("")
        self._excel_output_paths = {}
        self._last_droplist_sheet_checks = ()
        self.open_droplist_check.setEnabled(False)
        self._animate_progress(self.excel_progress, self._excel_progress_anim, self.excel_progress_text, 0)

        def task(log, progress, item):
            result = merge_and_reconcile_excel(
                Path(inspect_dir) if inspect_dir else None,
                Path(droplist_dir) if droplist_dir else None,
                Path(output_dir),
                rules,
                progress,
            )
            item(result)

        self._excel_worker = TaskWorker(task, self)
        self._excel_worker.progress.connect(
            lambda value: self._animate_progress(self.excel_progress, self._excel_progress_anim, self.excel_progress_text, value)
        )
        self._excel_worker.item.connect(self._show_excel_result)
        self._excel_worker.finished_ok.connect(self._excel_finished)
        self._excel_worker.start()

    def _authorization_ready(self):
        """Fast local recheck before either protected workflow starts."""
        import license as license_mod

        ok, _mode, error = license_mod.revalidate_session(
            license_mod.get_current_machine_id()
        )
        if not ok:
            QMessageBox.critical(
                self,
                "ShipmentTrack",
                error or "当前操作暂时不可用，请稍后重试。",
            )
        return ok

    def _show_excel_result(self, result):
        if workspace() == 1:
            self.excel_summary.setText(f"检验表 {result.inspect_files} 个 / {result.inspect_rows} 行　Droplist {result.droplist_files} 个 / {result.droplist_rows} 行")
            self._excel_output_paths = {}
            if result.inspect_output_file: self._excel_output_paths['inspect'] = result.inspect_output_file
            if result.droplist_output_file: self._excel_output_paths['droplist'] = result.droplist_output_file
            self._refresh_output_buttons(1)
            return
        self.excel_table.setRowCount(0)
        for row_data in result.rows:
            row = self.excel_table.rowCount()
            self.excel_table.insertRow(row)
            values = (
                row_data.date,
                row_data.target_type,
                "" if row_data.inspect_quantity is None else f"{row_data.inspect_quantity:g}",
                "" if row_data.droplist_quantity is None else f"{row_data.droplist_quantity:g}",
                "" if row_data.difference is None else f"{row_data.difference:g}",
                row_data.result,
            )
            shipment_issues = tuple(getattr(row_data, "shipment_issues", ()) or ())
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if shipment_issues:
                    item.setData(Qt.UserRole, shipment_issues)
                    item.setToolTip("点击查看 Shipment 和异常原因")
                if column == 5:
                    item.setForeground(QColor("#29845A" if row_data.result == "一致" else "#B54444"))
                self.excel_table.setItem(row, column, item)
        shipment_issue_count = len(getattr(result, "shipment_issues", ()) or ())
        self.excel_summary.setText(
            f"检验表 {result.inspect_files} 个 / {result.inspect_rows} 行　"
            f"Droplist {result.droplist_files} 个 / {result.droplist_rows} 行　"
            f"异常文件 {len(result.issues)} 个　Shipment 异常 {shipment_issue_count} 个"
        )
        self._excel_output_paths = {}
        if result.inspect_output_file:
            self._excel_output_paths["inspect"] = result.inspect_output_file
        if result.droplist_output_file:
            self._excel_output_paths["droplist"] = result.droplist_output_file
        self._refresh_output_buttons(1)
        self._last_droplist_sheet_checks = tuple(
            getattr(result, "droplist_sheet_checks", ()) or ()
        )
        self.open_droplist_check.setEnabled(bool(self._last_droplist_sheet_checks))
        unrecognized_sheets = sum(
            check.status == "未识别" for check in self._last_droplist_sheet_checks
        )
        self.excel_summary.setText(
            self.excel_summary.text() + f"　未识别 Sheet {unrecognized_sheets} 个"
        )
        if getattr(result, "unrecognized_files", ()):
            self._unrecognized_dialog = UnrecognizedFilesDialog(
                result.unrecognized_files, self
            )
            self._unrecognized_dialog.open()

    def _show_excel_shipment_issues(self, row, _column):
        item = self.excel_table.item(row, 0)
        shipment_issues = tuple(item.data(Qt.UserRole) or ()) if item else ()
        if not shipment_issues:
            return
        dialog = ExcelIssuesDialog(shipment_issues, self)
        dialog.exec()

    def _show_droplist_sheet_checks(self):
        checks = getattr(self, "_last_droplist_sheet_checks", ())
        if checks:
            DroplistSheetCheckDialog(checks, self).exec()

    def _excel_finished(self, ok, error):
        self.excel_run_button.setEnabled(True)
        self.excel_run_button.setText("开始合并" if workspace() == 1 else "开始合并与核对")
        if ok:
            self._animate_progress(self.excel_progress, self._excel_progress_anim, self.excel_progress_text, 100)
            self._show_status("Excel 合并完成" if workspace() == 1 else "Excel 合并与核对完成")
        else:
            self.excel_summary.setText("处理失败")
            self._show_status("Excel 处理失败")
            QMessageBox.critical(self, "ShipmentTrack", error or "Excel 处理失败")
        self._excel_worker = None

    def _on_settings_saved(self, settings):
        self.settings = dict(settings)
        self.tracking_input.set_value(settings.get("tracking_input_file", ""))
        self.tracking_output.set_value(settings.get("tracking_output_dir", ""))
        self.inspect_input.set_value(settings.get("inspect_input_dir", ""))
        self.droplist_input.set_value(settings.get("droplist_input_dir", ""))
        self.excel_output.set_value(settings.get("excel_output_dir", ""))

    def _show_status(self, message):
        self.statusBar().showMessage(str(message), 4000)

    def closeEvent(self, event):
        dialog = self._fedex_manual_dialog
        if dialog is not None and dialog.isVisible():
            dialog.close()
            if dialog.isVisible():
                event.ignore()
                return
        super().closeEvent(event)
