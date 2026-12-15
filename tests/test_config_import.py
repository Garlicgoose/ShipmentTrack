from pathlib import Path
import json
from unittest.mock import patch

import pytest

from modules.settings_store import SettingsStore, protect_secret
from modules.settings_import import preview_settings
from modules.pod_audit import choose_pod_samples


def test_dgf_uses_one_dhl_sample_pool(tmp_path):
    proof = tmp_path / 'sample.pdf'
    proof.touch()
    rows = [{"快递公司": carrier, "运单号": carrier, "POD文件": str(proof),
             "is_delivered": True} for carrier in ("DHL", "DGF")]
    assert len(choose_pod_samples(rows, {"DHL": 50})) == 1
    assert not choose_pod_samples(rows, {"DHL": 0})
    sample = choose_pod_samples(rows, {"DHL": 100})
    assert {row["快递公司"] for row, _ in sample} == {"DHL", "DGF"}


def test_cross_edition_import_only_updates_supported_settings(tmp_path):
    store = SettingsStore(settings_path=tmp_path / "target" / "settings.json")
    store.save_settings(dict(store.load_settings(), inspect_input_dir="keep",
                             tracking_ei_password="local", tracking_output_dir="old"))
    before = store.settings_path.read_bytes()
    src = tmp_path / "settings.json"
    data = {"tracking_input_file": "new.xlsx", "tracking_output_dir": "new",
            "tracking_ei_password": "dpapi:invalid", "fedex_api_secret": protect_secret("sample"),
            "pod_audit_rates": {"DHL": 7, "DGF": 99}, "machine_id": "ignore"}
    src.write_text(json.dumps(data), encoding="utf-8-sig")
    (tmp_path / "delivery_status_mappings.json").write_text('{"DHL":["Arrived"]}')
    values, statuses, rules, skipped = preview_settings(src, store)
    assert skipped == ["tracking_ei_password"]
    assert values["tracking_ei_password"] == "local"
    assert values["fedex_api_secret"] == "sample"
    assert values["tracking_output_dir"] == "new"
    assert statuses["DHL"] == ["Arrived"]
    assert values["pod_audit_rates"]["DHL"] == 7
    assert "DGF" not in values["pod_audit_rates"] and "machine_id" not in values
    if hasattr(store, "load_mappings"):
        assert values["inspect_input_dir"] == "keep"
        assert rules == store.load_mappings()
    data["inspect_input_dir"] = "imported"
    src.write_text(json.dumps(data))
    (tmp_path / "filename_mappings.json").write_text('[{"pattern":"Demo","target_type":"MPO"}]')
    values, _, rules, _ = preview_settings(src, store)
    if hasattr(store, "load_mappings"):
        assert rules[0].pattern == "Demo"
        assert values["inspect_input_dir"] == "imported"
    else:
        assert "inspect_input_dir" not in values and rules is None
    assert store.settings_path.read_bytes() == before


def test_invalid_file_leaves_settings_untouched(tmp_path):
    store = SettingsStore(settings_path=tmp_path / "target.json")
    path = tmp_path / "settings.json"
    for doc in ("{", "[]", "{}", '{"tracking_input_file":[]}', '{"pod_audit_rates":{"DHL":999}}'):
        path.write_text(doc)
        with pytest.raises(ValueError):
            preview_settings(path, store)
    assert not store.settings_path.exists()
