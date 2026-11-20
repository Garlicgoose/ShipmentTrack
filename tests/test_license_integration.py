import base64
import json
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

import license
from authorization import AuthConfig, VerificationResult, canonical_payload, machine_digest, payload_allows_machine
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class LicenseIntegrationTests(unittest.TestCase):
    def _verifier_fixture(self):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        private = Ed25519PrivateKey.generate()
        public = base64.b64encode(private.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )).decode("ascii")
        now = [2_000_000_000.0]
        machine = "machine-a"

        def document(revision=1, enabled=True):
            payload = {
                "schema": 1,
                "revision": revision,
                "issued_at": "2026-11-04T00:00:00Z",
                "global_enabled": True,
                "machines": {machine_digest(machine): enabled},
            }
            return json.dumps({
                "payload": payload,
                "signature": base64.b64encode(
                    private.sign(canonical_payload(payload))
                ).decode("ascii"),
            }).encode("utf-8")

        config = AuthConfig(
            "https://example.invalid/runtime.json",
            public,
            root / "authorization.cache",
            offline_grace_seconds=license.OFFLINE_GRACE_SECONDS,
            generic_error=license.NEUTRAL_ERROR,
        )
        verifier = license.ShipmentTrackVerifier(
            config,
            revision_file=root / "authorization.revision",
            fetcher=lambda *_: document(),
            clock=lambda: now[0],
            protector=lambda value: value[::-1],
            unprotector=lambda value: value[::-1],
        )
        return temporary, verifier, document, now, machine

    def test_adapter_uses_online_checks_without_persistent_offline_allowance(self):
        self.assertTrue(license.LICENSE_URL.endswith("ShipmentTrack_license.json"))
        self.assertEqual(44, len(license.PUBLIC_KEY_B64))
        self.assertEqual("authorization.cache", license.CACHE_FILE.name)
        verifier = license._make_verifier()
        self.assertEqual(30, license.ONLINE_RECHECK_SECONDS)
        self.assertEqual(0, verifier.config.offline_grace_seconds)
        self.assertEqual("authorization.revision", verifier.revision_file.name)

    def test_adapter_returns_neutral_errors_and_revalidates_session(self):
        denied = VerificationResult(False, "unavailable", license.NEUTRAL_ERROR)
        with mock.patch.object(license._verifier, "verify_if_due", return_value=denied):
            self.assertEqual(
                (False, "unavailable", license.NEUTRAL_ERROR),
                license.verify("machine"),
            )
        with mock.patch.object(
            license._verifier, "revalidate_session", return_value=denied
        ):
            self.assertEqual(
                (False, "unavailable", license.NEUTRAL_ERROR),
                license.revalidate_session("machine"),
            )

    def test_main_and_workflows_have_separate_verification_points(self):
        main_source = Path("main.py").read_text("utf-8")
        ui_source = Path("ui/main_window.py").read_text("utf-8")
        self.assertIn("license_mod.revalidate_session", main_source)
        self.assertEqual(2, ui_source.count("if not self._authorization_ready():"))
        self.assertIn("license_mod.revalidate_session", ui_source)

    def test_machine_identity_is_read_from_windows_and_cached_in_memory(self):
        import winreg
        license.get_current_machine_id.cache_clear()
        self.addCleanup(license.get_current_machine_id.cache_clear)
        with mock.patch.object(winreg, 'QueryValueEx', return_value=('Synthetic-GUID', 1)) as query:
            self.assertEqual(license.get_current_machine_id(), 'synthetic-guid')
            self.assertEqual(license.get_current_machine_id(), 'synthetic-guid')
            self.assertEqual(query.call_count, 1)

    def test_full_workspace_uses_a_fast_memory_check_and_network_failure_revokes_it(self):
        temporary, verifier, _document, now, machine = self._verifier_fixture()
        self.addCleanup(temporary.cleanup)
        self.assertEqual("full", verifier.verify_if_due(machine).mode)
        verifier._fetcher = lambda *_: (_ for _ in ()).throw(
            AssertionError("foreground work must reuse a fresh memory lease")
        )
        now[0] += 14
        self.assertEqual("full", verifier.revalidate_session(machine).mode)
        verifier._fetcher = lambda *_: (_ for _ in ()).throw(
            urllib.error.URLError("offline")
        )
        now[0] += 32
        self.assertFalse(verifier.verify_if_due(machine).ok)
        self.assertFalse(verifier.config.cache_file.exists())

    def test_signed_manifest_revision_cannot_roll_back(self):
        temporary, verifier, document, _now, machine = self._verifier_fixture()
        self.addCleanup(temporary.cleanup)
        verifier._fetcher = lambda *_: document(revision=2)
        self.assertTrue(verifier.verify_if_due(machine).ok)
        verifier._fetcher = lambda *_: document(revision=1)
        result = verifier.verify_if_due(machine, force=True)
        self.assertFalse(result.ok)
        self.assertEqual("unavailable", result.mode)

    def test_global_enabled_allows_unlisted_machine(self):
        payload = {
            "schema": 1,
            "revision": 1,
            "issued_at": "2026-11-06T00:00:00Z",
            "global_enabled": True,
            "machines": {machine_digest("machine-a"): False},
        }
        self.assertTrue(payload_allows_machine(payload, "unlisted-machine"))


if __name__ == "__main__":
    unittest.main()
