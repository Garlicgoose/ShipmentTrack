"""Online signed policy with memory-only leases and protected rollback state."""
import hashlib
import json
import threading
import uuid
from pathlib import Path
import ssl
import time
import urllib.request
from authorization import SignedLicenseVerifier, VerificationResult, verify_signed_manifest, canonical_payload, machine_digest
from authorization.verifier import ManifestError
from .device_rules import resolve_mode, valid_entry


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise OSError('request unavailable')


def fetch_online(url, timeout, app_id):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    request = urllib.request.Request(url + ('&' if '?' in url else '?') + 'checked=' + str(time.time_ns()),
        headers={'Cache-Control': 'no-cache, no-store', 'User-Agent': 'ShipmentTrack/Final'})
    with opener.open(request, timeout=min(float(timeout), 10)) as response:
        if response.status != 200:
            raise OSError('request unavailable')
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ManifestError('document too large')
    return raw


class OnlineVerifier(SignedLicenseVerifier):
    def __init__(self, config, *, revision_file, **kwargs):
        super().__init__(config, **kwargs)
        self.revision_file = Path(revision_file)
        self._state_lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._checked = None
        self._result = VerificationResult(False, 'unavailable', config.generic_error)
        self._bound_digest = ''
        self._memory_revision = 0
        self._memory_hash = None

    def _read_revision(self):
        try:
            raw = self.revision_file.read_bytes()
        except FileNotFoundError:
            return self._memory_revision, self._memory_hash
        record = json.loads(self._unprotector(raw))
        if type(record.get('revision')) is not int or record['revision'] < 1:
            raise ManifestError('invalid revision state')
        return record['revision'], record.get('payload_sha256')

    def _read_highest_revision(self):
        return self._read_revision()[0]

    def _authorize_document(self, raw, machine):
        if len(raw) > 65536:
            raise ManifestError('document too large')
        document = json.loads(raw)
        payload = verify_signed_manifest(raw, self.config.public_key_b64)
        if (set(document) != {'payload', 'signature'} or set(payload) != {'schema', 'revision', 'issued_at', 'global_enabled', 'machines'}
                or type(payload['schema']) is not int or type(payload['revision']) is not int
                or not payload['issued_at'].strip() or any(not valid_entry(key) or type(value) is not bool for key, value in payload['machines'].items())):
            raise ManifestError('invalid policy')
        digest = hashlib.sha256(canonical_payload(payload)).hexdigest()
        revision = payload['revision']
        highest, old_hash = self._read_revision()
        if revision < max(highest, self._memory_revision) or (revision == highest and old_hash not in (None, digest)):
            raise ManifestError('revision mismatch')
        if revision == self._memory_revision and self._memory_hash not in (None, digest):
            raise ManifestError('revision mismatch')
        self.revision_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.revision_file.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_bytes(self._protector(canonical_payload({'revision': revision, 'payload_sha256': digest})))
            temporary.replace(self.revision_file)
        finally:
            temporary.unlink(missing_ok=True)
        self._memory_revision, self._memory_hash = revision, digest
        self._next_mode = resolve_mode(payload['global_enabled'], payload['machines'], machine_digest(machine), 'shipment')
        return self._next_mode in ('full', 'restricted')

    def verify_if_due(self, machine, force=False):
        with self._state_lock:
            age = None if self._checked is None else self._clock() - self._checked
            if not force and age is not None and 0 <= age < 15 and self._bound_digest == machine_digest(machine):
                return self._result
        with self._refresh_lock:
            try:
                raw = self._fetcher(self.config.manifest_url, self.config.timeout_seconds, self.config.app_id)
                usable = self._authorize_document(raw, machine)
                result = VerificationResult(usable, self._next_mode, None if usable else self.config.generic_error)
            except Exception:
                raw = None
                result = VerificationResult(False, 'unavailable', self.config.generic_error)
            with self._state_lock:
                self._checked, self._result, self._bound_digest = self._clock(), result, machine_digest(machine)
                self._session_document = raw
            return result

    def verify(self, machine):
        return self.verify_if_due(machine, force=True)

    def revalidate_session(self, machine):
        with self._state_lock:
            age = None if self._checked is None else self._clock() - self._checked
            if age is not None and 0 <= age < 45 and self._bound_digest == machine_digest(machine):
                return self._result
        return self.verify_if_due(machine, force=True)

    @property
    def workspace(self):
        with self._state_lock:
            return 1 if self._result.ok and self._result.mode == 'restricted' else 0
