import hashlib
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from openpyxl import Workbook, load_workbook
from modules.device_rules import resolve_mode


class FinalWorkspaceTests(unittest.TestCase):
    def test_detailed_reconciliation_cannot_be_called_directly_from_the_other_workspace(self):
        from modules.excel_reconcile import merge_and_reconcile_excel
        with patch.object(sys,'frozen',True,create=True), patch('modules.runtime_access.require_ready'), \
                patch('modules.runtime_access.workspace',return_value=1), self.assertRaises(PermissionError):
            merge_and_reconcile_excel(None,None,Path('unused'),[])
    def test_registered_devices_keep_their_own_state(self):
        device = 'a' * 64
        self.assertEqual(resolve_mode(False, {device: True, 'shipment:remove': True}, device, 'shipment'), 'full')
        self.assertEqual(resolve_mode(True, {device: True, f'shipment:{device}:restricted': True}, device, 'shipment'), 'restricted')

    def test_plain_merge_has_no_checking_or_grouping_sheets_and_preserves_sources(self):
        from modules.excel_merge import merge_excel_files
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'in'; source.mkdir()
            for index in range(2):
                book = Workbook(); sheet = book.active
                sheet.append(['Shipment', 'Quantity']); sheet.append([f'S{index}', index + 1])
                book.save(source / f'{index}.xlsx'); book.close()
            before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
            result = merge_excel_files(source, None, root / 'out', [], None)
            book = load_workbook(result.inspect_output_file)
            try:
                self.assertEqual(book.sheetnames, ['合并检验表'])
                self.assertEqual(book.active.max_row, 3)
            finally:
                book.close()
            self.assertEqual(result.shipment_issues, ())
            self.assertEqual(result.droplist_sheet_checks, ())
            self.assertEqual(result.rows, ())
            self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()})

    def test_pacing_is_inactive_for_full_and_interruptible_for_other_workspace(self):
        from modules.runtime_access import RequestPacer
        clock = [0.0]; sleeps = []
        def wait(seconds):
            sleeps.append(seconds); clock[0] += seconds
        pacer = RequestPacer(clock=lambda: clock[0], wait=wait)
        with patch('modules.runtime_access.workspace', return_value=0):
            pacer.before('query'); pacer.before('query')
        self.assertEqual(sleeps, [])
        with patch('modules.runtime_access.workspace', return_value=1), patch('modules.runtime_access.require_ready'):
            pacer.before('query'); pacer.before('query')
        self.assertAlmostEqual(sum(sleeps), 2.0)
        with patch('modules.runtime_access.workspace', return_value=1), patch('modules.runtime_access.require_ready'), self.assertRaises(InterruptedError):
            pacer.before('query', cancelled=lambda: True)
