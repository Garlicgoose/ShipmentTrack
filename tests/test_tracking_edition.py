from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
import os
import sys
import unittest

from openpyxl import Workbook, load_workbook
from modules import dhl_module as dhl, expiry
from modules.tracking_runner import run_tracking
from modules.tracking_utils import normalize_tracking_company_name


PAGE = """Track & Trace
Tracking Code: K000123
This shipment is handled by: DHL Global Forwarding
Customer Service
Shipment Delivered
Last Update: Thursday, November 5, 2026 at 5:06 PM (UTC +02:00), ROTSR
Origin: Macau
Destination: Budapest
Shipment Details
Masterdetails
Shipment Timeline
Event Log
Service AD
Delivery Date / Time
Thursday, November 5, 2026 at 5:06 PM (UTC +02:00)
Total Pieces 36"""
STAMP = "2026/11/5 17:06 (UTC +02:00)"


def test_forwarding_filters_history_and_other_shipments():
    for name in ("DGF", "dgf", "DHL Global Forwarding"):
        assert normalize_tracking_company_name(name) == "DGF"
    assert dhl.read_dgf_summary(PAGE, "K000123") == ("Shipment Delivered", STAMP)
    assert dhl.read_dgf_summary(PAGE, "K000124") == ("Unknown", "")
    assert dhl.read_dgf_summary(PAGE.replace("Shipment Delivered", "In Transit") +
                                "\nShipment Delivered", "K000123")[0] == "In Transit"
    assert dhl.dgf_delivery_time(PAGE.replace("5:06 PM", "12:13 AM", 1)) == STAMP
    assert dhl.dgf_delivery_time(PAGE.split("Origin:")[0]) == STAMP


def test_dgf_current_detail_print_and_export(tmp_path):
    page = Mock()
    page.locator.return_value.inner_text.return_value = PAGE
    with patch.object(dhl, "click_shipment_timeline") as timeline, \
         patch.object(dhl, "save_dhl_pdf", return_value="example.pdf") as pdf, \
         patch.object(dhl, "close_cookie_popup"), patch.object(dhl, "remove_overlays"), \
         patch("time.sleep"):
        raw = dhl.query_dgf_one(page, "K000123")
        assert raw["is_delivered"] == "Yes"
        assert raw["arrival_time"] == STAMP
        with patch.object(dhl, "extract_status", return_value="In Transit") as express:
            assert dhl.query_dhl_one(page, "K000123")["status"] == "In Transit"
            express.assert_called_once()
        page.locator.return_value.inner_text.return_value = PAGE.replace("Shipment Delivered", "In Transit")
        assert not dhl.query_dgf_one(page, "K000123")["arrival_time"]
        pdf.assert_called_once_with(page, "K000123")
        timeline.assert_not_called()
    book = Workbook()
    book.active.append(["Carrier", "Tracking"])
    book.active.append(["DGF", "K000123"])
    book.save(tmp_path / "input.xlsx")
    with patch("modules.tracking_runner.TrackingCarrierSession") as session, \
         patch("playwright.sync_api.sync_playwright"), patch("time.sleep"):
        session.return_value.query_one.return_value = raw
        out = run_tracking(tmp_path / "input.xlsx", tmp_path / "out", save_pdf=False, login_wait_seconds=0)
    assert list(load_workbook(out).active.values)[1][:4] == ("K000123", "DGF", "Shipment Delivered", STAMP)


def test_expiry_only_for_frozen_installed_edition():
    assert expiry.EXPIRES == date(2027, 6, 15)
    with patch.object(expiry, "date") as clock, patch.object(expiry, "request_uninstall") as uninstall, \
         patch.object(sys, "frozen", True, create=True):
        clock.today.return_value = expiry.EXPIRES - timedelta(days=1)
        assert not expiry.stop_if_expired()
        uninstall.assert_not_called()
        for day in (expiry.EXPIRES, expiry.EXPIRES + timedelta(days=1), date(2028, 1, 1)):
            clock.today.return_value = day
            assert expiry.stop_if_expired()
        sys.frozen = False
        assert expiry.stop_if_expired()
        assert uninstall.call_count == 3


def test_uninstall_rejects_unrelated_copy(tmp_path):
    import winreg
    original = tmp_path / expiry.EXE
    original.touch()
    (tmp_path / "Uninstall.exe").touch()
    copy = tmp_path / "duplicate.exe"
    copy.touch()
    with patch("winreg.OpenKey"), patch("winreg.QueryValueEx", return_value=(str(tmp_path), winreg.REG_SZ)), \
         patch.object(sys, "executable", str(copy)), patch("subprocess.Popen") as launch:
        with unittest.TestCase().assertRaises(OSError):
            expiry.request_uninstall()
        launch.assert_not_called()
        sys.executable = str(original)
        expiry.request_uninstall()
        assert launch.call_args.args[0] == [str(tmp_path / "Uninstall.exe"), "/EXPIRED"]


@unittest.skipUnless(os.environ.get("SHIPMENTTRACK_LIVE_EDGE_TEST") == "1",
                     "Local Edge required")
def test_dgf_print_in_edge(tmp_path):
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    with sync_playwright() as pw, patch.object(dhl, "PDF_DIR", str(tmp_path)):
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body="<main>" + PAGE.replace("\n", "<br>") + "</main>"))
        with patch.object(dhl, "click_shipment_timeline", side_effect=AssertionError):
            result = dhl.query_dgf_one(page, "K000123")
        assert result["arrival_time"] == STAMP
        printed = PdfReader(result["pdf_file"]).pages[0].extract_text()
        assert "K000123" in printed and "Shipment Delivered" in printed
        assert "Delivery Date / Time" in printed
        browser.close()


def test_expiry_cannot_be_changed_by_configuration(tmp_path):
    from modules.settings_store import SettingsStore
    path = tmp_path / "settings.json"
    path.write_text('{"expiry":"2099-01-01","EXPIRES":"2099-01-01"}')
    SettingsStore(settings_path=path).load_settings()
    assert expiry.EXPIRES == date(2027, 6, 15)
    main = Path("main.py").read_text("utf8")
    assert main.index("stop_if_expired():") < main.index("from PySide6")
    assert Path("modules/app_updater.py").read_text("utf8").count("FINAL_BUILD = True") == 1


def test_missing_uninstaller_stops_without_removing_data(tmp_path):
    import winreg
    app = tmp_path / expiry.EXE
    app.touch()
    sentinel = tmp_path / "result.xlsx"
    sentinel.write_bytes(b"keep")
    with patch("winreg.OpenKey"), patch("winreg.QueryValueEx", return_value=(str(tmp_path), winreg.REG_SZ)), \
         patch.object(sys, "executable", str(app)), patch("subprocess.Popen") as launch:
        with unittest.TestCase().assertRaises(OSError):
            expiry.request_uninstall()
        launch.assert_not_called()
    assert sentinel.read_bytes() == b"keep"


def test_uninstall_failure_has_neutral_message_and_keeps_user_files(tmp_path):
    with patch.object(expiry, "date") as clock, patch.object(sys, "frozen", True, create=True), \
         patch.object(expiry, "request_uninstall", side_effect=OSError("fixture")), \
         patch("ctypes.windll.user32.MessageBoxW") as message:
        clock.today.return_value = expiry.EXPIRES
        assert expiry.stop_if_expired()
        text = message.call_args.args[1]
        assert text == "当前无法启动应用。请重新安装或联系管理员。"
        for marker in ("到期", "期限", "2027", "自动卸载"):
            assert marker not in text
