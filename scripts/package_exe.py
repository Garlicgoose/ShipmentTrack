"""Compile a per-user EXE and its exact removal list from a clean PyInstaller tree."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from modules.expiry import EXE, EXPIRES, PRODUCT, RUNTIME, TITLE, KEY
from modules.runtime_bridge import _SHA


def package(dist, compiler):
    dist = Path(dist).resolve(strict=True)
    app = dist / EXE
    if not app.is_file() or not (dist / "_internal").is_dir() or (dist / "data").exists():
        raise ValueError("Expected a clean frozen application without runtime data")
    files = [app] + sorted(p for p in (dist / "_internal").rglob("*") if p.is_file())
    output = dist.parent / ("ShipmentTrack-1.5.0-Setup-x64.exe")
    params = dict(APP=EXE, TITLE=TITLE, PRODUCT=PRODUCT, KEY=KEY, VERSION="1.5.0",
                  LIMIT=EXPIRES.isoformat(), APPICON=ROOT / "assets/app_icon.ico", OUTPUT=output)
    install, remove, dirs = [], [], set()
    for path in files:
        if not path.resolve().is_relative_to(dist) or "$" in str(path):
            raise ValueError(path)
        rel = path.relative_to(dist)
        install.extend([f'SetOutPath "$INSTDIR\\{rel.parent}"', f'File "{path}"'])
        if path != app:
            remove.append(rel)
    remove.extend([Path("data/runtime") / RUNTIME / "workflow.py",
                   Path("data/module-backups") / RUNTIME / (_SHA + ".bin")])
    for name in json.loads((ROOT / "scripts/legacy_payload_files.json").read_text("utf8")):
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or path.parts[0] != "_internal":
            raise ValueError("Invalid legacy file")
        if name.endswith("/"):
            dirs.add(path)
            dirs.update(parent for parent in path.parents if parent != Path("."))
            continue
        if path not in remove:
            remove.append(path)
    for path in remove:
        dirs.update(parent for parent in path.parents if parent != Path("."))
    with TemporaryDirectory(dir=ROOT / "build") as tmp:
        folder = Path(tmp)
        def write(name, lines):
            (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        write("edition.nsh", [f'!define {k} "{v}"' for k, v in params.items()])
        write("files.nsh", install)
        write("remove.nsh", [f'Delete "$INSTDIR\\{p}"' for p in remove])
        write("folders.nsh", [f'RMDir "$INSTDIR\\{p}"' for p in sorted(dirs, key=lambda p: (len(p.parts), str(p)), reverse=True)])
        (folder / "setup.nsi").write_bytes((ROOT / "installer.nsi").read_bytes())
        subprocess.run([compiler, "/V2", str(folder / "setup.nsi")], check=True)
    print(output)


if __name__ == "__main__":
    package(*sys.argv[1:])
