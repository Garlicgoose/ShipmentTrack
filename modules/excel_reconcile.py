# -*- coding: utf-8 -*-
"""检验表与 Droplist 的合并、分类和按日核对。"""
from __future__ import annotations

from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
import re
import unicodedata
from typing import Callable, Iterable, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter

from modules.excel_classifier import (
    BUSINESS_TYPES,
    classify_business_type,
    identifier_columns,
    normalize_identifier,
    sample_identifiers,
    structure_fingerprint,
)
from modules.settings_store import FilenameMapper, FilenameMappingRule


ProgressCallback = Optional[Callable[[int], None]]
DEFAULT_RECONCILE_YEAR = 2026


@dataclass(frozen=True)
class ShipmentIssue:
    date: str
    target_type: str
    shipment: str
    reason: str
    inspect_quantity: Optional[float]
    droplist_quantity: Optional[float]
    inspect_awbs: tuple[str, ...] = ()
    droplist_awbs: tuple[str, ...] = ()
    inspect_sources: tuple[str, ...] = ()
    droplist_sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReconcileRow:
    date: str
    target_type: str
    inspect_quantity: Optional[float]
    droplist_quantity: Optional[float]
    difference: Optional[float]
    result: str
    shipment_issues: tuple[ShipmentIssue, ...] = ()


@dataclass(frozen=True)
class ExcelReconcileResult:
    inspect_output_file: Optional[Path]
    droplist_output_file: Optional[Path]
    inspect_files: int
    droplist_files: int
    inspect_rows: int
    droplist_rows: int
    rows: tuple[ReconcileRow, ...]
    issues: tuple[tuple[str, str, str], ...]
    unrecognized_files: tuple[Path, ...] = ()
    shipment_issues: tuple[ShipmentIssue, ...] = ()
    droplist_sheet_checks: tuple["DroplistSheetCheck", ...] = ()


@dataclass(frozen=True)
class DroplistSheetCheck:
    source_file: str
    sheet: str
    status: str
    rows: int
    detail: str = ""


@dataclass
class _ShipmentAggregate:
    label: str
    quantity: float = 0.0
    awbs: set[str] = field(default_factory=set)
    awb_labels: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)


def extract_date_from_name(name: str) -> tuple[tuple[int, int, int], str]:
    """Extract a date and always display it as YYYY/M/D."""
    filename = Path(str(name or "")).name
    stem = re.sub(r"\.(?:xlsx|xlsm|xls)$", "", filename, flags=re.IGNORECASE)
    match = re.search(
        r"(?<!\d)(?:(20\d{2})[._-])?(\d{1,2})[._-](\d{1,2})(?!\d)",
        stem,
    )
    if not match:
        return (0, 0, 0), ""
    year = int(match.group(1) or DEFAULT_RECONCILE_YEAR)
    month = int(match.group(2))
    day = int(match.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return (0, 0, 0), ""
    label = f"{year}/{month}/{day}"
    return (year, month, day), label


def _copy_style(source, target) -> None:
    if not source.has_style:
        return
    target.font = copy(source.font)
    target.fill = copy(source.fill)
    target.border = copy(source.border)
    target.alignment = copy(source.alignment)
    target.number_format = source.number_format
    target.protection = copy(source.protection)
    if getattr(source, "comment", None) is not None:
        target.comment = copy(source.comment)
    if getattr(source, "hyperlink", None) is not None:
        target._hyperlink = copy(source.hyperlink)


def _safe_value(sheet, row: int, column: int):
    cell = sheet.cell(row=row, column=column)
    for merged in sheet.merged_cells.ranges:
        if cell.coordinate in merged and (
            row != merged.min_row or column != merged.min_col
        ):
            return None
    return cell.value


def _quantity(value) -> float:
    if value in (None, ""):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _is_empty_row(sheet, row: int, max_column: int) -> bool:
    return all(
        _safe_value(sheet, row, column) in (None, "")
        for column in range(1, max_column + 1)
    )


def _last_non_empty_row(sheet, start_row: int, max_column: int) -> int:
    """返回从 start_row 起最后一个有内容的行号；没有内容时返回 start_row - 1。"""
    for row in range(sheet.max_row, start_row - 1, -1):
        if not _is_empty_row(sheet, row, max_column):
            return row
    return start_row - 1


def _header_column(sheet, header_row: int, *names: str) -> int:
    """Return the first column whose normalized header exactly matches a name."""
    def normalized(value) -> str:
        return "".join(
            char
            for char in unicodedata.normalize("NFKC", str(value or "")).casefold()
            if char.isalnum()
        )

    expected = {
        normalized(name) for name in names if normalized(name)
    }
    for column in range(1, sheet.max_column + 1):
        if normalized(_safe_value(sheet, header_row, column)) in expected:
            return column
    return 0


_DROPLIST_HEADER_ALIASES = {
    "order": {"so", "sono", "sonumber", "sorder", "salesorder", "salesorderno", "orderno", "ordernumber"},
    "quantity": {"qty", "quantity", "packedquantity", "packedqty", "shipmentqty", "cartonqty", "totalqty", "qtypcs", "quantityshipped", "quantityordered"},
    "shipment": {"shipment", "shipmentno", "shipmentnumber", "shipmentid", "shipmentref", "shipmentreference", "shipmenttrackingno", "shipmenttrackingnumber"},
    "awb": {"awb", "awbno", "awbnumber", "tracking", "trackingno", "trackingnumber", "waybill", "waybillno", "运单号"},
}


def _header_token(value):
    return "".join(
        char for char in unicodedata.normalize("NFKC", str(value or "")).casefold()
        if char.isalnum()
    )


def _droplist_header_info(sheet):
    """Find Droplist detail headers across common label and row variations."""
    for header_row in range(1, min(sheet.max_row, 8) + 1):
        columns = {}
        for column in range(1, sheet.max_column + 1):
            token = _header_token(_safe_value(sheet, header_row, column))
            if not token:
                continue
            for kind, aliases in _DROPLIST_HEADER_ALIASES.items():
                expanded_match = (
                    kind == "quantity" and ("qty" in token or "quantity" in token)
                )
                if (token in aliases or expanded_match) and kind not in columns:
                    columns[kind] = column
        if "quantity" in columns and ("order" in columns or "shipment" in columns):
            return header_row, columns
    return None, {}


def _inspection_source_rows(sheet, start_row: int, max_column: int) -> tuple[int, ...]:
    """Find real inspection details, using Shipment as the business end marker.

    Inspection exports can leave subtotal formulas and scratch calculations far
    below the last detail.  When a Shipment header is available, the last row
    containing a Shipment is the true end and rows without a Shipment are not
    business details.  The old last-non-empty behavior remains as a compatibility
    fallback for older/custom templates that do not expose this column.
    """
    shipment_column = _header_column(sheet, 1, "Shipment")
    if not shipment_column:
        last_row = _last_non_empty_row(sheet, start_row, max_column)
        return tuple(range(start_row, last_row + 1))

    last_row = start_row - 1
    for row in range(sheet.max_row, start_row - 1, -1):
        if _safe_value(sheet, row, shipment_column) not in (None, ""):
            last_row = row
            break
    if last_row < start_row:
        return ()
    return tuple(
        row
        for row in range(start_row, last_row + 1)
        if _safe_value(sheet, row, shipment_column) not in (None, "")
    )


def _display_identifier(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def _append_shipment_record(
    index: dict[tuple[str, str, str], _ShipmentAggregate],
    *,
    date: str,
    target_type: str,
    shipment,
    quantity,
    awb,
    source: str,
) -> bool:
    shipment_key = normalize_identifier(shipment)
    if not date or target_type not in BUSINESS_TYPES or not shipment_key:
        return False
    key = (date, target_type, shipment_key)
    aggregate = index.setdefault(
        key, _ShipmentAggregate(_display_identifier(shipment) or shipment_key)
    )
    aggregate.quantity += _quantity(quantity)
    awb_key = normalize_identifier(awb)
    if awb_key:
        aggregate.awbs.add(awb_key)
        aggregate.awb_labels.add(_display_identifier(awb) or awb_key)
    if source:
        aggregate.sources.add(str(source))
    return True


def _index_shipment_sheet(
    index,
    sheet,
    *,
    header_row: int,
    date: str,
    target_type: str,
    source_name: str,
) -> int:
    shipment_column = _header_column(
        sheet, header_row, "Shipment", "Shipment No", "Shipment Number", "Shipment ID", "Shipment Ref"
    )
    if not shipment_column:
        return 0
    awb_column = _header_column(
        sheet, header_row,
        "AWB", "AWB#", "AWB No", "Tracking", "Tracking No", "Tracking Number",
        "Waybill", "Waybill No", "运单号"
    )
    quantity_column = _header_column(
        sheet, header_row, "QTY", "Quantity", "Packed quantity", "Packed Qty", "Shipment Qty"
    ) or 6
    count = 0
    for row in range(header_row + 1, sheet.max_row + 1):
        shipment = _safe_value(sheet, row, shipment_column)
        if shipment in (None, ""):
            continue
        if _append_shipment_record(
            index,
            date=date,
            target_type=target_type,
            shipment=shipment,
            quantity=_safe_value(sheet, row, quantity_column),
            awb=_safe_value(sheet, row, awb_column) if awb_column else "",
            source=f"{source_name} / {sheet.title} / 第 {row} 行",
        ):
            count += 1
    return count


def _build_shipment_issues(inspect_index, droplist_index) -> tuple[ShipmentIssue, ...]:
    result = []
    keys = sorted(
        set(inspect_index) | set(droplist_index),
        key=lambda item: (_date_sort_key(item[0]), item[1], item[2]),
    )
    for date, target_type, shipment_key in keys:
        inspect = inspect_index.get((date, target_type, shipment_key))
        droplist = droplist_index.get((date, target_type, shipment_key))
        reasons = []
        if inspect is None:
            reasons.append("数据缺失（检验表缺少）")
        elif droplist is None:
            reasons.append("数据缺失（Droplist 缺少）")
        else:
            if inspect.awbs != droplist.awbs:
                reasons.append("运单错误")
            if abs(inspect.quantity - droplist.quantity) >= 1e-9:
                reasons.append("数量不对")
        if not reasons:
            continue
        source = inspect or droplist
        result.append(
            ShipmentIssue(
                date=date,
                target_type=target_type,
                shipment=source.label,
                reason="；".join(reasons),
                inspect_quantity=inspect.quantity if inspect else None,
                droplist_quantity=droplist.quantity if droplist else None,
                inspect_awbs=tuple(sorted(inspect.awb_labels)) if inspect else (),
                droplist_awbs=tuple(sorted(droplist.awb_labels)) if droplist else (),
                inspect_sources=tuple(sorted(inspect.sources)) if inspect else (),
                droplist_sources=tuple(sorted(droplist.sources)) if droplist else (),
            )
        )
    return tuple(result)


def _is_overseas_truck_filename(name: str) -> bool:
    """识别“国外第1车 / 国外出货第一车”等检验表文件名。"""
    stem = Path(str(name or "")).stem
    return bool(
        re.search(
            r"国外\s*(?:出货\s*)?第\s*[0-9一二三四五六七八九十百零〇两]+\s*车",
            stem,
            flags=re.IGNORECASE,
        )
    )


def _is_droplist_end_row(
    sheet, row: int, max_column: int, order_column: int = 1, quantity_column: int = 6
) -> bool:
    first = _safe_value(sheet, row, 1)
    if isinstance(first, str):
        folded = first.casefold()
        if "by fed-ex" in folded or "total" in folded or "footer" in folded:
            return True
    order = _safe_value(sheet, row, order_column) if order_column else None
    quantity = _safe_value(sheet, row, quantity_column) if quantity_column else None
    return order in (None, "") and quantity in (None, "")


def _is_droplist_data_sheet(sheet) -> bool:
    """有效明细页按归一化后的订单/Shipment 与数量表头识别。"""
    header_row, _columns = _droplist_header_info(sheet)
    return bool(header_row and sheet.max_row > header_row)


def _copy_column_layout(source_sheet, target_sheet, max_column):
    for column in range(1, max_column + 1):
        letter = get_column_letter(column)
        source = source_sheet.column_dimensions[letter]
        target = target_sheet.column_dimensions[letter]
        if source.width is not None:
            target.width = max(target.width or 0, source.width)
        target.hidden = target.hidden or source.hidden
        target.bestFit = target.bestFit or source.bestFit
        target.outlineLevel = max(target.outlineLevel, source.outlineLevel)


def _append_source_row(source_sheet, source_row, target_sheet, target_row, max_column):
    source_dimension = source_sheet.row_dimensions[source_row]
    target_dimension = target_sheet.row_dimensions[target_row]
    target_dimension.height = source_dimension.height
    target_dimension.hidden = source_dimension.hidden
    target_dimension.outlineLevel = source_dimension.outlineLevel
    target_dimension.collapsed = source_dimension.collapsed
    for column in range(1, max_column + 1):
        source = source_sheet.cell(row=source_row, column=column)
        value = _safe_value(source_sheet, source_row, column)
        if source.data_type == "f" and isinstance(value, str):
            try:
                value = Translator(
                    value,
                    origin=source.coordinate,
                ).translate_formula(get_column_letter(column) + str(target_row))
            except (TypeError, ValueError):
                pass
        target = target_sheet.cell(
            row=target_row,
            column=column,
            value=value,
        )
        _copy_style(source, target)


def _copy_merged_ranges(source_sheet, target_sheet, row_map, max_column):
    """把完整落在已复制行中的合并区域平移到目标表。"""
    for merged in source_sheet.merged_cells.ranges:
        if merged.max_col > max_column:
            continue
        source_rows = list(range(merged.min_row, merged.max_row + 1))
        if not all(row in row_map for row in source_rows):
            continue
        target_rows = [row_map[row] for row in source_rows]
        if target_rows != list(range(target_rows[0], target_rows[0] + len(target_rows))):
            continue
        target_sheet.merge_cells(
            start_row=target_rows[0],
            start_column=merged.min_col,
            end_row=target_rows[-1],
            end_column=merged.max_col,
        )


def _append_metadata_headers(sheet, row, start_column):
    for offset, value in enumerate(
        ("类型", "归总类别", "日期", "来源文件", "映射备注")
    ):
        sheet.cell(row=row, column=start_column + offset, value=value)


def _append_metadata(
    sheet,
    row,
    start_column,
    display_type,
    target_type,
    date,
    source,
    note,
):
    values = (display_type, target_type, date, source, note)
    for offset, value in enumerate(values):
        sheet.cell(row=row, column=start_column + offset, value=value)


def _resolve_date(
    file: Path, root: Optional[Path] = None
) -> tuple[tuple[int, int, int], str]:
    key, label = extract_date_from_name(file.stem)
    if label:
        return key, label
    root = Path(root).resolve() if root else None
    for parent in file.parents:
        key, label = extract_date_from_name(parent.name)
        if label:
            return key, label
        if root is not None:
            try:
                if parent.resolve() == root:
                    break
            except OSError:
                pass
    return (0, 0, 0), ""


def _infer_droplist_category(file: Path, folder: Path, mapped_type: str) -> str:
    try:
        relative = str(file.relative_to(folder))
    except ValueError:
        relative = str(file)
    folded = relative.casefold()
    if "光联" in relative:
        return "光联"
    if "mpo" in folded:
        return "MPO"
    if mapped_type in {"光联", "MPO"}:
        return mapped_type
    return "未识别"


def _droplist_source_label(file: Path, folder: Path, date: str, category: str) -> str:
    try:
        relative = str(file.relative_to(folder))
    except ValueError:
        relative = file.name
    canonical_date = date.replace("/", "-") if date else "日期未知"
    return f"{canonical_date}-{category}｜{relative}"


def _xlsx_files(folder: Path, recursive: bool, excluded: set[Path]) -> list[Path]:
    iterator = folder.rglob("*") if recursive else folder.iterdir()
    files = []
    for file in iterator:
        if not file.is_file() or file.suffix.casefold() not in {".xlsx", ".xlsm"}:
            continue
        if file.name.startswith("~$"):
            continue
        try:
            resolved = file.resolve()
        except OSError:
            resolved = file.absolute()
        if resolved not in excluded:
            files.append(file)
    return files


def _inspection_subtype(file, mapped_name):
    if mapped_name and mapped_name not in {"未识别", *BUSINESS_TYPES}:
        return mapped_name
    name = re.sub(
        r"^\s*(?:(?:20\d{2})[./_-])?\d{1,2}[./_-]\d{1,2}\s*", "", file.stem
    )
    name = re.sub(r"^\s*(?:MPO|光联)\s*", "", name, flags=re.I)
    return name.strip(" _—-") or file.stem


def _merge_inspect(
    folder: Path,
    output_sheet,
    mapper: FilenameMapper,
    excluded: set[Path],
    issues: list[tuple[str, str, str]],
    unrecognized_files: list[Path],
    reference_cache,
    shipment_index,
) -> tuple[
    dict[tuple[str, str], float],
    dict[tuple[str, str, str], float],
    int,
    int,
]:
    files = _xlsx_files(folder, recursive=False, excluded=excluded)
    files.sort(key=lambda file: (_resolve_date(file, folder)[0], file.name.casefold()))
    if not files:
        raise FileNotFoundError("检验表文件夹中没有可处理的 .xlsx 文件")

    totals: dict[tuple[str, str], float] = defaultdict(float)
    display_totals: dict[tuple[str, str, str], float] = defaultdict(float)
    target_row = 1
    # Reserve every source column before metadata is appended. A later source
    # may have an extra real field (e.g. COO in column 43); never truncate it.
    fixed_columns = 0
    for file in files:
        probe = load_workbook(file, read_only=True, data_only=False)
        try:
            source = probe.active
            if source.max_row >= 2:
                fixed_columns = max(fixed_columns, source.max_column)
        finally:
            probe.close()
    data_rows = 0
    processed_files = 0

    for file_index, file in enumerate(files):
        workbook = load_workbook(file, data_only=False)
        source = workbook.active
        max_column = source.max_column
        _copy_column_layout(source, output_sheet, max_column)
        if file_index == 0:
            output_sheet.sheet_view.showGridLines = source.sheet_view.showGridLines
        source_rows = _inspection_source_rows(source, 2, max_column)
        if not source_rows:
            issues.append(("检验表", file.name, "没有数据行"))
            workbook.close()
            continue
        processed_files += 1
        row_map = {}
        if target_row == 1:
            row_map[1] = target_row
            _append_source_row(source, 1, output_sheet, target_row, max_column)
            _append_metadata_headers(output_sheet, target_row, fixed_columns + 1)
            target_row += 1
        if max_column != fixed_columns:
            issues.append(
                ("检验表", file.name, f"列数 {max_column} 与最大列数 {fixed_columns} 不一致；已保留全部原始列")
            )
        for column in range(1, max_column + 1):
            if output_sheet.cell(1, column).value in (None, ""):
                source_header = source.cell(1, column)
                if source_header.value not in (None, ""):
                    target_header = output_sheet.cell(1, column, source_header.value)
                    _copy_style(source_header, target_header)

        match = mapper.match(file.name)
        overseas_truck = _is_overseas_truck_filename(file.name)
        _, date_label = _resolve_date(file, folder)
        filename_category = match.target_type if match.target_type in BUSINESS_TYPES else ""
        if overseas_truck and not filename_category:
            filename_category = "光联"
        decision = classify_business_type(
            structural_category=structure_fingerprint(source),
            samples=sample_identifiers(source),
            references=reference_cache.get(date_label, {}),
            filename_category=filename_category,
        )
        comparison_type = decision.category

        display_type = _inspection_subtype(file, str(match.display_type or "").strip())
        mapping_note = match.note
        if overseas_truck and not match.matched:
            mapping_note = "默认规则：国外第…车归类为光联"

        if not decision.confirmed:
            reason = decision.source
            issues.append(("检验表", file.name, reason))
            unrecognized_files.append(file)
        else:
            mapping_note = f"{mapping_note}；{decision.source}（置信度 {decision.confidence:.0%}）".strip("；")
            if filename_category and filename_category != comparison_type:
                mapping_note += "；文件名总类型已按 Droplist 运单更正"
        if not date_label:
            issues.append(("检验表", file.name, "文件名和父文件夹均无法识别日期"))

        shipment_column = _header_column(source, 1, "Shipment")
        awb_column = _header_column(
            source, 1, "AWB", "AWB#", "Tracking", "Tracking Number", "运单号"
        )
        quantity_column = _header_column(
            source, 1, "QTY", "Quantity", "Packed quantity"
        ) or 6

        # Shipment 是检验表真实业务行标识。尾部残留公式、备注和计算值不复制；
        # 明细区域里没有 Shipment 的空白/说明行同样不产生输出空行。
        for source_row in source_rows:
            row_map[source_row] = target_row
            _append_source_row(
                source,
                source_row,
                output_sheet,
                target_row,
                max_column,
            )
            _append_metadata(
                output_sheet,
                target_row,
                fixed_columns + 1,
                display_type,
                comparison_type,
                date_label,
                file.name,
                mapping_note,
            )
            quantity = _quantity(_safe_value(source, source_row, 6))
            if comparison_type in {"光联", "MPO"}:
                totals[(date_label, comparison_type)] += quantity
                display_totals[(date_label, display_type, comparison_type)] += quantity
            if shipment_column:
                _append_shipment_record(
                    shipment_index,
                    date=date_label,
                    target_type=comparison_type,
                    shipment=_safe_value(source, source_row, shipment_column),
                    quantity=_safe_value(source, source_row, quantity_column),
                    awb=_safe_value(source, source_row, awb_column) if awb_column else "",
                    source=f"{file.name} / 第 {source_row} 行",
                )
            target_row += 1
            data_rows += 1
        _copy_merged_ranges(source, output_sheet, row_map, max_column)
        workbook.close()

    return totals, display_totals, processed_files, data_rows


def _merge_droplist(
    folder: Path,
    output_sheet,
    mapper: FilenameMapper,
    excluded: set[Path],
    issues: list[tuple[str, str, str]],
    unrecognized_files: list[Path],
    reference_cache,
    shipment_index,
) -> tuple[dict[tuple[str, str], float], int, int, tuple[DroplistSheetCheck, ...]]:
    candidates = _xlsx_files(folder, recursive=True, excluded=excluded)
    files = [
        file for file in candidates
        if file.stem.casefold().startswith("drop shipment list")
    ]
    files.sort(key=lambda file: (_resolve_date(file, folder)[0], file.name.casefold()))
    if not files:
        raise FileNotFoundError("Droplist 文件夹中没有有效的 Drop shipment list 文件")

    totals: dict[tuple[str, str], float] = defaultdict(float)
    target_row = 1
    layouts = {}
    fixed_columns = 0
    for file in files:
        probe = load_workbook(file, data_only=False, read_only=False)
        try:
            for source in probe.worksheets[1:]:
                normalized_name = source.title.strip().casefold()
                if normalized_name == "address" or re.fullmatch(r"sheet\s*\d*", normalized_name):
                    continue
                header_row, columns = _droplist_header_info(source)
                if header_row:
                    layouts[(file.resolve(), source.title)] = (header_row, columns, source.max_column)
                    fixed_columns = max(fixed_columns, source.max_column)
        finally:
            probe.close()
    data_rows = 0
    processed_files = 0
    sheet_checks = []
    header_written = False

    for file in files:
        workbook = load_workbook(file, data_only=False)
        original_relative = str(file.relative_to(folder))
        match = mapper.match(file.name)
        comparison_type = _infer_droplist_category(
            file, folder, match.target_type
        )
        _, date_label = _resolve_date(file, folder)
        source_label = _droplist_source_label(
            file, folder, date_label, comparison_type
        )
        if not date_label:
            issues.append(("Droplist", original_relative, "文件名和祖先文件夹均无法识别日期"))
        if comparison_type not in {"光联", "MPO"}:
            issues.append(("Droplist", original_relative, "无法确认归总类别；未计入光联或 MPO"))
            unrecognized_files.append(file)

        # The first sheet is the Droplist consolidated view (Shipment in J in
        # the supplied business files).  Use it once as the canonical Shipment
        # reconciliation source; detail sheets contain the same rows again.
        summary_sheet = workbook.worksheets[0]
        summary_header, _summary_columns = _droplist_header_info(summary_sheet)
        summary_header = summary_header or 3
        summary_indexed = _index_shipment_sheet(
            shipment_index,
            summary_sheet,
            header_row=summary_header,
            date=date_label,
            target_type=comparison_type,
            source_name=original_relative,
        )
        sheet_checks.append(DroplistSheetCheck(
            original_relative,
            summary_sheet.title,
            "总表" if summary_indexed else "无Shipment明细",
            summary_indexed,
            "该表只参与 Shipment 核对，不重复并入明细" if summary_indexed else "总表未识别到 Shipment 列",
        ))

        file_rows = 0
        candidate_sheet_count = 0
        for sheet_name in workbook.sheetnames[1:]:
            normalized_name = sheet_name.strip().casefold()
            if normalized_name == "address" or re.fullmatch(r"sheet\s*\d*", normalized_name):
                sheet_checks.append(DroplistSheetCheck(
                    original_relative, sheet_name, "辅助页", 0, "按工作表名称跳过"
                ))
                continue
            source = workbook[sheet_name]
            layout = layouts.get((file.resolve(), sheet_name))
            if not layout:
                sheet_checks.append(DroplistSheetCheck(
                    original_relative, sheet_name, "未识别", 0,
                    "前 8 行未找到订单/Shipment 与数量列；请检查此 Sheet 的表头",
                ))
                issues.append((
                    "Droplist", f"{original_relative} / {sheet_name}",
                    "Sheet 表头未识别：需包含 S/O 或 Shipment 类字段及 QTY/Quantity 类字段",
                ))
                continue
            header_row, header_columns, max_column = layout
            candidate_sheet_count += 1
            tracking_columns = identifier_columns(source, header_row=header_row)
            _copy_column_layout(source, output_sheet, max_column)
            row_map = {}
            if not header_written:
                row_map[header_row] = target_row
                _append_source_row(source, header_row, output_sheet, target_row, fixed_columns)
                _append_metadata_headers(output_sheet, target_row, fixed_columns + 1)
                target_row += 1
                header_written = True
            if max_column != fixed_columns:
                issues.append(
                    ("Droplist", f"{source_label} / {sheet_name}", f"列数 {max_column} 与统一列数 {fixed_columns} 不一致；已按表头行合并")
                )
            for column in range(1, max_column + 1):
                if output_sheet.cell(1, column).value in (None, ""):
                    header_cell = source.cell(header_row, column)
                    if header_cell.value not in (None, ""):
                        target_header = output_sheet.cell(1, column, header_cell.value)
                        _copy_style(header_cell, target_header)
            file_sheet_rows = 0

            for source_row in range(header_row + 1, source.max_row + 1):
                if _is_droplist_end_row(
                    source, source_row, max_column,
                    header_columns.get("order") or header_columns.get("shipment"),
                    header_columns.get("quantity"),
                ):
                    break
                row_map[source_row] = target_row
                _append_source_row(
                    source,
                    source_row,
                    output_sheet,
                    target_row,
                    min(max_column, fixed_columns),
                )
                _append_metadata(
                    output_sheet,
                    target_row,
                    fixed_columns + 1,
                    comparison_type,
                    comparison_type,
                    date_label,
                    source_label,
                    match.note,
                )
                if comparison_type in {"光联", "MPO"}:
                    if date_label:
                        for column in tracking_columns:
                            identifier = normalize_identifier(_safe_value(source, source_row, column))
                            if len(identifier) >= 3:
                                reference_cache[date_label][comparison_type].add(identifier)
                    totals[(date_label, comparison_type)] += _quantity(
                        _safe_value(source, source_row, header_columns["quantity"])
                    )
                if not summary_indexed:
                    shipment_column = _header_column(
                        source, header_row, "Shipment", "Shipment No", "Shipment Number", "Shipment ID"
                    )
                    awb_column = _header_column(
                        source, header_row,
                        "AWB", "AWB#", "Tracking", "Tracking Number", "运单号", "Waybill", "Waybill No"
                    )
                    if shipment_column:
                        _append_shipment_record(
                            shipment_index,
                            date=date_label,
                            target_type=comparison_type,
                            shipment=_safe_value(source, source_row, shipment_column),
                            quantity=_safe_value(source, source_row, header_columns["quantity"]),
                            awb=_safe_value(source, source_row, awb_column) if awb_column else "",
                            source=f"{original_relative} / {sheet_name} / 第 {source_row} 行",
                        )
                target_row += 1
                data_rows += 1
                file_rows += 1
                file_sheet_rows += 1
            _copy_merged_ranges(source, output_sheet, row_map, fixed_columns)
            sheet_checks.append(DroplistSheetCheck(
                original_relative,
                sheet_name,
                "通过" if file_sheet_rows else "无数据",
                file_sheet_rows,
                f"识别到第 {header_row} 行表头；字段：订单/Shipment、数量",
            ))
        if not file_rows:
            issues.append(("Droplist", source_label, "没有有效数据行"))
        else:
            processed_files += 1
        if not candidate_sheet_count:
            issues.append(("Droplist", source_label, "未找到可识别的订单/Shipment 与数量表头明细页"))
        workbook.close()

    return totals, processed_files, data_rows, tuple(sheet_checks)


def _date_sort_key(label: str):
    # Display labels use slashes (2026/9/22); Path would otherwise interpret
    # them as directories and keep only the final day component.
    return extract_date_from_name(str(label or "").replace("/", "."))[0]


def _build_reconcile_rows(
    inspect_totals,
    droplist_totals,
    inspect_enabled: bool = True,
    droplist_enabled: bool = True,
    shipment_issues: tuple[ShipmentIssue, ...] = (),
) -> tuple[ReconcileRow, ...]:
    rows = []
    issues_by_group = defaultdict(list)
    for issue in shipment_issues:
        issues_by_group[(issue.date, issue.target_type)].append(issue)
    keys = sorted(
        {
            key for key in set(inspect_totals) | set(droplist_totals)
            if key[1] in {"光联", "MPO"}
        },
        key=lambda item: (_date_sort_key(item[0]), item[1]),
    )
    for date, target_type in keys:
        inspect = inspect_totals.get((date, target_type))
        droplist = droplist_totals.get((date, target_type))
        difference = inspect - droplist if inspect is not None and droplist is not None else None
        if not inspect_enabled:
            result = "仅 Droplist 统计"
        elif not droplist_enabled:
            result = "仅检验表统计"
        elif (date, target_type) not in inspect_totals:
            result = "检验表缺少数据"
        elif (date, target_type) not in droplist_totals:
            result = "Droplist 缺少数据"
        elif abs(difference) < 1e-9:
            result = "明细异常" if issues_by_group[(date, target_type)] else "一致"
        else:
            result = "不一致"
        rows.append(ReconcileRow(
            date,
            target_type,
            inspect,
            droplist,
            difference,
            result,
            tuple(issues_by_group[(date, target_type)]),
        ))
    return tuple(rows)


def _style_output(workbook) -> None:
    dark_fill = PatternFill("solid", fgColor="173F5F")
    light_fill = PatternFill("solid", fgColor="EAF2F7")
    # 合并明细页保留源文件格式；只格式化本程序新建的汇总和异常页。
    for sheet_name in ("类型箱数", "核对汇总", "Shipment异常", "异常文件", "Droplist自检"):
        if sheet_name not in workbook.sheetnames:
            continue
        sheet = workbook[sheet_name]
        sheet.sheet_view.showGridLines = False
        sheet.freeze_panes = "A2" if sheet.max_row > 1 else None
        for cell in sheet[1]:
            cell.fill = dark_fill
            cell.font = Font(color="FFFFFF", bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.auto_filter.ref = sheet.dimensions if sheet.max_row > 1 else None
        for column_cells in sheet.columns:
            values = [str(cell.value or "") for cell in column_cells[:200]]
            visual_lengths = [sum(
                2 if unicodedata.east_asian_width(char) in {"F", "W"} else 1
                for char in value
            ) for value in values]
            width = min(max(max(visual_lengths, default=8) + 3, 12), 48)
            sheet.column_dimensions[column_cells[0].column_letter].width = width

    if "核对汇总" not in workbook.sheetnames:
        return
    summary = workbook["核对汇总"]
    for row in range(2, summary.max_row + 1):
        for column in (3, 4, 5):
            cell = summary.cell(row, column)
            value = cell.value
            cell.number_format = (
                "#,##0" if isinstance(value, (int, float)) and float(value).is_integer()
                else "#,##0.00"
            )
        if summary.cell(row, 6).value == "一致":
            summary.cell(row, 6).fill = PatternFill("solid", fgColor="E8F6EE")
        else:
            summary.cell(row, 6).fill = PatternFill("solid", fgColor="FFF0E0")
    if summary.max_row > 1:
        for cell in summary[summary.max_row]:
            if cell.row > 1 and cell.value == "总计":
                cell.fill = light_fill


def merge_and_reconcile_excel(
    inspect_folder: Optional[Path],
    droplist_folder: Optional[Path],
    output_dir: Path,
    mapping_rules: Iterable[FilenameMappingRule],
    progress_callback: ProgressCallback = None,
) -> ExcelReconcileResult:
    from modules.runtime_access import require_full_feature
    require_full_feature()
    inspect_folder = Path(inspect_folder) if inspect_folder else None
    droplist_folder = Path(droplist_folder) if droplist_folder else None
    output_dir = Path(output_dir)
    if inspect_folder is None and droplist_folder is None:
        raise ValueError("检验表文件夹和 Droplist 文件夹至少选择一个")
    if inspect_folder is not None and not inspect_folder.is_dir():
        raise NotADirectoryError(f"检验表文件夹不存在：{inspect_folder}")
    if droplist_folder is not None and not droplist_folder.is_dir():
        raise NotADirectoryError(f"Droplist 文件夹不存在：{droplist_folder}")

    output_dir.mkdir(parents=True, exist_ok=True)
    inspect_output_file = output_dir / "合并检验表.xlsx" if inspect_folder else None
    droplist_output_file = output_dir / "合并Droplist.xlsx" if droplist_folder else None
    excluded = {
        path.resolve()
        for path in (inspect_output_file, droplist_output_file)
        if path is not None
    }
    mapper = FilenameMapper(mapping_rules)
    issues: list[tuple[str, str, str]] = []
    unrecognized_files: list[Path] = []
    reference_cache = defaultdict(lambda: {category: set() for category in BUSINESS_TYPES})
    inspect_shipment_index: dict[tuple[str, str, str], _ShipmentAggregate] = {}
    droplist_shipment_index: dict[tuple[str, str, str], _ShipmentAggregate] = {}

    inspect_workbook = Workbook() if inspect_folder else None
    droplist_workbook = Workbook() if droplist_folder else None
    inspect_totals, display_totals, inspect_files, inspect_rows = {}, {}, 0, 0
    droplist_totals, droplist_files, droplist_rows = {}, 0, 0
    droplist_sheet_checks = ()
    if droplist_workbook is not None:
        droplist_sheet = droplist_workbook.active
        droplist_sheet.title = "合并Droplist"
        droplist_totals, droplist_files, droplist_rows, droplist_sheet_checks = _merge_droplist(
            droplist_folder, droplist_sheet, mapper, excluded, issues,
            unrecognized_files, reference_cache, droplist_shipment_index
        )
    if inspect_workbook is not None:
        inspect_sheet = inspect_workbook.active
        inspect_sheet.title = "合并检验表"
        inspect_totals, display_totals, inspect_files, inspect_rows = _merge_inspect(
            inspect_folder, inspect_sheet, mapper, excluded, issues,
            unrecognized_files, reference_cache, inspect_shipment_index
        )
    if progress_callback:
        progress_callback(45)
    if progress_callback:
        progress_callback(80)

    shipment_issues = (
        _build_shipment_issues(inspect_shipment_index, droplist_shipment_index)
        if inspect_folder is not None and droplist_folder is not None
        else ()
    )
    rows = _build_reconcile_rows(
        inspect_totals,
        droplist_totals,
        inspect_enabled=inspect_folder is not None,
        droplist_enabled=droplist_folder is not None,
        shipment_issues=shipment_issues,
    )
    if inspect_folder is not None and droplist_folder is not None:
        for row in rows:
            if row.result in {"检验表缺少数据", "Droplist 缺少数据"}:
                issues.append(("核对", f"{row.date} / {row.target_type}", row.result + "；请检查源文件是否齐全或映射是否正确"))
    if inspect_workbook is not None:
        type_sheet = inspect_workbook.create_sheet("类型箱数")
        type_sheet.append(("日期", "类型", "箱数", "归总类别"))
        for (date, display_type, target_type), quantity in sorted(
            display_totals.items(),
            key=lambda item: (_date_sort_key(item[0][0]), item[0][1], item[0][2]),
        ):
            type_sheet.append((date, display_type, quantity, target_type))

    summary_workbook = inspect_workbook or droplist_workbook
    summary_sheet = summary_workbook.create_sheet("核对汇总")
    summary_sheet.append(("日期", "类型", "检验表数量", "Droplist数量", "差异", "结果"))
    for row in rows:
        summary_sheet.append(
            (
                row.date,
                row.target_type,
                row.inspect_quantity,
                row.droplist_quantity,
                row.difference,
                row.result,
            )
        )

    if shipment_issues:
        shipment_sheet = summary_workbook.create_sheet("Shipment异常")
        shipment_sheet.append((
            "日期", "类型", "Shipment", "原因", "检验表数量", "Droplist数量",
            "检验表运单", "Droplist运单", "检验表来源", "Droplist来源",
        ))
        for issue in shipment_issues:
            shipment_sheet.append((
                issue.date,
                issue.target_type,
                issue.shipment,
                issue.reason,
                issue.inspect_quantity,
                issue.droplist_quantity,
                "、".join(issue.inspect_awbs),
                "、".join(issue.droplist_awbs),
                "；".join(issue.inspect_sources),
                "；".join(issue.droplist_sources),
            ))

    if droplist_workbook is not None:
        check_sheet = droplist_workbook.create_sheet("Droplist自检")
        check_sheet.append(("来源文件", "Sheet", "结果", "合并行数", "检查说明"))
        for check in droplist_sheet_checks:
            check_sheet.append((
                check.source_file, check.sheet, check.status, check.rows, check.detail
            ))

    issue_sheet = summary_workbook.create_sheet("异常文件")
    issue_sheet.append(("来源", "文件", "问题"))
    for issue in issues:
        issue_sheet.append(issue)

    _style_output(summary_workbook)
    if droplist_workbook is not None and droplist_workbook is not summary_workbook:
        _style_output(droplist_workbook)
    if inspect_workbook is not None:
        inspect_workbook.save(inspect_output_file)
    if droplist_workbook is not None:
        droplist_workbook.save(droplist_output_file)
    if progress_callback:
        progress_callback(100)

    return ExcelReconcileResult(
        inspect_output_file=inspect_output_file,
        droplist_output_file=droplist_output_file,
        inspect_files=inspect_files,
        droplist_files=droplist_files,
        inspect_rows=inspect_rows,
        droplist_rows=droplist_rows,
        rows=rows,
        issues=tuple(issues),
        unrecognized_files=tuple(dict.fromkeys(unrecognized_files)),
        shipment_issues=shipment_issues,
        droplist_sheet_checks=droplist_sheet_checks,
    )
