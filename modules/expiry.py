"""Check the local calendar before any UI, diagnostic option or network request."""
from datetime import date
from pathlib import Path
import subprocess
import sys

EXPIRES = date(2027, 7, 15)
PRODUCT = "ShipmentTrackFull140"
TITLE = "Shipment Track 1.4.0"
EXE = "Shipment Track.exe"
RUNTIME = "1.4.0"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + PRODUCT


def request_uninstall():
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        folder, kind = winreg.QueryValueEx(key, "InstallLocation")
    root = Path(folder)
    remover = root / "Uninstall.exe"
    if (kind != winreg.REG_SZ or not root.is_absolute()
            or Path(sys.executable).resolve() != (root / EXE).resolve()
            or not remover.is_file() or remover.is_symlink()
            or remover.resolve().parent != root.resolve()):
        raise OSError("Invalid installation")
    subprocess.Popen([str(remover), "/EXPIRED"], cwd=root.parent)


def stop_if_expired():
    if date.today() < EXPIRES:
        return False
    if getattr(sys, "frozen", False):
        try:
            request_uninstall()
        except (OSError, ValueError, TypeError):
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"本版本已到期，无法启动卸载。请在 Windows 已安装的应用中卸载 {TITLE}。",
                TITLE, 0x30)
    return True
