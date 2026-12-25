# -*- coding: utf-8 -*-
"""LaunchPolicyService：拉取、last-good、override、ack 与 revision 状态。"""

from __future__ import annotations

import base64
import json
import pathlib
import tempfile
import unittest

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from momolauncher.core import launch_policy as lp
from momolauncher.service.launch_policy import LaunchPolicyError, LaunchPolicyService

_PRIVATE = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
_PRIVATE_B64 = base64.b64encode(
    _PRIVATE.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
).decode("ascii")
_PUBLIC_B64 = base64.b64encode(
    _PRIVATE.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
).decode("ascii")
_KEY_ID = "test-service-key"


def policy(revision=1, rules=None):
    payload = {
        "schema": 1,
        "revision": revision,
        "issued_at": "2026-12-25T20:00:00Z",
        "rules": rules
        if rules is not None
        else [
            {
                "id": f"force-{revision}",
                "match": {},
                "action": "force_gfu",
                "reason": "test",
                "notice": "use gfu",
            }
        ],
    }
    return lp.make_policy_envelope(payload, _PRIVATE_B64, key_id=_KEY_ID)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.config_path = self.root / "config.yaml"
        self.config = {
            "storage": {"data_dir": "data"},
            "desktop": {"launch_backend": "exh", "gfu_fps": 120},
        }
        self.responses = [httpx.Response(200, text=policy(1))]
        self.requests = []
        def handler(request):
            self.requests.append(request)
            item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
            if isinstance(item, Exception):
                raise item
            return item
        self.client = httpx.Client(transport=httpx.MockTransport(handler), timeout=3)
        self.addCleanup(self.client.close)
        self.service = LaunchPolicyService(
            self.config_path,
            lambda: self.config,
            client=self.client,
            public_key_b64=_PUBLIC_B64,
            key_id=_KEY_ID,
        )

    def test_fetch_status_override_ack_and_state_persistence(self):
        status = self.service.check_now()
        self.assertEqual(status["status"], "fresh")
        self.assertEqual(status["revision"], 1)
        self.assertEqual(status["forced"], True)
        self.assertEqual(status["effective_backend"], "gfu")
        self.assertTrue(status["notice_unseen"])
        req = self.requests[-1]
        self.assertNotIn("cookie", req.headers)
        self.assertNotIn("authorization", req.headers)
        self.assertEqual(req.headers.get("user-agent"), "MoMoLauncher-Policy")

        state = self.service.set_override_exh()
        self.assertEqual(state["effective_backend"], "exh")
        self.assertTrue(state["override_active"])
        ack = self.service.ack_notice(state["notice_key"])
        self.assertFalse(ack["notice_unseen"])
        # Reload from disk: valid policy, override and seen notice all survive.
        self.service.close()
        reloaded = LaunchPolicyService(
            self.config_path, lambda: self.config, client=self.client,
            public_key_b64=_PUBLIC_B64, key_id=_KEY_ID,
        )
        self.addCleanup(reloaded.close)
        again = reloaded.status()
        self.assertEqual(again["revision"], 1)
        self.assertTrue(again["override_active"])
        self.assertEqual(again["effective_backend"], "exh")
        self.assertFalse(again["notice_unseen"])
        self.assertEqual(reloaded.clear_override()["effective_backend"], "gfu")

    def test_offline_keeps_last_good_and_turns_stale(self):
        self.service.check_now()
        self.responses = [httpx.ConnectError("offline")]
        stale = self.service.check_now()
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["revision"], 1)
        self.assertEqual(stale["effective_backend"], "gfu")
        self.assertIn("offline", stale["last_error"])
        self.responses = [httpx.Response(200, text=policy(1))]
        self.assertEqual(self.service.check_now()["status"], "fresh")

    def test_never_without_valid_cache(self):
        self.responses = [httpx.ConnectError("offline")]
        status = self.service.check_now()
        self.assertEqual(status["status"], "never")
        self.assertEqual(status["effective_backend"], "exh")
        self.assertFalse(status["forced"])

    def test_new_revision_clears_override_and_old_revision_is_ignored(self):
        self.service.check_now()
        self.service.set_override_exh()
        self.responses = [httpx.Response(200, text=policy(3, rules=[
            {"id": "restore-12252", "match": {"min_app_version": "12252"}, "action": "restore_exh", "reason": "fixed", "notice": "restore"}
        ]))]
        newer = self.service.check_now()
        self.assertFalse(newer["override_active"])
        self.assertEqual(newer["revision"], 3)
        self.responses = [httpx.Response(200, text=policy(2))]
        lower = self.service.check_now()
        self.assertEqual(lower["revision"], 3)
        self.assertTrue(lower["last_error"])
        self.responses = [httpx.Response(200, text=policy(3, rules=[]))]
        changed_same = self.service.check_now()
        self.assertEqual(changed_same["revision"], 3)
        self.assertTrue(changed_same["last_error"])

    def test_bad_signature_or_bad_json_keeps_previous(self):
        self.service.check_now()
        self.responses = [httpx.Response(200, text=policy(2).replace('"signature": "', '"signature": "x'))]
        status = self.service.check_now()
        self.assertEqual(status["revision"], 1)
        self.assertEqual(status["status"], "stale")
        self.responses = [httpx.Response(200, text="{bad json")]
        self.assertEqual(self.service.check_now()["revision"], 1)

    def test_override_requires_active_force_and_exh_preference(self):
        self.config["desktop"]["launch_backend"] = "gfu"
        self.service.check_now()
        with self.assertRaises(LaunchPolicyError):
            self.service.set_override_exh()
        self.config["desktop"]["launch_backend"] = "exh"
        self.responses = [httpx.Response(200, text=policy(2, rules=[]))]
        self.service.check_now()
        with self.assertRaises(LaunchPolicyError):
            self.service.set_override_exh()


if __name__ == "__main__":
    unittest.main()
