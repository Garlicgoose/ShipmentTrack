"""Plain worksheet consolidation using the original formatting copy helpers."""
from copy import copy
from pathlib import Path
import uuid
from openpyxl import Workbook, load_workbook
from openpyxl.formula.translate import Translator
from .excel_reconcile import ExcelReconcileResult, _copy_style, _copy_merged_ranges


def _merge(folder, output, title, excluded):
    if not Path(folder).is_dir():
        raise NotADirectoryError('请选择有效的输入文件夹')
    files = sorted(path for path in Path(folder).rglob('*') if path.suffix.lower() in ('.xlsx', '.xlsm')
                   and path.is_file() and not path.name.startswith('~$') and path.resolve() not in excluded)
    book = Workbook(); target = book.active; target.title = title
    count = rows = 0
    populated = False
    try:
        for source in files:
            incoming = load_workbook(source, data_only=False)
            try:
                for sheet in incoming.worksheets:
                    nonempty = [row for row in sheet.iter_rows() if any(cell.value is not None for cell in row)]
                    if not nonempty:
                        continue
                    header = tuple(cell.value for cell in nonempty[0])
                    existing_header = tuple(cell.value for cell in target[1]) if populated else ()
                    selected = nonempty[1:] if existing_header == header else nonempty
                    mapping = {}
                    for row in selected:
                        index = target.max_row + 1 if populated else 1
                        mapping[row[0].row] = index
                        for cell in row:
                            destination = target.cell(index, cell.column, cell.value)
                            if isinstance(cell.value, str) and cell.value.startswith('='):
                                destination.value = Translator(cell.value, origin=cell.coordinate).translate_formula(destination.coordinate)
                            _copy_style(cell, destination)
                        target.row_dimensions[index].height = sheet.row_dimensions[row[0].row].height
                        rows += 1
                        populated = True
                    for key, dimension in sheet.column_dimensions.items():
                        target.column_dimensions[key].width = max(target.column_dimensions[key].width or 0, dimension.width or 0)
                    _copy_merged_ranges(sheet, target, mapping, sheet.max_column)
                count += 1
            finally:
                incoming.close()
        if output.exists():
            raise FileExistsError('输出文件已存在，请使用新的输出文件夹')
        temporary = output.with_name(output.stem + '.' + uuid.uuid4().hex + '.xlsx')
        try:
            book.save(temporary)
            import os
            os.link(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
    finally:
        book.close()
    return count, rows


def merge_excel_files(inspect_folder, droplist_folder, output_dir, mapping_rules=(), progress_callback=None):
    if not inspect_folder and not droplist_folder:
        raise ValueError('请选择输入文件夹')
    output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    inspect_output = output_dir / '合并检验表.xlsx' if inspect_folder else None
    droplist_output = output_dir / '合并Droplist.xlsx' if droplist_folder else None
    # Check all outputs before creating any file.
    if any(path.exists() for path in (inspect_output, droplist_output) if path):
        raise FileExistsError('输出文件已存在，请使用新的输出文件夹')
    excluded = {path.resolve() for path in (inspect_output, droplist_output) if path}
    ic, ir = _merge(inspect_folder, inspect_output, '合并检验表', excluded) if inspect_folder else (0, 0)
    if progress_callback: progress_callback(50)
    dc, dr = _merge(droplist_folder, droplist_output, '合并Droplist', excluded) if droplist_folder else (0, 0)
    if progress_callback: progress_callback(100)
    return ExcelReconcileResult(inspect_output, droplist_output, ic, dc, ir, dr, (), ())
