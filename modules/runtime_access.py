"""Business request boundaries; the full workspace has no pacing delay."""
import sys
import threading
import time


def require_ready():
    if not getattr(sys, 'frozen', False):
        return
    import license
    ok, _state, error = license.revalidate_session(license.get_current_machine_id())
    if not ok:
        raise PermissionError(error or '当前操作无法完成，请稍后重试。')


def workspace():
    import license
    return license._verifier.workspace


def require_full_feature():
    require_ready()
    if getattr(sys, 'frozen', False) and workspace() != 0:
        raise PermissionError('当前操作无法完成，请稍后重试。')


class RequestPacer:
    def __init__(self, clock=time.monotonic, wait=time.sleep):
        self._clock, self._wait = clock, wait
        self._lock = threading.Lock()
        self._previous = {}

    def before(self, category, cancelled=None):
        require_ready()
        if workspace() == 0:
            return
        cancelled = cancelled or (lambda: False)
        with self._lock:
            if cancelled():
                raise InterruptedError('操作已取消')
            previous = self._previous.get(category)
            while previous is not None and self._clock() - previous < 2.0:
                if cancelled():
                    raise InterruptedError('操作已取消')
                require_ready()
                self._wait(min(.1, 2.0 - (self._clock() - previous)))
            self._previous[category] = self._clock()


_pacer = RequestPacer()


def before_request(category):
    def cancelled():
        try:
            from PySide6.QtCore import QThread
            return QThread.currentThread().isInterruptionRequested()
        except Exception:
            return False
    _pacer.before(category, cancelled=cancelled)
