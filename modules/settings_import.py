"""Read settings from a user-selected Shipment Track folder without writing to it."""
import json
from pathlib import Path

from modules.settings_store import DEFAULT_SETTINGS, SECRET_FIELDS, unprotect_secret


def read_document(path):
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("配置文件过大")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def preview_settings(path, store):
    path = Path(path)
    raw = read_document(path)
    if not isinstance(raw, dict) or not raw.keys() & DEFAULT_SETTINGS.keys():
        raise ValueError("请选择 Shipment Track 的 settings.json")
    values = store.load_settings()
    skipped = []
    for key, default in DEFAULT_SETTINGS.items():
        if key not in raw:
            continue
        value = raw[key]
        if type(value) is not type(default):
            raise ValueError("设置格式错误，请检查 " + key)
        if key == "pod_audit_rates":
            for name in default.keys() & value.keys():
                rate = value[name]
                if type(rate) is not int or not 0 <= rate <= 100:
                    raise ValueError("POD 抽查比例必须是 0 到 100 的整数")
                values[key][name] = rate
            continue
        if key in SECRET_FIELDS and value:
            value = unprotect_secret(value)
            if not value:
                skipped.append(key)
                continue
        values[key] = value
    if "browser_path" not in raw and raw.get("chrome_path"):
        values["browser_path"] = raw["chrome_path"]
        values["browser_type"] = "edge" if Path(raw["chrome_path"]).name.lower() == "msedge.exe" else "chrome"
    if values["browser_type"] not in ("edge", "chrome"):
        raise ValueError("浏览器类型无效")
    if "excel_output_dir" in values and not raw.get("excel_output_dir") and raw.get("excel_output_file"):
        values["excel_output_dir"] = str(Path(values["excel_output_file"]).parent)
    statuses = store.load_delivery_statuses()
    source = path.with_name("delivery_status_mappings.json")
    if source.is_file():
        extra = read_document(source)
        if not isinstance(extra, dict):
            raise ValueError("抵达状态文件格式错误")
        for carrier in statuses.keys() & extra.keys():
            entries = extra[carrier]
            if not isinstance(entries, list) or not all(isinstance(v, str) for v in entries):
                raise ValueError("抵达状态格式错误")
            statuses[carrier] = entries
    rules = None
    source = path.with_name("filename_mappings.json")
    if hasattr(store, "load_mappings"):
        rules = store.load_mappings()
        if source.is_file():
            doc = read_document(source)
            if not isinstance(doc, list) or not doc or not all(
                isinstance(row, dict) and isinstance(row.get("pattern"), str)
                and row["pattern"].strip() and row.get("target_type") in ("光联", "MPO")
                and row.get("match_type", "contains") in ("contains", "exact", "regex")
                for row in doc
            ):
                raise ValueError("文件名映射格式错误")
            rules = type(store)(settings_path=path, mappings_path=source).load_mappings()
    return values, statuses, rules, skipped
