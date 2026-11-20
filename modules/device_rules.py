"""Shared deterministic document contract; no network or device side effects."""
import re

MODES = ('remove', 'disabled', 'restricted', 'full')
APPS = ('all', 'cairn', 'shipment')
_DIGEST = r'[0-9a-f]{64}'


def valid_entry(key):
    return isinstance(key, str) and bool(re.fullmatch(
        rf'(?:{_DIGEST}|(?:all|cairn|shipment):(?:{_DIGEST}:)?(?:full|restricted|disabled|remove)|{_DIGEST}:(?:full|restricted|disabled|remove))', key))


def _scope(entries, prefix):
    return next((mode for mode in MODES if entries.get(prefix + mode) is True), None)


def resolve_mode(global_enabled, entries, digest, app):
    # Enrollment is explicit and independent from every global state. Dangling
    # suffixes do not recreate a deleted registration.
    if digest in entries:
        own = _scope(entries, f'{app}:{digest}:') or _scope(entries, f'{digest}:') or _scope(entries, f'all:{digest}:')
        if own == 'remove':
            return own
        if entries[digest] is not True:
            return 'disabled'
        return own or 'full'
    selected = _scope(entries, f'{app}:') or _scope(entries, 'all:') or 'full'
    if selected == 'remove':
        return selected
    return selected if global_enabled is True else 'disabled'
