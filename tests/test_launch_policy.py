# -*- coding: utf-8 -*-
"""启动策略核心：Ed25519 信封、schema、版本区间、override 与通知键。"""

from __future__ import annotations

import base64
import copy
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from momolauncher.core import launch_policy as lp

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
_KEY_ID = "test-launch-policy-key"


def make_payload(rules=None, revision=1):
    return {
        "schema": 1,
        "revision": revision,
        "issued_at": "2026-12-25T20:00:00Z",
        "rules": rules
        if rules is not None
        else [
            {
                "id": "restore-12252",
                "match": {"min_app_version": "12252"},
                "action": "restore_exm",
                "reason": "新版 Ex_M 已适配",
                "notice": "已切回 Ex_M",
            },
            {
                "id": "force-old",
                "match": {"max_app_version": "12251"},
                "action": "force_gfu",
                "reason": "旧 Ex_M 不兼容",
                "notice": "已切换到 GFU",
            },
        ],
    }


def envelope(payload, private_b64=_PRIVATE_B64, key_id=_KEY_ID):
    return lp.make_policy_envelope(payload, private_b64, key_id=key_id)


class EnvelopeTests(unittest.TestCase):
    def test_valid_envelope_roundtrip(self):
        payload = make_payload()
        text = envelope(payload)
        self.assertEqual(
            lp.verify_policy_document(text, public_key_b64=_PUBLIC_B64, key_id=_KEY_ID), payload
        )

    def test_tampered_payload_and_signature_are_rejected(self):
        text = envelope(make_payload())
        data = __import__("json").loads(text)
        raw = lp._b64url_decode(data["payload"], field="payload")
        data["payload"] = lp._b64url_encode(raw + b" ")
        with self.assertRaises(lp.LaunchPolicyError):
            lp.verify_policy_document(
                __import__("json").dumps(data), public_key_b64=_PUBLIC_B64, key_id=_KEY_ID
            )
        data = __import__("json").loads(text)
        sig = lp._b64url_decode(data["signature"], field="signature")
        data["signature"] = lp._b64url_encode(bytes([sig[0] ^ 1]) + sig[1:])
        with self.assertRaises(lp.LaunchPolicyError):
            lp.verify_policy_document(
                __import__("json").dumps(data), public_key_b64=_PUBLIC_B64, key_id=_KEY_ID
            )

    def test_wrong_key_and_unknown_fields_are_rejected(self):
        text = envelope(make_payload())
        with self.assertRaises(lp.LaunchPolicyError):
            lp.verify_policy_document(text, public_key_b64=lp.POLICY_PUBLIC_KEY_B64, key_id=_KEY_ID)
        with self.assertRaises(lp.LaunchPolicyError):
            lp.verify_policy_document(text, public_key_b64=_PUBLIC_B64, key_id="other")
        data = __import__("json").loads(text)
        data["extra"] = 1
        with self.assertRaises(lp.LaunchPolicyError):
            lp.verify_policy_document(
                __import__("json").dumps(data), public_key_b64=_PUBLIC_B64, key_id=_KEY_ID
            )

    def test_schema_rules_validation(self):
        bad = [
            make_payload([{"id": "x", "match": {}, "action": "download", "reason": "r", "notice": "n"}]),
            make_payload([{"id": "x", "match": {}, "action": "restore_exm", "reason": "r", "notice": "n"}]),
            make_payload([{"id": "x", "match": {"min_app_version": "12252", "max_app_version": "12251"}, "action": "force_gfu", "reason": "r", "notice": "n"}]),
            make_payload([{"id": "x", "match": {}, "action": "force_gfu", "reason": "r", "notice": "n"}, {"id": "x", "match": {}, "action": "force_gfu", "reason": "r", "notice": "n"}]),
            {**make_payload(), "revision": 0},
            {**make_payload(), "rules": [{"id": "x", "match": {}, "action": "force_gfu", "reason": "r", "notice": "n", "url": "https://x"}]},
        ]
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(lp.LaunchPolicyError):
                lp.validate_policy_payload(payload)


class ResolutionTests(unittest.TestCase):
    def test_first_matching_rule_and_version_threshold(self):
        payload = make_payload(revision=4)
        old = lp.resolve_launch_policy(payload=payload, app_version="12251", preference="exh")
        new = lp.resolve_launch_policy(payload=payload, app_version="12252", preference="exh")
        self.assertEqual((old["action"], old["effective_backend"], old["forced"]), ("force_gfu", "gfu", True))
        self.assertEqual((new["action"], new["effective_backend"], new["forced"]), ("restore_exm", "exh", False))
        self.assertEqual(old["notice_key"], "4:force-old")
        self.assertEqual(new["notice_key"], "4:restore-12252")
        self.assertNotEqual(old["notice_key"], new["notice_key"])

    def test_legacy_restore_exh_alias_still_resolves(self):
        payload = make_payload(revision=3, rules=[
            {"id": "legacy-restore", "match": {"min_app_version": "12252"}, "action": "restore_exh", "reason": "legacy", "notice": "legacy restore"},
            {"id": "legacy-force", "match": {}, "action": "force_gfu", "reason": "legacy", "notice": "legacy force"},
        ])
        lp.validate_policy_payload(payload)
        r = lp.resolve_launch_policy(payload=payload, app_version="12252", preference="exh")
        self.assertEqual(r["effective_backend"], "exh")
        self.assertFalse(r["forced"])
        self.assertEqual(r["action"], "restore_exh")
        old = lp.resolve_launch_policy(payload=payload, app_version="12251", preference="exh")
        self.assertEqual(old["effective_backend"], "gfu")

    def test_restore_respects_manual_gfu_preference(self):
        payload = make_payload()
        r = lp.resolve_launch_policy(payload=payload, app_version="12252", preference="gfu")
        self.assertEqual(r["effective_backend"], "gfu")
        self.assertEqual(r["action"], "restore_exm")

    def test_force_override_is_scoped_to_revision_and_rule(self):
        payload = make_payload(revision=5)
        gfu = lp.resolve_launch_policy(payload=payload, app_version="12251", preference="exh")
        self.assertEqual(gfu["effective_backend"], "gfu")
        override = lp.resolve_launch_policy(
            payload=payload, app_version="12251", preference="exh",
            override_revision=5, override_rule_id="force-old",
        )
        self.assertEqual(override["effective_backend"], "exh")
        self.assertTrue(override["override_active"])
        old_override = lp.resolve_launch_policy(
            payload=payload, app_version="12251", preference="exh",
            override_revision=4, override_rule_id="force-old",
        )
        self.assertEqual(old_override["effective_backend"], "gfu")
        self.assertFalse(old_override["override_active"])
        manual_gfu = lp.resolve_launch_policy(
            payload=payload, app_version="12251", preference="gfu",
            override_revision=5, override_rule_id="force-old",
        )
        self.assertEqual(manual_gfu["effective_backend"], "gfu")
        self.assertFalse(manual_gfu["override_active"])

    def test_no_policy_and_no_match_use_local_preference(self):
        for payload in (None, make_payload(revision=2, rules=[])):
            self.assertEqual(
                lp.resolve_launch_policy(payload=payload, app_version="12251", preference="gfu")["effective_backend"],
                "gfu",
            )
        self.assertEqual(
            lp.resolve_launch_policy(payload=make_payload(revision=2, rules=[]), app_version="12251")["effective_backend"],
            "exh",
        )


if __name__ == "__main__":
    unittest.main()
