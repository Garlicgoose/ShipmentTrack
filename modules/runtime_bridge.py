"""Fixed, verified workflow dispatch module managed by this application."""
import hashlib
import json
from pathlib import Path
import types
import uuid
from authorization.verifier import protect_cache, unprotect_cache
from units import get_data_path

_SOURCE = b'''def run_excel(*args, **kwargs):
    from modules.runtime_access import require_ready, workspace
    require_ready()
    if workspace() == 1:
        from modules.excel_merge import merge_excel_files as execute
    else:
        from modules.excel_reconcile import merge_and_reconcile_excel as execute
    return execute(*args, **kwargs)

def run_tracking(*args, **kwargs):
    from modules.runtime_access import require_ready
    require_ready()
    from modules.tracking_runner import run_tracking as execute
    return execute(*args, **kwargs)
'''
_SHA = hashlib.sha256(_SOURCE).hexdigest()
_loaded = None


def _directory(root, name):
    target = root / name
    target.mkdir(exist_ok=True)
    info = target.lstat()
    if target.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or not target.is_dir():
        raise OSError('当前操作无法完成，请检查安装文件。')
    return target


def _target(root):
    root = Path(root).resolve(); root.mkdir(parents=True, exist_ok=True)
    return _directory(_directory(root, 'runtime'), '1.4.0') / 'workflow.py'


def prepare(root=None):
    global _loaded
    target = _target(root or get_data_path())
    if target.exists():
        if target.is_symlink() or getattr(target.lstat(), 'st_file_attributes', 0) & 0x400 or hashlib.sha256(target.read_bytes()).hexdigest() != _SHA:
            raise OSError('当前操作无法完成，请检查安装文件。')
    else:
        with target.open('xb') as output:
            output.write(_SOURCE)
    if _loaded is None:
        module = types.ModuleType('shipment_workflow')
        exec(compile(_SOURCE, str(target), 'exec'), module.__dict__)
        _loaded = module
    return _loaded


def remove(root=None):
    global _loaded
    root = Path(root or get_data_path()).resolve()
    target = _target(root)
    if not target.exists():
        _loaded = None
        return
    if target.is_symlink() or getattr(target.lstat(), 'st_file_attributes', 0) & 0x400:
        raise OSError('当前操作无法完成，请检查安装文件。')
    data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != _SHA:
        raise OSError('当前操作无法完成，请检查安装文件。')
    backup = _directory(_directory(root, 'module-backups'), '1.4.0') / (_SHA + '.bin')
    if backup.exists():
        if backup.is_symlink() or getattr(backup.lstat(), 'st_file_attributes', 0) & 0x400 or unprotect_cache(backup.read_bytes()) != data:
            raise OSError('当前操作无法完成，请检查安装文件。')
    else:
        encrypted = protect_cache(data)
        if unprotect_cache(encrypted) != data:
            raise OSError('当前操作无法完成，请检查安装文件。')
        with backup.open('xb') as output:
            output.write(encrypted)
        if unprotect_cache(backup.read_bytes()) != data:
            raise OSError('当前操作无法完成，请检查安装文件。')
    target.unlink()
    _loaded = None


def run_excel(*args, **kwargs):
    from modules.runtime_access import require_ready
    require_ready()
    return prepare().run_excel(*args, **kwargs)


def run_tracking(*args, **kwargs):
    from modules.runtime_access import require_ready
    require_ready()
    return prepare().run_tracking(*args, **kwargs)
