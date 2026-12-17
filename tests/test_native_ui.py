import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QFrame,
    QGroupBox,
    QLabel,
    QLineEdit,
    QScrollArea,
    QPushButton,
    QTableWidgetItem,
    QWidget,
)
from PySide6.QtTest import QTest

from modules.settings_store import FilenameMappingRule, SettingsStore
from ui.main_window import APP_FEATURES, APP_VERSION, MainWindow
from ui.unrecognized_files_dialog import UnrecognizedFilesDialog


class NativeUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.store = SettingsStore(root / "settings.json", root / "mappings.json")
        self.window = MainWindow(settings_store=self.store)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp_dir.cleanup()

    def test_startup_browser_detection_preserves_existing_settings_bytes(self):
        path = Path(self.temp_dir.name) / "preserve.json"
        original = b'{"tracking_output_dir":"E:/Sample","unknown_key":"keep"}'
        path.write_bytes(original)
        store = SettingsStore(settings_path=path)
        with mock.patch("ui.main_window.detect_browser_path", return_value="C:/Browser/msedge.exe"):
            window = MainWindow(settings_store=store)
        self.assertEqual(original, path.read_bytes())
        self.assertEqual("C:/Browser/msedge.exe", window.settings["browser_path"])
        window.close()
        window.deleteLater()

    def test_workspace_navigation_uses_its_current_business_title(self):
        with mock.patch('ui.main_window.workspace',return_value=1):
            self.window._apply_workspace()
            with mock.patch.object(self.window,'_switch_page') as navigate:
                self.window.nav_buttons[1].click()
            navigate.assert_called_once_with(1,'Excel 合并')

    def test_native_shell_has_three_pages_without_update_or_information_controls(self):
        self.assertGreaterEqual(self.window.width(), 1600)
        self.assertGreaterEqual(self.window.height(), 1000)
        self.assertEqual(1080, self.window.minimumWidth())
        self.assertEqual(700, self.window.minimumHeight())
        self.assertEqual(3, self.window.stack.count())
        self.assertEqual(
            ["跟踪", "Excel 合并与核对", "设置"],
            [button.text() for button in self.window.nav_buttons],
        )
        labels = [label.text() for label in self.window.findChildren(QLabel)]
        self.assertNotIn("Garlicgoose", labels)
        self.assertNotIn("物流查询工作台", labels)
        self.assertFalse(Path("assets/github_avatar.jpg").exists())
        sidebar = self.window.findChild(QFrame, "sidebar")
        self.assertEqual(168, sidebar.width())
        self.assertFalse(hasattr(self.window, 'app_info_popup'))
        self.assertFalse(hasattr(self.window, 'app_info_button'))
        self.assertFalse(any(button.text() in ('应用信息', '检查更新', '更新日志') for button in self.window.findChildren(QPushButton)))
        self.assertEqual([], self.window.settings_page.findChildren(QScrollArea))
        tabs = self.window.settings_page.settings_tabs
        self.assertEqual(4, tabs.count())
        self.assertEqual(
            ["连接与路径", "映射", "货代抵达状态", "POD 抽查比例"],
            [tabs.tabText(index) for index in range(tabs.count())],
        )
        self.assertEqual(
            {"edge", "chrome"},
            set(self.window.settings_page.browser_buttons),
        )
        self.assertTrue(self.window.settings_page.browser_buttons["edge"].isChecked())
        self.assertEqual(
            {"FedEx": 20, "DHL": 5, "UPS": 5, "EI": 5, "DSV": 5},
            {
                carrier: int(field.text())
                for carrier, field in self.window.settings_page.audit_rate_inputs.items()
            },
        )
        self.assertEqual("1.5.0", APP_VERSION)

    def test_tracking_page_has_smooth_progress_and_live_table(self):
        self.assertGreaterEqual(self.window.tracking_table.minimumHeight(), 140)
        self.assertGreaterEqual(self.window.tracking_log.minimumHeight(), 80)

        self.assertEqual(240, self.window._tracking_progress_anim.duration())
        self.window._append_tracking_result({
            "运单号": "123",
            "快递公司": "FedEx",
            "状态": "Delivered",
            "抵达时间": "2026/9/10",
            "用时(秒)": 1.2,
            "备注": "",
        })
        self.window._append_tracking_result({
            "运单号": "456",
            "快递公司": "DHL",
            "状态": "Unknown",
            "抵达时间": "",
            "用时(秒)": 2.4,
            "备注": "需要人工复核",
        })
        self.assertEqual(2, self.window.tracking_table.rowCount())
        self.assertEqual(0.5, self.window.delivery_ring.ratio)
        self.assertEqual(1, self.window._tracking_counts["attention"])
        self.window._set_tracking_filter("delivered")
        self.assertFalse(self.window.tracking_table.isRowHidden(0))
        self.assertTrue(self.window.tracking_table.isRowHidden(1))
        self.assertTrue(self.window.pod_switch.isChecked())
        labels = [label.text() for label in self.window.findChildren(QLabel)]
        self.assertNotIn("绿色圆环表示当前已送达比例", labels)
        self.assertNotIn("当前处理", labels)
        self.assertNotIn("查询范围", labels)
        self.assertIn("用时", labels)
        self.assertNotIn("本次 POD", labels)
        self.assertEqual(
            ["FedEx", "DHL", "UPS", "EI", "DSV"],
            list(self.window.carrier_average_labels),
        )
        self.assertEqual("一键整理 POD", self.window.organize_pods_button.text())

    def test_dgf_status_and_timestamp_keep_space_at_responsive_breakpoint(self):
        self.window.show()
        self.window._append_tracking_result({
            "运单号": "TEST001", "用时(秒)": 2.5, "快递公司": "DGF", "状态": "Shipment Delivered",
            "抵达时间": "2026/11/5 17:06 (UTC +02:00)", "is_delivered": True,
        })
        self.assertEqual(1, self.window._tracking_counts["delivered"])
        self.assertNotIn("DGF", self.window.carrier_average_labels)
        self.assertEqual({"count": 1, "total": 2.5}, self.window._carrier_timings["DHL"])
        for width in (1600, 1360, 1359, 1080):
            self.window.resize(width, 1000 if width == 1600 else 780)
            self.app.processEvents()
            table = self.window.tracking_table
            self.assertGreaterEqual(table.columnWidth(2), 200)
            self.assertEqual(width < 1360, self.window._tracking_actions_collapsed)
            if width == 1600:
                self.assertGreaterEqual(table.height(), 400)
                self.assertGreaterEqual(table.width(), 1050)

    def test_tracking_actions_use_a_fixed_right_sidebar(self):
        self.window.show()
        self.app.processEvents()
        self.assertEqual("结果操作", self.window.tracking_actions_title.text())
        self.assertEqual("运行日志", self.window.tracking_log_title.text())
        table_right = self.window.tracking_table.mapToGlobal(
            self.window.tracking_table.rect().bottomRight()
        ).x()
        actions_left = self.window.tracking_actions_bar.mapToGlobal(
            self.window.tracking_actions_bar.rect().topLeft()
        ).x()
        self.assertLess(table_right, actions_left)
        self.assertLess(
            self.window.tracking_log_title.geometry().bottom(),
            self.window.tracking_log.geometry().top(),
        )

    def test_dense_tracking_table_and_log_never_overlap_at_minimum_size(self):
        for index in range(45):
            self.window._append_tracking_result({
                "运单号": f"54196433{index:04d}",
                "快递公司": "FedEx",
                "状态": "In Transit",
                "抵达时间": "",
                "用时(秒)": 1.0,
                "备注": "",
            })
            self.window.tracking_log.appendPlainText(f"[{index + 1}/45] 查询记录")
        self.window.resize(self.window.minimumSize())
        self.window.show()
        self.app.processEvents()

        table = self.window.tracking_table.geometry()
        log_title = self.window.tracking_log_title.geometry()
        log = self.window.tracking_log.geometry()
        self.assertTrue(self.window._tracking_actions_collapsed)
        self.assertEqual(58, self.window.tracking_actions_bar.width())
        self.assertLess(log_title.bottom(), log.top())
        self.assertGreater(self.window.tracking_table.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.window.tracking_log.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.window.tracking_scroll.verticalScrollBar().maximum(), 0)

    def test_tracking_action_sidebar_can_be_collapsed_without_overlay(self):
        self.window.resize(1380, 880)
        self.window.show()
        self.app.processEvents()
        self.assertFalse(self.window._tracking_actions_collapsed)
        self.window.tracking_actions_toggle.click()
        self.app.processEvents()
        self.assertTrue(self.window._tracking_actions_collapsed)
        self.assertFalse(self.window.open_tracking_result.isVisible())
        table_right = self.window.tracking_table.mapToGlobal(
            self.window.tracking_table.rect().bottomRight()
        ).x()
        actions_left = self.window.tracking_actions_bar.mapToGlobal(
            self.window.tracking_actions_bar.rect().topLeft()
        ).x()
        self.assertLess(table_right, actions_left)

    def test_pod_organizer_ignores_directory_paths_before_move(self):
        directory = Path(self.temp_dir.name) / "4915200930"
        directory.mkdir()
        self.window.settings["pod_archive_dir"] = str(Path(self.temp_dir.name) / "archive")
        self.window.tracking_table.insertRow(0)
        self.window.tracking_table.setItem(0, 1, QTableWidgetItem("FedEx"))
        pod_item = QTableWidgetItem("●")
        pod_item.setData(Qt.UserRole, [str(directory)])
        self.window.tracking_table.setItem(0, 5, pod_item)

        self.assertFalse(self.window._tracking_table_has_pods())
        with mock.patch("ui.main_window.move_pod_files") as mover, \
             mock.patch("ui.main_window.QMessageBox.information") as info:
            self.window._organize_pods()
        mover.assert_not_called()
        self.assertIn("安全忽略 1 个", info.call_args.args[2])
        self.assertTrue(directory.is_dir())

    def test_pod_organizer_flattens_carrier_pdfs_and_updates_result_links(self):
        from openpyxl import Workbook, load_workbook
        root = Path(self.temp_dir.name)
        destination = root / "archive"
        self.window.settings["pod_archive_dir"] = str(destination)
        entries = []
        for carrier, name in (("DHL", "123456.pdf"), ("FedEx", "789456.pdf"),
                              ("FedEx", "789456+.pdf")):
            directory = root / "pdf" / carrier
            directory.mkdir(parents=True, exist_ok=True)
            file = directory / name
            file.write_bytes(b"%PDF-test")
            entries.append(file)
        self.window._append_tracking_result({
            "运单号": "123456", "快递公司": "DHL", "POD文件": str(entries[0]),
        })
        self.window._append_tracking_result({
            "运单号": "789456", "快递公司": "FedEx", "POD文件": str(entries[1]),
            "POD详情文件": str(entries[2]),
        })
        result_file = root / "tracking_result.xlsx"
        book = Workbook()
        book.active.append(("运单号", "POD文件", "POD详情文件"))
        book.active.append(("123456", str(entries[0]), ""))
        book.active.append(("789456", str(entries[1]), str(entries[2])))
        book.save(result_file)
        book.close()
        self.window._tracking_output_paths["result"] = result_file
        with mock.patch("ui.main_window.QMessageBox.information"):
            self.window._organize_pods()
        self.assertEqual({file.name for file in entries}, {file.name for file in destination.iterdir()})
        for file in entries:
            self.assertFalse(file.exists())
            self.assertTrue(file.parent.is_dir())
        for row in range(2):
            paths = self.window.tracking_table.item(row, 5).data(Qt.UserRole)
            self.assertTrue(all(Path(path).parent == destination for path in paths))
        book = load_workbook(result_file)
        self.assertEqual(str(destination / "123456.pdf"), book.active["B2"].value)
        self.assertEqual(str(destination / "789456.pdf"), book.active["B3"].value)
        self.assertEqual(str(destination / "789456+.pdf"), book.active["C3"].value)
        book.close()

    def test_tracking_overview_updates_carrier_averages_only_when_finished(self):
        self.window._carrier_timings = {
            carrier: {"total": 0.0, "count": 0}
            for carrier in self.window.carrier_average_labels
        }
        self.window._append_tracking_result({
            "运单号": "123",
            "快递公司": "FedEx",
            "状态": "Delivered",
            "用时(秒)": 1,
        })
        self.window._append_tracking_result({
            "运单号": "456",
            "快递公司": "FEDEX",
            "状态": "Delivered",
            "用时(秒)": 2,
        })
        self.window._append_tracking_result({
            "运单号": "789",
            "快递公司": "DHL",
            "状态": "Delivered",
            "用时(秒)": 3,
        })
        self.assertTrue(all(
            label.text() == "--"
            for label in self.window.carrier_average_labels.values()
        ))
        self.window._update_carrier_averages()
        self.assertEqual("1.50", self.window.carrier_average_labels["FedEx"].text())
        self.assertEqual("3.00", self.window.carrier_average_labels["DHL"].text())
        self.assertEqual("--", self.window.carrier_average_labels["UPS"].text())

    def test_tracking_overview_formats_elapsed_time(self):
        with mock.patch.object(self.window._tracking_elapsed, "isValid", return_value=True), \
             mock.patch.object(self.window._tracking_elapsed, "elapsed", return_value=65_000):
            self.window._update_tracking_elapsed()
        self.assertEqual("01:05", self.window.elapsed_label.text())

    def test_pod_green_dot_opens_local_file(self):
        pdf = Path(self.temp_dir.name) / "pod.pdf"
        pdf.write_bytes(b"%PDF-test")
        self.window._append_tracking_result({
            "运单号": "789",
            "快递公司": "FedEx",
            "状态": "Delivered",
            "抵达时间": "2026/9/10",
            "用时(秒)": 1,
            "POD文件": str(pdf),
            "备注": "",
        })
        pod_item = self.window.tracking_table.item(0, 5)
        self.assertEqual("●", pod_item.text())
        with mock.patch("ui.main_window.QDesktopServices.openUrl", return_value=True) as open_url:
            self.window._handle_tracking_cell_click(0, 5)
        open_url.assert_called_once()

    def test_fedex_pod_green_dot_opens_main_and_detail_pages(self):
        main_pdf = Path(self.temp_dir.name) / "789.pdf"
        detail_pdf = Path(self.temp_dir.name) / "789+.pdf"
        main_pdf.write_bytes(b"%PDF-main")
        detail_pdf.write_bytes(b"%PDF-detail")
        self.window._append_tracking_result({
            "运单号": "789",
            "快递公司": "FedEx",
            "状态": "Delivered",
            "抵达时间": "2026/9/10",
            "用时(秒)": 1,
            "POD文件": str(main_pdf),
            "POD详情文件": str(detail_pdf),
            "备注": "",
        })
        pod_item = self.window.tracking_table.item(0, 5)
        self.assertIn("主页和详情页", pod_item.toolTip())
        with mock.patch(
            "ui.main_window.QDesktopServices.openUrl", return_value=True
        ) as open_url:
            self.window._handle_tracking_cell_click(0, 5)
        self.assertEqual(2, open_url.call_count)

    def test_delivered_fedex_is_queued_for_manual_pod_and_updates_table(self):
        from modules.fedex_manual_pod import ManualPodResult
        main_pdf = Path(self.temp_dir.name) / "541964339019.pdf"
        detail_pdf = Path(self.temp_dir.name) / "541964339019+.pdf"
        main_pdf.write_bytes(b"%PDF-main")
        detail_pdf.write_bytes(b"%PDF-detail")
        self.window._append_tracking_result({
            "运单号": "541964339019", "快递公司": "FedEx",
            "状态": "Delivered", "is_delivered": True,
        })
        self.assertEqual(["541964339019"], self.window._fedex_manual_jobs)
        self.window._manual_fedex_completed(ManualPodResult(
            "541964339019", str(main_pdf), str(detail_pdf)
        ))
        pod_cell = self.window.tracking_table.item(0, 5)
        self.assertEqual("●", pod_cell.text())
        self.assertEqual([str(main_pdf), str(detail_pdf)], pod_cell.data(Qt.UserRole))

    def test_manual_pod_panel_pin_is_opt_in_when_main_is_minimized(self):
        self.window._fedex_manual_jobs = ["541964339019"]
        self.window.tracking_output.set_value(self.temp_dir.name)
        self.window.show()
        self.window._open_fedex_manual()
        panel = self.window._fedex_manual_dialog
        self.assertIsNone(panel.parent())
        self.assertFalse(panel.windowFlags() & Qt.WindowStaysOnTopHint)
        panel.pin_switch.click()
        self.assertTrue(panel.windowFlags() & Qt.WindowStaysOnTopHint)
        self.window.showMinimized()
        self.app.processEvents()
        self.assertTrue(panel.isVisible())
        panel.close()

    def test_settings_tabs_have_no_overlapping_controls(self):
        """回归：三个设置分区挤在一页时表格和按钮会互相压住，拆页后不得再重叠。"""
        page = self.window.settings_page
        for width, height in ((1280, 800), (1024, 680)):
            self.window.resize(width, height)
            self.window.show()
            page.show()
            QTest.qWait(120)
            for index in range(page.settings_tabs.count()):
                page.settings_tabs.setCurrentIndex(index)
                QTest.qWait(60)
                current = page.settings_tabs.currentWidget()
                self.assertEqual([], self._sibling_overlaps(current), page.settings_tabs.tabText(index))
        self.window.hide()

    @staticmethod
    def _sibling_overlaps(root):
        """找出同一父控件（页或分组框）下位置互相重叠的直接子控件。"""
        parents = [root] + root.findChildren(QGroupBox)
        overlaps = []
        for parent in parents:
            rectangles = [
                (child, QRect(child.mapTo(parent, QPoint(0, 0)), child.size()))
                for child in parent.children()
                if isinstance(child, QWidget) and child.isVisible() and not child.isHidden()
            ]
            for position, (child, rectangle) in enumerate(rectangles):
                for other, other_rectangle in rectangles[position + 1:]:
                    if rectangle.intersects(other_rectangle):
                        overlaps.append(
                            (child.__class__.__name__, other.__class__.__name__)
                        )
        return overlaps

    def test_settings_page_writes_mapping_json_without_manual_editing(self):
        page = self.window.settings_page
        page.add_mapping()
        row = page.mapping_table.rowCount() - 1
        page.mapping_table.setItem(row, 0, QTableWidgetItem("OFS"))
        page.mapping_table.setItem(row, 1, QTableWidgetItem("澳车"))
        page.mapping_table.setItem(row, 2, QTableWidgetItem("光联"))
        page.mapping_table.setItem(row, 3, QTableWidgetItem("历史名称"))
        page.add_delivery_status("EI", "交给其他清关人")
        page.save()
        rules = self.store.load_mappings()
        self.assertTrue(any(rule.pattern == "OFS" for rule in rules))
        ofs = next(rule for rule in rules if rule.pattern == "OFS")
        self.assertEqual("澳车", ofs.display_type)
        self.assertEqual("光联", ofs.target_type)
        self.assertTrue(self.store.mappings_path.is_file())
        self.assertIsNone(page.mapping_table.cellWidget(0, 0))
        self.assertLessEqual(page.mapping_table.maximumHeight(), 230)
        self.assertEqual(
            ["交给其他清关人"],
            self.store.load_delivery_statuses()["EI"],
        )
        self.assertEqual([], self.store.load_delivery_statuses()["DHL"])

    def test_import_settings_preview_cancel_save_and_repeat(self):
        page = self.window.settings_page
        source = Path(self.temp_dir.name) / "other.json"
        source.write_text('{"tracking_output_dir":"D:/Example","tracking_ei_email":"test@example.org"}')
        old = self.store.load_settings()
        with mock.patch("ui.settings_page.QFileDialog.getOpenFileName", return_value=("", "")):
            page.import_button.click()
        self.assertEqual("", page.import_note.text())
        with mock.patch("ui.settings_page.QFileDialog.getOpenFileName", return_value=(str(source), "")):
            page.import_button.click()
            page.import_button.click()
        self.assertEqual("test@example.org", page.ei_email.text())
        self.assertEqual(old, self.store.load_settings())
        page.save()
        self.assertEqual("D:/Example", self.window.tracking_output.value())
        self.assertEqual("test@example.org", self.store.load_settings()["tracking_ei_email"])
        self.assertEqual("", page.import_note.text())

    def test_settings_page_exposes_fedex_api_validation(self):
        page = self.window.settings_page
        self.assertEqual("验证 FedEx API", page.test_fedex_button.text())
        page.fedex_secret.setText(" secret-with-spaces ")
        with mock.patch.object(page.store, "save_settings") as save_settings:
            page.save()
        self.assertEqual(
            "secret-with-spaces",
            save_settings.call_args.args[0]["fedex_api_secret"],
        )

    def test_fedex_settings_no_longer_expose_batch_limit(self):
        page = self.window.settings_page
        self.assertFalse(hasattr(page, "fedex_auto_batch_limit"))

    def test_settings_tabs_split_mapping_status_and_audit_rate_pages(self):
        page = self.window.settings_page
        tabs = page.settings_tabs
        # 文件名映射留在「映射」页，状态表和比例输入各自独立成页，避免互相挤占重叠
        self.assertTrue(tabs.widget(1).isAncestorOf(page.mapping_table))
        self.assertFalse(tabs.widget(1).isAncestorOf(page.status_table))
        self.assertTrue(tabs.widget(2).isAncestorOf(page.status_table))
        self.assertFalse(tabs.widget(2).isAncestorOf(page.audit_rate_inputs["FedEx"]))
        self.assertTrue(tabs.widget(3).isAncestorOf(page.audit_rate_inputs["FedEx"]))
        self.assertFalse(tabs.widget(3).isAncestorOf(page.mapping_table))
        # 比例只提供输入框，不再有上下调节按钮
        self.assertEqual([], page.audit_page.findChildren(QAbstractSpinBox))
        for carrier, field in page.audit_rate_inputs.items():
            self.assertIsInstance(field, QLineEdit)
            self.assertFalse(field.isReadOnly())
            self.assertEqual(3, field.maxLength())
            self.assertTrue(field.alignment() & Qt.AlignHCenter)
            validator = field.validator()
            self.assertEqual("Acceptable", validator.validate("100", 0)[0].name)
            # 超过 100 只能是中间态，保存时由 audit_rate_values() 拦截
            self.assertEqual("Intermediate", validator.validate("101", 0)[0].name)
            self.assertEqual("Invalid", validator.validate("5a", 0)[0].name)
        self.assertEqual(
            {"FedEx": 20, "DHL": 5, "UPS": 5, "EI": 5, "DSV": 5},
            page.audit_rate_values()[0],
        )
        self.assertEqual([], page.audit_rate_values()[1])

    def test_settings_page_rejects_unparsable_audit_rate(self):
        page = self.window.settings_page
        for text in ("", "999"):
            page.audit_rate_inputs["DHL"].setText(text)
            with mock.patch("ui.settings_page.QMessageBox.warning") as warning:
                with mock.patch.object(page.store, "save_settings") as save_settings:
                    page.save()
            warning.assert_called_once()
            save_settings.assert_not_called()
            self.assertIs(page.audit_page, page.settings_tabs.currentWidget())
        page.audit_rate_inputs["DHL"].setText("5")
        rates, invalid = page.audit_rate_values()
        self.assertEqual([], invalid)
        self.assertEqual(5, rates["DHL"])

    def test_settings_page_saves_independent_pod_audit_rates(self):
        page = self.window.settings_page
        expected = {"FedEx": 0, "DHL": 15, "UPS": 35, "EI": 65, "DSV": 100}
        for carrier, value in expected.items():
            page.audit_rate_inputs[carrier].setText(str(value))
        page.save()
        self.assertEqual(expected, self.store.load_settings()["pod_audit_rates"])

    def test_settings_page_saves_pod_archive_directory(self):
        page = self.window.settings_page
        destination = str(Path(self.temp_dir.name) / "archive")
        page.pod_archive.set_value(destination)
        page.save()
        self.assertEqual(destination, self.store.load_settings()["pod_archive_dir"])

    def test_mapping_preview_and_recommended_rules_are_visible(self):
        page = self.window.settings_page
        page.add_recommended_mappings()
        page.mapping_preview_input.setText("9.19国外Expeditors自提资料.XLSX")
        self.assertIn("Expeditors自提 → 光联", page.mapping_preview_result.text())
        self.assertEqual(5, page.mapping_table.columnCount())
        self.assertTrue(any(
            rule.pattern == "国外Expeditors自提" for rule in page.mapping_rules()
        ))

    def test_mapping_detailed_type_may_be_blank_but_category_is_required(self):
        page = self.window.settings_page
        page.add_mapping(FilenameMappingRule("9.22MPO国外FEDEX自提", "MPO", display_type=""))
        page.save()
        saved = next(
            rule for rule in self.store.load_mappings()
            if rule.pattern == "9.22MPO国外FEDEX自提"
        )
        self.assertEqual("", saved.display_type)
        self.assertEqual("MPO", saved.target_type)

    def test_mapping_guide_has_in_app_fallback_for_exe_only_updates(self):
        page = self.window.settings_page
        with mock.patch("ui.settings_page.get_resource_path", return_value=Path(self.temp_dir.name)), \
             mock.patch("ui.settings_page.QMessageBox.information") as info:
            page.open_mapping_guide()
        self.assertIn("完全优先", info.call_args.args[2])

    def test_excel_page_is_single_combined_workflow(self):
        self.assertGreaterEqual(self.window.excel_table.minimumHeight(), 390)
        self.assertEqual(6, self.window.excel_table.columnCount())
        headers = [
            self.window.excel_table.horizontalHeaderItem(index).text()
            for index in range(self.window.excel_table.columnCount())
        ]
        self.assertEqual(
            ["日期", "类型", "检验表数量", "Droplist 数量", "差异", "结果"],
            headers,
        )
        self.assertEqual("dir", self.window.excel_output.mode)
        self.assertFalse(self.window.open_inspect_output.isEnabled())
        self.assertFalse(self.window.open_droplist_output.isEnabled())

    def test_excel_result_enables_both_output_buttons(self):
        inspect_output = Path(self.temp_dir.name) / "合并检验表.xlsx"
        droplist_output = Path(self.temp_dir.name) / "合并Droplist.xlsx"
        inspect_output.write_bytes(b"xlsx")
        droplist_output.write_bytes(b"xlsx")
        result = SimpleNamespace(
            rows=(),
            inspect_files=2,
            droplist_files=2,
            inspect_rows=10,
            droplist_rows=8,
            issues=(),
            inspect_output_file=inspect_output,
            droplist_output_file=droplist_output,
        )
        self.window._show_excel_result(result)
        self.assertEqual(str(inspect_output), self.window.open_inspect_output.path)
        self.assertEqual(str(droplist_output), self.window.open_droplist_output.path)
        self.assertTrue(self.window.open_inspect_output.isEnabled())
        self.assertTrue(self.window.open_droplist_output.isEnabled())

    def test_excel_result_supports_inspection_only(self):
        inspect_output = Path(self.temp_dir.name) / "合并检验表.xlsx"
        inspect_output.write_bytes(b"xlsx")
        result = SimpleNamespace(
            rows=(SimpleNamespace(
                date="9.10",
                target_type="光联",
                inspect_quantity=12,
                droplist_quantity=None,
                difference=None,
                result="仅检验表统计",
            ),),
            inspect_files=1,
            droplist_files=0,
            inspect_rows=2,
            droplist_rows=0,
            issues=(),
            inspect_output_file=inspect_output,
            droplist_output_file=None,
        )
        self.window._show_excel_result(result)
        self.assertEqual("12", self.window.excel_table.item(0, 2).text())
        self.assertEqual("", self.window.excel_table.item(0, 3).text())
        self.assertEqual("", self.window.excel_table.item(0, 4).text())
        self.assertTrue(self.window.open_inspect_output.isEnabled())
        self.assertFalse(self.window.open_droplist_output.isEnabled())

    def test_clicking_problem_row_shows_shipment_and_reason(self):
        issue = SimpleNamespace(
            date="2026/10/19",
            target_type="MPO",
            shipment="SHIP-1001",
            reason="运单错误；数量不对",
            inspect_awbs=("AWB-OLD",),
            droplist_awbs=("AWB-NEW",),
            inspect_quantity=3,
            droplist_quantity=4,
            inspect_sources=("inspect.xlsx / 第 2 行",),
            droplist_sources=("drop.xlsx / Data / 第 3 行",),
        )
        row = SimpleNamespace(
            date="2026/10/19",
            target_type="MPO",
            inspect_quantity=3,
            droplist_quantity=4,
            difference=-1,
            result="不一致",
            shipment_issues=(issue,),
        )
        result = SimpleNamespace(
            rows=(row,), inspect_files=1, droplist_files=1,
            inspect_rows=1, droplist_rows=1, issues=(), shipment_issues=(issue,),
            inspect_output_file=None, droplist_output_file=None,
            unrecognized_files=(),
        )
        self.window._show_excel_result(result)
        self.assertIn("点击查看", self.window.excel_table.item(0, 0).toolTip())
        with mock.patch("ui.main_window.ExcelIssuesDialog.exec") as execute:
            self.window._show_excel_shipment_issues(0, 0)
        execute.assert_called_once()

    def test_excel_result_opens_review_dialog_for_unrecognized_files(self):
        unknown = Path(self.temp_dir.name) / "9.10 unknown.xlsx"
        result = SimpleNamespace(
            rows=(), inspect_files=0, droplist_files=0,
            inspect_rows=0, droplist_rows=0, issues=(),
            inspect_output_file=None, droplist_output_file=None,
            unrecognized_files=(unknown,),
        )
        with mock.patch("ui.main_window.UnrecognizedFilesDialog") as dialog_type:
            self.window._show_excel_result(result)
        dialog_type.assert_called_once_with((unknown,), self.window)
        dialog_type.return_value.open.assert_called_once()

    def test_unrecognized_dialog_can_copy_names_and_open_selected_folder(self):
        first = Path(self.temp_dir.name) / "unknown one.xlsx"
        second = Path(self.temp_dir.name) / "unknown two.xlsx"
        dialog = UnrecognizedFilesDialog((first, second), self.window)
        dialog.copy_filenames()
        self.assertEqual(
            "unknown one.xlsx\nunknown two.xlsx",
            QApplication.clipboard().text(),
        )
        with mock.patch(
            "ui.unrecognized_files_dialog.QDesktopServices.openUrl",
            return_value=True,
        ) as open_url:
            self.assertTrue(dialog.open_selected_folder())
        self.assertEqual(
            Path(self.temp_dir.name),
            Path(open_url.call_args.args[0].toLocalFile()),
        )

    def test_parallel_panels_keep_their_own_controls_and_output_paths(self):
        tracking_output = Path(self.temp_dir.name) / "tracking_result.xlsx"
        cleaned_output = Path(self.temp_dir.name) / "tracking_list_cleaned_sorted.xlsx"
        audit_output = Path(self.temp_dir.name) / "pod_audit.xlsx"
        for path in (tracking_output, cleaned_output, audit_output):
            path.write_bytes(b"xlsx")
        self.window._tracking_output_paths = {
            "result": tracking_output,
            "cleaned": cleaned_output,
            "audit": audit_output,
        }
        self.window._refresh_output_buttons(0)

        self.window._set_tracking_running(True)
        self.assertTrue(self.window.excel_run_button.isEnabled())
        self.assertFalse(self.window.run_button.isEnabled())
        self.assertTrue(self.window.pause_tracking_button.isEnabled())
        self.window.excel_run_button.setEnabled(False)
        self.assertFalse(self.window.excel_run_button.isEnabled())
        self.window._set_tracking_running(False)
        self.assertTrue(self.window.run_button.isEnabled())

        self.window._switch_page(1, "Excel 合并与核对")
        QTest.qWait(420)
        self.window._switch_page(0, "跟踪")
        QTest.qWait(420)
        self.assertEqual(str(tracking_output.absolute()), self.window.open_tracking_result.path)
        self.assertTrue(self.window.open_tracking_result.isEnabled())
        with mock.patch("ui.components.QDesktopServices.openUrl", return_value=True) as open_url:
            self.assertTrue(self.window.open_tracking_result.open_file())
        open_url.assert_called_once()

    def test_page_switch_hides_content_swap_behind_opaque_cover(self):
        self.assertEqual(0, self.window.stack.currentIndex())
        self.window._switch_page(1, "Excel 合并与核对")

        self.assertTrue(self.window._page_transitioning)
        self.assertEqual(0, self.window.stack.currentIndex())
        self.assertIsNotNone(self.window._page_overlay)
        self.assertTrue(all(not button.isEnabled() for button in self.window.nav_buttons))
        self.assertIn("#F4F7FA", self.window._page_overlay.styleSheet())
        self.assertIsNone(self.window.excel_page.graphicsEffect())

        QTest.qWait(195)
        self.assertEqual(1, self.window.stack.currentIndex())
        self.assertEqual("Excel 合并与核对", self.window.page_title.text())
        self.assertGreater(self.window._page_overlay.graphicsEffect().opacity(), 0.9)

        QTest.qWait(280)
        self.assertFalse(self.window._page_transitioning)
        self.assertIsNone(self.window._page_overlay)
        self.assertIsNone(self.window.excel_page.graphicsEffect())
        self.assertTrue(all(button.isEnabled() for button in self.window.nav_buttons))


if __name__ == "__main__":
    unittest.main()
