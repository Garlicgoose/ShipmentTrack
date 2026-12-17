import json
import hashlib
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PackagingConfigTests(unittest.TestCase):
    def test_installer_welcome_uses_standard_text(self):
        source = (ROOT / "installer.nsi").read_text("utf-8-sig")
        welcome = next(line for line in source.splitlines() if line.startswith("!define MUI_WELCOMEPAGE_TEXT "))
        self.assertIn("按向导完成安装", welcome)
        for word in ("LIMIT", "2027", "到期", "自动卸载", "不能使用"):
            self.assertNotIn(word, welcome)
        guide = (ROOT / "使用说明.txt").read_text("utf8")
        self.assertNotRegex(guide, r"2027.?年|2027-")


    def test_exe_installer_removes_only_listed_files(self):
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertIn("package_exe.py", script)
        self.assertNotIn("package_msi", script)
        installer = (ROOT / "installer.nsi").read_text("utf-8-sig")
        self.assertIn("WriteUninstaller", installer)
        self.assertNotIn("rmdir /r", installer.lower())
        self.assertIn('!include "remove.nsh"', installer)

    def test_legacy_update_installer_registers_in_place_and_keeps_data(self):
        installer = (ROOT / "installer.nsi").read_text("utf-8-sig")
        self.assertIn('/MIGRATE /D=$EXEDIR', installer)
        self.assertIn('WriteUninstaller', installer)
        self.assertIn('StrCmp $Migration "1" newInstall', installer)
        package = (ROOT / "scripts/package_exe.py").read_text("utf8")
        self.assertIn("legacy_payload_files.json", package)
        self.assertNotIn('Delete "$INSTDIR\\\\data\\\\settings.json"', installer)

    def test_build_does_not_copy_or_bundle_chromium(self):
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertNotIn("copy chromium", script.casefold())
        self.assertNotIn("chrome-win64\\*", script)
        self.assertIn("Edge/Chrome", script)

    def test_build_uses_data_folder_without_machine_id_utility(self):
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertNotIn("GetMachineId", script)
        self.assertNotIn('"machine_id.py"', script)
        self.assertIn('$dataDir = Join-Path $dist "data"', script)
        self.assertIn("输出目录包含运行数据", script)
        self.assertIn("--distpath $distBase", script)

    def test_build_obfuscates_signed_authorization_core(self):
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        spec = (ROOT / "ShipmentTrack.spec").read_text("utf-8")
        self.assertIn('param(', script)
        self.assertIn('[string]$AuthorizationRoot = ""', script)
        self.assertIn('$env:SHIPMENTTRACK_AUTHORIZATION_SOURCE', script)
        self.assertIn('Join-Path $authorizationSource "authorization"', script)
        self.assertIn("pyarmor gen -O $authObfuscated -r license.py $authorizationPackage", script)
        self.assertIn('$authRuntime = Join-Path $PSScriptRoot "build\\auth_runtime"', script)
        self.assertIn('"pyarmor_runtime_000000"', script)
        self.assertIn('Path("build/auth_obfuscated").resolve()', spec)
        self.assertIn('Path("build/auth_runtime").resolve()', spec)
        self.assertIn('"SHIPMENTTRACK_AUTHORIZATION_SOURCE"', spec)
        self.assertIn('authorization_source / "authorization" / "__init__.py"', spec)
        self.assertIn(
            'pathex=[str(auth_runtime), str(authorization_source), "."]', spec
        )
        for module_name in (
            '"license"',
            '"authorization"',
            '"authorization.admin"',
            '"authorization.machine_id"',
            '"authorization.verifier"',
        ):
            self.assertIn(module_name, spec)
        self.assertIn('name.startswith("authorization.")', spec)
        self.assertIn('auth_obfuscated / "authorization"', spec)
        self.assertIn('"pyarmor_runtime_000000"', spec)

    def test_spec_excludes_personal_asset_and_heavy_optional_modules(self):
        spec = (ROOT / "ShipmentTrack.spec").read_text("utf-8")
        self.assertNotIn("assets/github_avatar.jpg", spec)
        self.assertFalse((ROOT / "assets" / "github_avatar.jpg").exists())
        self.assertIn("docs/FILENAME_MAPPING_GUIDE.md", spec)
        self.assertIn('"modules.dhl_module"', spec)
        self.assertIn('"modules.fedex_web_pod"', spec)
        for module in ("pandas", "scipy", "pyarrow", "PySide6.QtWebEngineWidgets"):
            self.assertIn(f'"{module}"', spec)
        self.assertNotIn('"cryptography"', spec)
        self.assertNotIn('"OpenSSL"', spec)
        self.assertIn('_foreign_icu = {"icuuc.dll", "icudt78.dll"}', spec)

    def test_default_mapping_file_is_valid(self):
        mappings = json.loads((ROOT / "filename_mappings.json").read_text("utf-8"))
        self.assertEqual(27, len(mappings))
        self.assertEqual({"光联", "MPO"}, {item["target_type"] for item in mappings})
        self.assertEqual("EI自提", mappings[0]["display_type"])
        self.assertEqual(["光联", "MPO"], [item["target_type"] for item in mappings[-2:]])
        delivery = json.loads(
            (ROOT / "delivery_status_mappings.json").read_text("utf-8")
        )
        self.assertEqual({"DHL": [], "EI": [], "DSV": []}, delivery)

    def test_documentation_describes_real_browser_and_updates(self):
        readme = (ROOT / "README.md").read_text("utf-8")
        guide = (ROOT / "使用说明.txt").read_text("utf-8")
        self.assertIn("Microsoft Edge 或 Google Chrome", readme)
        self.assertIn("不需要另行下载 Chromium", guide)
        self.assertIn("ShipmentTrack 完整版（1.5.0）", readme)
        self.assertIn("一键整理 POD", readme)
        self.assertIn("分别点“保存”", readme)
        self.assertIn("连续模式处理当前队列的全部待办票", readme)
        self.assertIn("FedEx POD 任务中心操作", readme)
        self.assertIn("自动分段下载", readme)
        self.assertIn("自动下载遇到任何失败会暂停当前票", readme)
        self.assertNotIn("冷却 3 小时", readme)
        self.assertIn("结果操作", readme)
        self.assertIn("运行日志", readme)
        self.assertIn("不会移动、删除或重命名来源文件夹", readme)
        self.assertIn("工具栏覆盖表格", readme)
        self.assertIn("置顶开关默认关闭", readme)
        self.assertIn("真实 Microsoft Edge", readme)
        self.assertIn("分别设置 0%–100%", readme)
        self.assertIn("合并检验表.xlsx", readme)
        self.assertIn("归总类别只允许光联或 MPO", readme)
        self.assertIn("统一检查 PDF 有效性", readme)
        self.assertIn("跟踪与 Excel 合并使用独立后台任务", readme)
        self.assertIn("默认 `Sheet1` 和空表不计入合并数量", readme)
        self.assertIn("delivery_status_mappings.json", readme)
        self.assertIn("data/settings.json", readme)
        self.assertIn("可任选一侧单独合并", readme)
        self.assertIn("SHA-256", readme)
        self.assertIn("`类型箱数` Sheet", readme)
        self.assertIn("至少一个文件夹", guide)
        self.assertNotIn("GitHub", readme)
        self.assertNotIn("授权", readme)
        self.assertNotIn("GitHub", guide)
        self.assertNotIn("授权", guide)
        authorization = (ROOT / "docs" / "AUTHORIZATION.md").read_text("utf-8")
        self.assertIn("ed25519-private.key", authorization)
        self.assertIn("--revision 2", authorization)
        self.assertIn("PyArmor trial/non-profits", authorization)
        self.assertIn("E:\\python_modules\\authorization", authorization)
        shared_readme = Path("E:/python_modules/authorization/README.md")
        self.assertTrue(shared_readme.is_file())
        self.assertIn("authorization-machine-id", shared_readme.read_text("utf-8"))
        self.assertNotIn("GetMachineId.exe", readme)
        self.assertNotIn("GetMachineId.exe", guide)

    def test_build_fails_loudly_when_pyinstaller_fails(self):
        """回归：PyInstaller 删不掉被占用的 dist 时不能静默交付旧产物。"""
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertIn('throw "PyInstaller build failed."', script)
        self.assertIn('Shipment Track.exe"', script)

    def test_build_refuses_to_overwrite_runtime_data(self):
        """已有设置/机器码属于用户，重建产物必须换空目录。"""
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertIn('[string]$DistRoot = ""', script)
        self.assertIn("输出目录包含运行数据", script)
        for name in ("settings.json", "machine_id", "authorization.cache", "authorization.revision"):
            self.assertIn(name, script)

    def test_build_trims_unused_runtime_files(self):
        script = (ROOT / "build.ps1").read_text("utf-8-sig")
        self.assertIn('scripts\\trim_dist.py', script)
        self.assertIn("-dist $dist", script)
        trim = (ROOT / "scripts" / "trim_dist.py").read_text("utf-8")
        # 裁剪必须有依赖表保护：仍被引用的文件不能删
        self.assertIn("collect_all_imports", trim)
        self.assertIn("PySide6/translations", trim)
        self.assertIn("playwright/driver/package/lib/vite", trim)

    def test_packaged_app_has_offline_smoke_mode(self):
        main_source = (ROOT / "main.py").read_text("utf-8")
        self.assertIn('"--smoke-test"', main_source)
        for module_name in (
            '"license"',
            '"authorization"',
            '"authorization.admin"',
            '"authorization.machine_id"',
            '"authorization.verifier"',
        ):
            self.assertIn(module_name, main_source)
        self.assertIn("QPixmap(resource).isNull()", main_source)
        self.assertIn('"modules.pod_audit"', main_source)
        self.assertIn('"modules.fedex_web_pod"', main_source)
        self.assertIn('"modules.fedex_manual_pod"', main_source)
        self.assertIn('"modules.fedex_pod_queue"', main_source)
        self.assertIn('"modules.fedex_pod_auto"', main_source)
        self.assertIn('"modules.fedex_pod_segmented"', main_source)
        self.assertIn('"modules.excel_reconcile"', main_source)

    def test_dependencies_are_pinned_without_pandas(self):
        requirements = (ROOT / "requirements.txt").read_text("utf-8")
        for package in (
            "PySide6", "playwright", "openpyxl", "requests", "pypdf",
            "cryptography", "pyarmor", "pyinstaller",
        ):
            self.assertRegex(requirements, rf"(?mi)^{package}==")
        self.assertNotRegex(requirements, r"(?mi)^pandas(?:==|>=)")

    def test_runtime_status_cache_is_not_committed(self):
        ignore = (ROOT / ".gitignore").read_text("utf-8")
        self.assertIn("data/", ignore)
        self.assertIn("modules/fedex_status_cache.json", ignore)

    def test_published_update_manifest_matches_executable_and_app_version(self):
        manifest = json.loads((ROOT / "release" / "update.json").read_text("utf-8"))
        executable = ROOT / "release" / "Shipment Track.exe"
        main_source = (ROOT / "modules" / "app_updater.py").read_text("utf-8")
        self.assertTrue(executable.is_file())
        current = re.search(r'^CURRENT_VERSION = "([^"]+)"', main_source, re.MULTILINE)
        self.assertIsNotNone(current)
        current_version = tuple(map(int, current.group(1).split(".")))
        published_version = tuple(map(int, manifest["version"].split(".")))
        self.assertLessEqual(published_version, current_version)
        if published_version == current_version:
            sums = (ROOT / "release/1.5.0-SHA256SUMS.txt").read_text("utf8").split()
            self.assertEqual([manifest["sha256"], "ShipmentTrack-1.5.0-Setup-x64.exe"], sums)
            self.assertEqual(
                "https://raw.githubusercontent.com/Garlicgoose/ShipmentTrack/v1.5.0-raw-r3-20261217/release/Shipment%20Track.exe",
                manifest["exe_url"],
            )
            self.assertEqual(manifest["sha256"], hashlib.sha256(executable.read_bytes()).hexdigest())
            self.assertEqual([], manifest["notes"])


if __name__ == "__main__":
    unittest.main()
