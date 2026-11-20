# -*- coding: utf-8 -*-
"""Application adapter for the shared signed device-control document."""
from functools import lru_cache
from pathlib import Path
import sys
from authorization import AuthConfig, get_machine_id
from modules.control_runtime import OnlineVerifier, fetch_online
from units import get_data_path

LICENSE_URL = 'https://raw.githubusercontent.com/Garlicgoose/MyWorkTool_License/main/ShipmentTrack_license.json'
PUBLIC_KEY_B64 = 'F7jrPPnCNArA2bVatJ0NM6mMS1pazdkKgQCf/6h2QR0='
DATA_DIR = get_data_path()
CACHE_FILE = Path(DATA_DIR) / 'authorization.cache'
REVISION_FILE = Path(DATA_DIR) / 'authorization.revision'
ONLINE_RECHECK_SECONDS = 30
OFFLINE_GRACE_SECONDS = 0
NEUTRAL_ERROR = '当前操作无法完成，请稍后重试。'


class ShipmentTrackVerifier(OnlineVerifier):
    def __init__(self, config, *, revision_file=REVISION_FILE, **kwargs):
        super().__init__(config, revision_file=revision_file, **kwargs)


def _make_verifier(url=LICENSE_URL):
    return ShipmentTrackVerifier(AuthConfig(manifest_url=url, public_key_b64=PUBLIC_KEY_B64,
        cache_file=CACHE_FILE, app_id='shipment-track', offline_grace_seconds=0,
        timeout_seconds=10, generic_error=NEUTRAL_ERROR), fetcher=fetch_online)


_verifier = _make_verifier()


@lru_cache(maxsize=1)
def get_current_machine_id():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography',
                       0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        value = winreg.QueryValueEx(key, 'MachineGuid')[0]
    if not isinstance(value, str) or not value.strip():
        raise OSError(NEUTRAL_ERROR)
    return value.strip().lower()


def verify(machine_code, url=None, force=False):
    verifier = _verifier if url is None else _make_verifier(url)
    result = verifier.verify_if_due(machine_code, force=force) if force else verifier.verify_if_due(machine_code)
    if getattr(sys, 'frozen', False):
        try:
            from modules import runtime_bridge
            if result.ok:
                runtime_bridge.prepare()
            elif result.mode == 'remove':
                runtime_bridge.remove()
        except Exception:
            from authorization import VerificationResult
            result = VerificationResult(False, 'unavailable', NEUTRAL_ERROR)
            with verifier._state_lock:
                verifier._result = result
    return result.ok, result.mode, result.error


def revalidate_session(machine_code):
    result = _verifier.revalidate_session(machine_code)
    return result.ok, result.mode, result.error
