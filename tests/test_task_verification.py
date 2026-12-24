# -*- coding: utf-8 -*-
"""米游币 BBS 1034 人工 Geetest 验证链路测试（全离线）。

覆盖：
* ``create_bbs_verification`` / ``verify_bbs_verification``：v3 / v4 协议、请求头、白名单、错误文案；
* ``Verifier`` 人工回调：1034 → callback → 带 ``x-rpc-challenge`` 重试一次；空/异常/仍 1034 不循环；
  无回调时保持旧行为（只发一次请求）；
* ``BbsTasks``：大别野 / 原神社区签到的 scene 含版块名；点赞 / 看帖 / 分享同一机制；取消文案；
* broker：pending 快照（无 token / cookie / device）、complete / cancel / 超时 / create 失败 / 校验失败 /
  过期 / supersede / cancel_all 都唤醒任务线程；
* ``WebApp``：``/api/status`` 的 ``task_verification``、``/api/task-verification/complete|cancel``、
  真实 ``run_all`` 消息流与 broker 联动、停止时唤醒、仅回环可访问（非回环 403、无 auth 路由）；
* 旧自动打码模块保持移除。
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from momolauncher import constants as c
from momolauncher.core import verification as verification_mod
from momolauncher.core.config import save_config
from momolauncher.core.http import ApiError
from momolauncher.core.verification import (
    BBSVerificationError,
    Verifier,
    app_headers,
    create_bbs_verification,
    normalize_bbs_captcha,
    verify_bbs_verification,
)
from momolauncher.service import runner as runner_mod
from momolauncher.service import task_verification as task_verification_mod
from momolauncher.service import web as web_mod
from momolauncher.service.task_verification import TaskVerificationBroker
from momolauncher.service.web import WebApp
from momolauncher.tasks import bbs as bbs_mod
from momolauncher.tasks.bbs import BbsTasks

ACCOUNT = {
    "name": "测试账号",
    "stuid": "10001",
    "stoken": "QA_FAKE_STOKEN",
    "cookie": "ltoken_v2=t; ltuid_v2=1",
    "mid": "",
}
DEVICE = {
    "id": "qa-device-id",
    "fp": "abcdefabcdefa",
    "fp_source": "server",
    "fp_time": 1700000000,
    "name": "QA Phone",
    "model": "QA",
    "brand": "QA",
    "os_version": "14",
}
SECRET = "QA_SECRET_VALUE_DO_NOT_LEAK"
V3_CAPTCHA = {"gt": "qa-gt", "challenge": "qa-challenge", "new_captcha": 1, "success": 1}
V4_CAPTCHA = {"captcha_id": "qa-captcha-id", "risk_type": "slide", "use_v4": True}


class FakeApi:
    """记录 GET/POST 的假 ApiClient（支持上下文管理器）。"""

    def __init__(self, get_responses=None, post_responses=None):
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if not self.get_responses:
            raise AssertionError(f"unexpected GET {url}")
        item = self.get_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post_json(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if not self.post_responses:
            raise AssertionError(f"unexpected POST {url}")
        item = self.post_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ok(challenge="QA_CHALLENGE"):
    return {"retcode": 0, "message": "OK", "data": {"challenge": challenge}}


def _retcode(code, message="", data=None):
    return {"retcode": code, "message": message, "data": data}


# ---------------------------------------------------------------------------
# core.verification 协议层
# ---------------------------------------------------------------------------
class BBSVerificationProtocolTests(unittest.TestCase):
    def test_create_v3_uses_app_headers_and_only_public_fields(self):
        client = FakeApi(get_responses=[_retcode(0, "OK", {
            **V3_CAPTCHA,
            "token": SECRET,
            "nested_secret": SECRET,
            "cookie": SECRET,
        })])
        captcha = create_bbs_verification(client, ACCOUNT, DEVICE)
        self.assertEqual(captcha, {**V3_CAPTCHA, "version": "v3"})
        self.assertEqual(len(client.calls), 1)
        method, url, kwargs = client.calls[0]
        self.assertEqual((method, url), ("GET", c.BBS_CREATE_VERIFICATION_URL))
        self.assertIn("is_high=true", url)
        headers = kwargs["headers"]
        self.assertEqual(headers["x-rpc-app_version"], c.BBS_VERSION)
        self.assertEqual(headers["x-rpc-device_id"], DEVICE["id"])
        self.assertEqual(headers["x-rpc-device_fp"], DEVICE["fp"])
        self.assertEqual(headers["x-rpc-verify_key"], c.PASSPORT_APP_ID)
        self.assertIn("stuid=10001", headers["cookie"])
        self.assertIn("stoken=QA_FAKE_STOKEN", headers["cookie"])
        self.assertTrue(headers.get("DS"))
        raw = json.dumps(captcha, ensure_ascii=False)
        self.assertNotIn(SECRET, raw)
        for key in ("token", "nested_secret", "cookie", "stoken", "device_fp"):
            self.assertNotIn(key, captcha)

    def test_create_v4_detection_variants(self):
        for data in (
            {"captcha_id": "cid", "risk_type": "slide"},
            {"gt": "cid", "risk_type": "slide"},
            {"gt": "cid", "challenge": "", "use_v4": True},
            {"captcha_id": "cid", "use_v4": True},
        ):
            with self.subTest(data=data):
                client = FakeApi(get_responses=[_retcode(0, "", data)])
                captcha = create_bbs_verification(client, ACCOUNT, DEVICE)
                self.assertEqual(captcha["version"], "v4")
                self.assertEqual(captcha["captcha_id"], "cid")
                self.assertNotIn("token", captcha)

    def test_create_missing_fields_and_bad_data(self):
        for data in ({}, {"gt": "only-gt"}, {"challenge": "only-challenge"}, {"risk_type": "slide"}, None, "bad", []):
            with self.subTest(data=data):
                client = FakeApi(get_responses=[_retcode(0, "", data)])
                with self.assertRaisesRegex(BBSVerificationError, "缺少必要字段|格式异常"):
                    create_bbs_verification(client, ACCOUNT, DEVICE)

    def test_create_error_codes(self):
        cases = ((1034, "要求完成人机验证"), (10306, "10306"), (5003, "device_fp"), (12345, "boom"))
        for code, needle in cases:
            with self.subTest(code=code):
                client = FakeApi(get_responses=[_retcode(code, "boom")])
                with self.assertRaises(BBSVerificationError) as ctx:
                    create_bbs_verification(client, ACCOUNT, DEVICE)
                self.assertIn(needle, str(ctx.exception))
                self.assertEqual(ctx.exception.retcode, code)

    def test_create_network_and_unexpected_errors(self):
        client = FakeApi(get_responses=[ApiError("QA network down")])
        with self.assertRaisesRegex(BBSVerificationError, "无法连接米游社验证接口"):
            create_bbs_verification(client, ACCOUNT, DEVICE)
        client = FakeApi(get_responses=[RuntimeError("QA boom")])
        with self.assertRaisesRegex(BBSVerificationError, "发起人机验证失败"):
            create_bbs_verification(client, ACCOUNT, DEVICE)

    def test_verify_v3_body_and_headers(self):
        client = FakeApi(post_responses=[_ok("QA_CHALLENGE_V3")])
        validate = {
            "geetest_challenge": "ch-1",
            "geetest_validate": "va-1",
            "geetest_seccode": "se-1|jordan",
            "extra": "ignored",
            "id": "ignored",
        }
        challenge = verify_bbs_verification(client, ACCOUNT, DEVICE, validate, "v3")
        self.assertEqual(challenge, "QA_CHALLENGE_V3")
        method, url, kwargs = client.calls[0]
        self.assertEqual((method, url), ("POST", c.BBS_VERIFY_VERIFICATION_URL))
        self.assertEqual(
            kwargs["json"],
            {"geetest_challenge": "ch-1", "geetest_validate": "va-1", "geetest_seccode": "se-1|jordan"},
        )
        headers = kwargs["headers"]
        self.assertEqual(headers["x-rpc-device_fp"], DEVICE["fp"])
        self.assertIn("stoken=QA_FAKE_STOKEN", headers["cookie"])
        self.assertTrue(headers.get("DS"))
        self.assertEqual(set(headers), set(app_headers(ACCOUNT, DEVICE)))

    def test_verify_v4_body_and_version_case(self):
        client = FakeApi(post_responses=[_ok("QA_CHALLENGE_V4")])
        validate = {
            "lot_number": "lot-1",
            "captcha_output": "out-1",
            "pass_token": "pass-1",
            "gen_time": "1798000000",
            "extra": "ignored",
        }
        challenge = verify_bbs_verification(client, ACCOUNT, DEVICE, validate, "V4")
        self.assertEqual(challenge, "QA_CHALLENGE_V4")
        body = client.calls[0][2]["json"]
        self.assertEqual(
            body,
            {
                "captcha_version": "v4",
                "lot_number": "lot-1",
                "captcha_output": "out-1",
                "pass_token": "pass-1",
                "gen_time": "1798000000",
            },
        )
        self.assertEqual(list(body), ["captcha_version", "lot_number", "captcha_output", "pass_token", "gen_time"])

    def test_verify_invalid_inputs_do_not_hit_network(self):
        client = FakeApi()
        for version in ("", None, "v5", "v2"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "版本未知"):
                verify_bbs_verification(client, ACCOUNT, DEVICE, {"geetest_challenge": "a"}, version)
        with self.assertRaisesRegex(ValueError, "格式异常"):
            verify_bbs_verification(client, ACCOUNT, DEVICE, None, "v3")
        for missing in ("geetest_challenge", "geetest_validate", "geetest_seccode"):
            payload = {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"}
            payload.pop(missing)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "不完整"):
                verify_bbs_verification(client, ACCOUNT, DEVICE, payload, "v3")
            payload[missing] = "   "
            with self.assertRaisesRegex(ValueError, "不完整"):
                verify_bbs_verification(client, ACCOUNT, DEVICE, payload, "v3")
        for missing in ("lot_number", "captcha_output", "pass_token", "gen_time"):
            payload = {"lot_number": "1", "captcha_output": "2", "pass_token": "3", "gen_time": "4"}
            payload.pop(missing)
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "不完整"):
                verify_bbs_verification(client, ACCOUNT, DEVICE, payload, "v4")
        for bad in ({"captcha_version": "v4", "lot_number": True, "captcha_output": "2", "pass_token": "3", "gen_time": "4"},):
            with self.assertRaisesRegex(ValueError, "不完整"):
                verify_bbs_verification(client, ACCOUNT, DEVICE, bad, "v4")
        self.assertEqual(client.calls, [], "字段校验失败不得发请求")

    def test_verify_field_length_limits(self):
        ok3 = {"geetest_challenge": "a" * 2048, "geetest_validate": "b", "geetest_seccode": "c"}
        client = FakeApi(post_responses=[_ok()])
        self.assertEqual(verify_bbs_verification(client, ACCOUNT, DEVICE, ok3, "v3"), "QA_CHALLENGE")
        too_long = {**ok3, "geetest_challenge": "a" * 2049}
        with self.assertRaisesRegex(ValueError, "过长"):
            verify_bbs_verification(FakeApi(), ACCOUNT, DEVICE, too_long, "v3")
        ok4 = {"lot_number": "a" * 4096, "captcha_output": "b", "pass_token": "c", "gen_time": "4"}
        client = FakeApi(post_responses=[_ok()])
        self.assertEqual(verify_bbs_verification(client, ACCOUNT, DEVICE, ok4, "v4"), "QA_CHALLENGE")
        with self.assertRaisesRegex(ValueError, "过长"):
            verify_bbs_verification(FakeApi(), ACCOUNT, DEVICE, {**ok4, "lot_number": "a" * 4097}, "v4")

    def test_verify_error_mapping(self):
        cases = (
            (10306, "10306", "过期"),
            (1034, "1034", "人机验证"),
            (5003, "5003", "device_fp"),
            (999, "boom", "999"),
        )
        for code, needle, second in cases:
            with self.subTest(code=code):
                client = FakeApi(post_responses=[_retcode(code, "boom")])
                with self.assertRaises(BBSVerificationError) as ctx:
                    verify_bbs_verification(client, ACCOUNT, DEVICE, {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"}, "v3")
                self.assertIn(needle, str(ctx.exception))
                self.assertIn(second, str(ctx.exception))
                self.assertEqual(ctx.exception.retcode, code)
        for data in ({}, {"challenge": ""}, {"challenge": "  "}, None, "bad"):
            with self.subTest(data=data):
                client = FakeApi(post_responses=[_retcode(0, "", data)])
                with self.assertRaisesRegex(BBSVerificationError, "没有返回可用的验证凭证"):
                    verify_bbs_verification(client, ACCOUNT, DEVICE, {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"}, "v3")
        client = FakeApi(post_responses=[ApiError("QA timeout")])
        with self.assertRaisesRegex(BBSVerificationError, "无法连接米游社验证接口"):
            verify_bbs_verification(client, ACCOUNT, DEVICE, {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"}, "v3")
        client = FakeApi(post_responses=[RuntimeError("QA boom")])
        with self.assertRaisesRegex(BBSVerificationError, "提交人机验证失败"):
            verify_bbs_verification(client, ACCOUNT, DEVICE, {"geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"}, "v3")

    def test_normalize_rejects_non_mapping(self):
        for bad in (None, [], "x", 3):
            with self.assertRaisesRegex(BBSVerificationError, "格式异常"):
                normalize_bbs_captcha(bad)


# ---------------------------------------------------------------------------
# Verifier 人工回调（一次 1034 → callback → 带 challenge 重试一次）
# ---------------------------------------------------------------------------
class VerifierManualCallbackTests(unittest.TestCase):
    def _verifier(self, callback=None, logs=None):
        return Verifier(
            client=None,  # type: ignore[arg-type]
            config={},
            account=dict(ACCOUNT),
            device=dict(DEVICE),
            emit=(logs.append if logs is not None else None),
            manual_challenge=callback,
        )

    def test_1034_calls_callback_then_retries_once_with_challenge(self):
        responses = [_retcode(1034, "risk"), {"retcode": 0, "message": "OK", "data": {"ok": True}}]
        seen = []

        def request(extra):
            seen.append(dict(extra))
            return responses.pop(0)

        calls = []

        def callback(scene):
            calls.append(scene)
            return "QA_CHALLENGE"

        logs = []
        data = self._verifier(callback, logs).send(request, "大别野 社区签到", logs.append)
        self.assertEqual(data["retcode"], 0)
        self.assertEqual(calls, ["大别野 社区签到"])
        self.assertEqual(seen, [{}, {"x-rpc-challenge": "QA_CHALLENGE"}])
        self.assertTrue(any("已通过人工验证" in line for line in logs))

    def test_non_1034_never_invokes_callback(self):
        calls = []
        response = {"retcode": 0, "message": "OK"}
        data = self._verifier(lambda scene: calls.append(scene) or "X").send(lambda extra: response, "看帖")
        self.assertEqual(data, response)
        self.assertEqual(calls, [])

    def test_callback_empty_returns_original_1034_without_retry(self):
        seen = []
        original = _retcode(1034, "risk", {"trace": "t"})
        responses = [original]
        data = self._verifier(lambda scene: "").send(lambda extra: seen.append(extra) or responses.pop(0), "点赞")
        self.assertEqual(data, original)
        self.assertEqual(seen, [{}])

    def test_callback_exception_returns_original_1034_and_logs(self):
        seen = []
        logs = []
        original = _retcode(1034, "risk")
        data = self._verifier(lambda scene: (_ for _ in ()).throw(RuntimeError("QA boom")), logs).send(
            lambda extra: seen.append(extra) or original, "分享", logs.append
        )
        self.assertEqual(data, original)
        self.assertEqual(seen, [{}])
        self.assertTrue(any("人工验证处理异常" in line for line in logs))

    def test_retry_still_1034_returns_it_and_does_not_loop(self):
        seen = []
        calls = []
        responses = [_retcode(1034, "first"), _retcode(1034, "still risk")]

        def callback(scene):
            calls.append(scene)
            return "QA_CHALLENGE"

        data = self._verifier(callback).send(lambda extra: seen.append(extra) or responses.pop(0), "看帖")
        self.assertEqual(data["retcode"], 1034)
        self.assertEqual(data["message"], "still risk")
        self.assertEqual(calls, ["看帖"])
        self.assertEqual(len(seen), 2)

    def test_retry_non_1034_result_is_returned_even_if_1008(self):
        responses = [_retcode(1034, "risk"), {"retcode": 1008, "message": "already"}]
        seen = []
        data = self._verifier(lambda scene: "QA_CHALLENGE").send(lambda extra: seen.append(extra) or responses.pop(0), "大别野 社区签到")
        self.assertEqual(data["retcode"], 1008)
        self.assertEqual(len(seen), 2)

    def test_no_callback_keeps_old_single_request_behavior(self):
        seen = []
        original = _retcode(1034, "risk")
        data = self._verifier(None).send(lambda extra: seen.append(extra) or original, "社区签到")
        self.assertEqual(data, original)
        self.assertEqual(seen, [{}])
        self.assertEqual(self._verifier(None).manual_challenge, None)

    def test_get_and_post_merge_challenge_into_fresh_headers(self):
        logs = []
        calls = []
        client = FakeApi(
            get_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK"}],
            post_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK"}],
        )
        verifier = Verifier(client, {}, dict(ACCOUNT), dict(DEVICE), logs.append, manual_challenge=lambda scene: "QA_CHALLENGE")
        headers = lambda: {"base": "1", "DS": "fresh"}
        got = verifier.get("https://example.invalid/get", headers, "看帖", logs.append)
        self.assertEqual(got["retcode"], 0)
        first_headers = client.calls[0][2]["headers"]
        second_headers = client.calls[1][2]["headers"]
        self.assertNotIn("x-rpc-challenge", first_headers)
        self.assertEqual(second_headers["x-rpc-challenge"], "QA_CHALLENGE")
        self.assertEqual(second_headers["base"], "1")
        self.assertEqual(second_headers["DS"], "fresh")
        got = verifier.post("https://example.invalid/post", headers, "点赞", logs.append, json={"post_id": "1"})
        self.assertEqual(got["retcode"], 0)
        self.assertEqual(client.calls[2][2]["json"], {"post_id": "1"})
        self.assertEqual(client.calls[3][2]["headers"]["x-rpc-challenge"], "QA_CHALLENGE")

    def test_old_positional_constructor_signature_still_works(self):
        verifier = Verifier(FakeApi(), {}, dict(ACCOUNT), dict(DEVICE), None)
        self.assertIsNone(verifier.manual_challenge)
        self.assertIsNone(verifier.emit)


# ---------------------------------------------------------------------------
# BbsTasks 接入
# ---------------------------------------------------------------------------
def bbs_config(*, smart=False, forums=(5,), cancel_like=False):
    return {
        "device": dict(DEVICE),
        "bbs": {
            "smart_mode": smart,
            "forums": list(forums),
            "checkin": True,
            "read": False,
            "like": False,
            "share": False,
            "cancel_like": cancel_like,
            "post_limit": 2,
            "delay_seconds": [0, 0],
        },
    }


class BbsTaskManualVerificationTests(unittest.TestCase):
    def _tasks(self, client, manual=None, *, forums=(5,), emit=None):
        return BbsTasks(
            client,
            bbs_config(forums=forums),
            dict(ACCOUNT),
            emit=emit,
            manual_challenge=manual,
        )

    def test_community_sign_1034_then_manual_challenge_retries_and_succeeds(self):
        client = FakeApi(post_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK", "data": {}}])
        callback_calls = []

        def manual(scene, account, device, task_client):
            callback_calls.append((scene, account.get("name"), device.get("id"), task_client is client))
            return "QA_CHALLENGE"

        emitted = []
        tasks = self._tasks(client, manual, emit=emitted.append)
        result = tasks._community_sign([5])
        self.assertEqual(callback_calls, [("大别野 社区签到", "测试账号", DEVICE["id"], True)])
        self.assertEqual(result["success"], ["大别野社区签到"])
        self.assertEqual(result["failed"], [])
        self.assertIn("大别野 社区签到成功", result["messages"])
        self.assertIn("大别野 社区签到成功", emitted)
        self.assertEqual(len(client.calls), 2)
        first_headers = client.calls[0][2]["headers"]
        second_headers = client.calls[1][2]["headers"]
        self.assertNotIn("x-rpc-challenge", first_headers)
        self.assertEqual(second_headers["x-rpc-challenge"], "QA_CHALLENGE")
        self.assertEqual(client.calls[0][2]["content"], client.calls[1][2]["content"])
        self.assertIn("DS", first_headers)
        self.assertIn("DS", second_headers)

    def test_community_sign_1034_cancelled_marks_clear_failure(self):
        client = FakeApi(post_responses=[_retcode(1034, "risk")])
        tasks = self._tasks(client, lambda scene, account, device, task_client: "")
        result = tasks._community_sign([5])
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], ["大别野社区签到触发人机验证"])
        self.assertIn("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", result["messages"])
        self.assertEqual(len(client.calls), 1)

    def test_community_sign_with_broker_timeout_marks_failure_and_clears_pending(self):
        broker = TaskVerificationBroker(
            emit=lambda message: None,
            timeout=0.12,
            create_verification=FakeCreate(),
            verify_verification=FakeVerify(),
            client_factory=lambda: FakeApi(),
        )
        client = FakeApi(post_responses=[_retcode(1034, "risk")])
        messages: list[str] = []
        tasks = BbsTasks(
            client, bbs_config(forums=(5,)), dict(ACCOUNT),
            emit=messages.append, manual_challenge=broker.request_challenge,
        )
        started = time.time()
        result = tasks._community_sign([5])
        elapsed = time.time() - started
        self.assertLess(elapsed, 2.0)
        self.assertGreaterEqual(elapsed, 0.08)
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], ["大别野社区签到触发人机验证"])
        self.assertIn("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", result["messages"])
        self.assertIsNone(broker.pending_snapshot())
        self.assertEqual(broker._pending, {})
        self.assertEqual(len(client.calls), 1)

    def test_community_sign_retry_1008_means_already_signed(self):
        client = FakeApi(post_responses=[_retcode(1034, "risk"), {"retcode": 1008, "message": "已签到"}])
        tasks = self._tasks(client, lambda scene, account, device, task_client: "QA_CHALLENGE")
        result = tasks._community_sign([5])
        self.assertEqual(result["success"], ["大别野社区签到"])
        self.assertEqual(result["failed"], [])
        self.assertIn("大别野 社区签到成功（今日已签到）", result["messages"])

    def test_community_sign_scene_contains_each_forum_name(self):
        client = FakeApi(post_responses=[
            _retcode(1034, "risk"), {"retcode": 0, "message": "OK", "data": {}},
            _retcode(1034, "risk"), {"retcode": 1008, "message": "already"},
        ])
        scenes = []
        tasks = self._tasks(client, lambda scene, account, device, task_client: scenes.append(scene) or "QA_CHALLENGE", forums=(2, 5))
        result = tasks._community_sign([2, 5])
        self.assertEqual(scenes, ["原神 社区签到", "大别野 社区签到"])
        self.assertEqual(result["success"], ["原神社区签到", "大别野社区签到"])
        self.assertEqual(result["failed"], [])
        self.assertEqual(len(client.calls), 4)

    def test_like_1034_manual_success_and_cancel(self):
        # 成功：1034 → 人工 challenge → 重试 OK
        client = FakeApi(post_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK"}])
        scenes = []
        tasks = self._tasks(client, lambda scene, account, device, task_client: scenes.append(scene) or "QA_CHALLENGE")
        result = tasks._like([("post-1", "QA 标题", "5")])
        self.assertEqual(scenes, ["点赞"])
        self.assertEqual(result["success"], ["点赞 QA 标题"])
        self.assertEqual(result["failed"], [])
        self.assertIn("点赞成功: QA 标题", result["messages"])
        self.assertEqual(client.calls[1][2]["headers"]["x-rpc-challenge"], "QA_CHALLENGE")
        # 取消：1034 → callback 返回空 → 记为失败
        client = FakeApi(post_responses=[_retcode(1034, "risk")])
        tasks = self._tasks(client, lambda scene, account, device, task_client: "")
        result = tasks._like([("post-2", "QA 标题2", "5")])
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], ["点赞 QA 标题2 触发人机验证"])
        self.assertIn("点赞 QA 标题2 触发人机验证，未完成或已取消，已跳过", result["messages"])

    def test_read_and_share_1034_use_same_manual_mechanism(self):
        client = FakeApi(get_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK"}])
        scenes = []
        tasks = self._tasks(client, lambda scene, account, device, task_client: scenes.append(scene) or "QA_CHALLENGE")
        result = tasks._read([("post-1", "QA 标题", "5")])
        self.assertEqual(scenes, ["看帖"])
        self.assertEqual(result["success"], ["看帖 QA 标题"])
        self.assertIn("阅读成功: QA 标题", result["messages"])
        self.assertEqual(client.calls[1][2]["headers"]["x-rpc-challenge"], "QA_CHALLENGE")

        client = FakeApi(get_responses=[_retcode(1034, "risk"), {"retcode": 0, "message": "OK"}])
        scenes = []
        tasks = self._tasks(client, lambda scene, account, device, task_client: scenes.append(scene) or "QA_CHALLENGE")
        result = tasks._share([("post-1", "QA 标题", "5")])
        self.assertEqual(scenes, ["分享"])
        self.assertEqual(result["success"], ["分享 QA 标题"])
        self.assertIn("分享成功: QA 标题", result["messages"])

    def test_read_and_share_cancelled_1034_clear_message(self):
        client = FakeApi(get_responses=[_retcode(1034, "risk")])
        tasks = self._tasks(client, lambda scene, account, device, task_client: "")
        result = tasks._read([("post-1", "QA 标题", "5")])
        self.assertEqual(result["failed"], ["看帖 QA 标题 触发人机验证"])
        self.assertIn("看帖 QA 标题 触发人机验证，未完成或已取消，已跳过", result["messages"])
        client = FakeApi(get_responses=[_retcode(1034, "risk")])
        tasks = self._tasks(client, lambda scene, account, device, task_client: "")
        result = tasks._share([("post-1", "QA 标题", "5")])
        self.assertEqual(result["failed"], ["分享 QA 标题 触发人机验证"])
        self.assertIn("分享 QA 标题 触发人机验证，未完成或已取消，已跳过", result["messages"])

    def test_without_manual_callback_behaves_like_old(self):
        client = FakeApi(post_responses=[_retcode(1034, "risk")])
        tasks = BbsTasks(client, bbs_config(forums=(5,)), dict(ACCOUNT))
        result = tasks._community_sign([5])
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], ["大别野社区签到触发人机验证"])
        self.assertIn("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", result["messages"])


class RunnerManualChallengeTests(unittest.TestCase):
    def test_run_tasks_passes_manual_challenge_to_bbs_only(self):
        recorded = {}

        class FakeBbs:
            def __init__(self, client, config, account, emit=None, manual_challenge=None):
                recorded["bbs"] = manual_challenge

            def run(self):
                return ["bbs done"]

        class FakeGame:
            def __init__(self, *args, **kwargs):
                recorded["game"] = "manual_challenge" in kwargs

            def run(self, only_games=None):
                return []

        class FakeCloud:
            def __init__(self, *args, **kwargs):
                recorded["cloud"] = "manual_challenge" in kwargs

            def run(self):
                return []

        config = {
            "enable": True,
            "accounts": [{"name": "测试账号"}],
            "device": dict(DEVICE),
            "features": {"game_checkin": True, "cloud_game_checkin": True, "bbs_tasks": True},
        }
        callback = lambda scene, account, device, client: "QA_CHALLENGE"
        with (
            patch.object(runner_mod, "GameCheckin", FakeGame),
            patch.object(runner_mod, "CloudGameCheckin", FakeCloud),
            patch.object(runner_mod, "BbsTasks", FakeBbs),
            patch.object(runner_mod, "ApiClient", lambda *a, **k: contextlib.nullcontext(FakeApi())),
            patch.object(runner_mod, "save_config", lambda *a, **k: None),
            patch.object(runner_mod.devicelib, "needs_fp", return_value=False),
        ):
            lines = runner_mod.run_tasks(config, "qa-fake-config.yaml", manual_challenge=callback)
        self.assertIn("bbs done", lines)
        self.assertIs(recorded["bbs"], callback)
        self.assertIs(recorded["game"], False)
        self.assertIs(recorded["cloud"], False)

    def test_run_tasks_default_manual_challenge_is_none(self):
        recorded = {}

        class FakeBbs:
            def __init__(self, client, config, account, emit=None, manual_challenge=None):
                recorded["bbs"] = manual_challenge

            def run(self):
                return []

        config = {
            "enable": True,
            "accounts": [{"name": "测试账号"}],
            "device": dict(DEVICE),
            "features": {"game_checkin": False, "cloud_game_checkin": False, "bbs_tasks": True},
        }
        with (
            patch.object(runner_mod, "BbsTasks", FakeBbs),
            patch.object(runner_mod, "ApiClient", lambda *a, **k: contextlib.nullcontext(FakeApi())),
            patch.object(runner_mod, "save_config", lambda *a, **k: None),
            patch.object(runner_mod.devicelib, "needs_fp", return_value=False),
        ):
            runner_mod.run_tasks(config, "qa-fake-config.yaml")
        self.assertIsNone(recorded["bbs"])


# ---------------------------------------------------------------------------
# TaskVerificationBroker
# ---------------------------------------------------------------------------
class FakeCreate:
    def __init__(self, captcha=None, error=None):
        self.captcha = copy.deepcopy(captcha) if captcha is not None else dict(V3_CAPTCHA)
        self.error = error
        self.calls = []

    def __call__(self, client, account, device):
        self.calls.append({"client": client, "account": copy.deepcopy(account), "device": copy.deepcopy(device)})
        if self.error is not None:
            raise self.error
        return copy.deepcopy(self.captcha)


class FakeVerify:
    def __init__(self, challenge="QA_CHALLENGE_VALUE", error=None):
        self.challenge = challenge
        self.error = error
        self.calls = []

    def __call__(self, client, account, device, validate, version):
        self.calls.append({
            "client": client,
            "account": copy.deepcopy(account),
            "device": copy.deepcopy(device),
            "validate": copy.deepcopy(validate),
            "version": version,
        })
        if self.error is not None:
            raise self.error
        return self.challenge


class BrokerTests(unittest.TestCase):
    def make_broker(self, *, create=None, verify=None, timeout=5.0, client_factory=None):
        self.logs: list[str] = []
        return TaskVerificationBroker(
            emit=self.logs.append,
            timeout=timeout,
            create_verification=create or FakeCreate(),
            verify_verification=verify or FakeVerify(),
            client_factory=client_factory or (lambda: FakeApi()),
        )

    def start(self, broker, scene="大别野 社区签到", account=None, device=None, client=None):
        holder: dict = {}

        def worker():
            try:
                holder["value"] = broker.request_challenge(scene, account or ACCOUNT, device or DEVICE, client or object())
            except Exception as exc:  # pragma: no cover - 测试失败时帮助定位
                holder["error"] = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        deadline = time.time() + 3
        while time.time() < deadline:
            snap = broker.pending_snapshot()
            if snap is not None:
                return thread, holder, snap
            if not thread.is_alive():
                break
            time.sleep(0.005)
        raise AssertionError(f"pending not created; logs={self.logs}")

    def join(self, thread, timeout=3.0):
        thread.join(timeout=timeout)
        self.assertFalse(thread.is_alive(), "任务线程未在预期时间内被唤醒")

    def test_pending_snapshot_shape_and_no_secrets(self):
        create = FakeCreate({**V3_CAPTCHA, "token": SECRET, "nested_secret": SECRET})
        broker = self.make_broker(create=create)
        self.assertIsNone(broker.pending_snapshot())
        account = {**ACCOUNT, "cookie": "SECRET_COOKIE_VALUE"}
        device = {**DEVICE, "fp": "SECRET_FP_VALUE"}
        thread, holder, snap = self.start(broker, account=account, device=device)
        self.assertEqual(
            set(snap),
            {"id", "account", "scene", "message", "captcha", "expires_at"},
        )
        self.assertEqual(snap["account"], "测试账号")
        self.assertEqual(snap["scene"], "大别野 社区签到")
        self.assertEqual(snap["message"], "完成验证后将自动重试社区签到")
        self.assertEqual(snap["captcha"], {**V3_CAPTCHA, "version": "v3"})
        self.assertIsInstance(snap["expires_at"], int)
        self.assertGreater(snap["expires_at"], int(time.time()) + 3)
        raw = json.dumps(snap, ensure_ascii=False)
        for forbidden in (SECRET, "SECRET_COOKIE_VALUE", "SECRET_FP_VALUE", "token", "cookie", "stoken", "account_snapshot", "device_snapshot"):
            self.assertNotIn(forbidden, raw)
        self.assertTrue(broker.has_pending())
        broker.cancel({"id": snap["id"]})
        self.join(thread)
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())

    def test_complete_v3_wakes_thread_returns_challenge_and_clears_pending(self):
        create = FakeCreate()
        verify = FakeVerify("QA_CHALLENGE_V3")
        client_obj = FakeApi()
        broker = self.make_broker(create=create, verify=verify, client_factory=lambda: client_obj)
        task_client = object()
        thread, holder, snap = self.start(broker, client=task_client)
        self.assertEqual(create.calls[0]["client"], task_client)
        started = time.time()
        result = broker.complete({
            "id": snap["id"],
            "geetest_challenge": "ch-1",
            "geetest_validate": "va-1",
            "geetest_seccode": "se-1",
            "extra": "ignored",
        })
        self.join(thread, timeout=2.0)
        self.assertLess(time.time() - started, 2.0)
        self.assertEqual(result, {"ok": True, "verified": True})
        self.assertEqual(holder["value"], "QA_CHALLENGE_V3")
        self.assertIsNone(broker.pending_snapshot())
        self.assertEqual(len(verify.calls), 1)
        call = verify.calls[0]
        self.assertIs(call["client"], client_obj)
        self.assertEqual(call["account"], ACCOUNT)
        self.assertEqual(call["device"], DEVICE)
        self.assertEqual(call["version"], "v3")
        self.assertEqual(call["validate"]["geetest_challenge"], "ch-1")
        self.assertEqual(call["validate"]["extra"], "ignored")
        self.assertTrue(any("人工验证通过" in line for line in self.logs))
        # 再次 complete 同一个 id 必须失败（一次性消费）
        with self.assertRaisesRegex(ValueError, "过期或已使用"):
            broker.complete({"id": snap["id"], "geetest_challenge": "ch-1", "geetest_validate": "va-1", "geetest_seccode": "se-1"})

    def test_complete_v4_uses_v4_version(self):
        verify = FakeVerify("QA_CHALLENGE_V4")
        broker = self.make_broker(create=FakeCreate(V4_CAPTCHA), verify=verify)
        thread, holder, snap = self.start(broker)
        self.assertEqual(snap["captcha"]["version"], "v4")
        self.assertEqual(snap["captcha"]["captcha_id"], "qa-captcha-id")
        payload = {
            "id": snap["id"],
            "lot_number": "lot-1",
            "captcha_output": "out-1",
            "pass_token": "pass-1",
            "gen_time": "1798000000",
        }
        result = broker.complete(payload)
        self.join(thread)
        self.assertEqual(result, {"ok": True, "verified": True})
        self.assertEqual(holder["value"], "QA_CHALLENGE_V4")
        self.assertEqual(verify.calls[0]["version"], "v4")
        self.assertEqual(verify.calls[0]["validate"]["lot_number"], "lot-1")
        self.assertIsNone(broker.pending_snapshot())

    def test_complete_failure_wakes_thread_and_returns_error(self):
        error = BBSVerificationError("人机验证校验失败：安全验证票据无效或已过期（10306），请重新验证")
        broker = self.make_broker(verify=FakeVerify(error=error))
        thread, holder, snap = self.start(broker)
        started = time.time()
        with self.assertRaisesRegex(ValueError, "10306"):
            broker.complete({"id": snap["id"], "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"})
        self.join(thread, timeout=2.0)
        self.assertLess(time.time() - started, 2.0)
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertTrue(any("人工验证失败" in line for line in self.logs))

    def test_complete_missing_fields_wakes_thread_without_network(self):
        client = FakeApi()
        broker = self.make_broker(verify=verify_bbs_verification, client_factory=lambda: client)
        thread, holder, snap = self.start(broker)
        with self.assertRaisesRegex(ValueError, "不完整"):
            broker.complete({"id": snap["id"], "geetest_challenge": "a"})
        self.join(thread, timeout=2.0)
        self.assertEqual(holder["value"], "")
        self.assertEqual(client.calls, [])
        self.assertIsNone(broker.pending_snapshot())

    def test_complete_with_real_verify_builds_v4_body_and_ignores_extras(self):
        client = FakeApi(post_responses=[_ok("QA_CHALLENGE_REAL")])
        broker = self.make_broker(
            create=FakeCreate(V4_CAPTCHA),
            verify=verify_bbs_verification,
            client_factory=lambda: client,
        )
        thread, holder, snap = self.start(broker)
        result = broker.complete({
            "id": snap["id"],
            "lot_number": "lot-1",
            "captcha_output": "out-1",
            "pass_token": "pass-1",
            "gen_time": "1798000000",
            "extra": "ignored",
        })
        self.join(thread)
        self.assertEqual(result, {"ok": True, "verified": True})
        self.assertEqual(holder["value"], "QA_CHALLENGE_REAL")
        self.assertEqual(len(client.calls), 1)
        method, url, kwargs = client.calls[0]
        self.assertEqual((method, url), ("POST", c.BBS_VERIFY_VERIFICATION_URL))
        self.assertEqual(
            kwargs["json"],
            {"captcha_version": "v4", "lot_number": "lot-1", "captcha_output": "out-1", "pass_token": "pass-1", "gen_time": "1798000000"},
        )

    def test_cancel_wakes_thread_and_is_idempotent(self):
        broker = self.make_broker()
        thread, holder, snap = self.start(broker)
        started = time.time()
        result = broker.cancel({"id": snap["id"]})
        self.join(thread, timeout=2.0)
        self.assertLess(time.time() - started, 2.0)
        self.assertEqual(result, {"ok": True, "cancelled": True})
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertEqual(broker.cancel({"id": snap["id"]}), {"ok": True, "cancelled": False})
        self.assertEqual(broker.cancel({"id": "unknown"}), {"ok": True, "cancelled": False})
        with self.assertRaisesRegex(ValueError, "缺少人机验证任务 ID"):
            broker.cancel({})
        with self.assertRaisesRegex(ValueError, "缺少人机验证任务 ID"):
            broker.cancel({"id": "  "})

    def test_timeout_wakes_thread_and_clears_pending(self):
        broker = self.make_broker(timeout=0.15)
        thread, holder, snap = self.start(broker)
        started = time.time()
        self.join(thread, timeout=2.0)
        elapsed = time.time() - started
        self.assertGreaterEqual(elapsed, 0.1)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertTrue(any("等待超时" in line for line in self.logs))
        with self.assertRaisesRegex(ValueError, "过期或已使用|已超时"):
            broker.complete({"id": snap["id"], "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"})

    def test_expired_pending_complete_rejected_and_wakes_thread(self):
        broker = self.make_broker(timeout=30.0)
        thread, holder, snap = self.start(broker)
        with broker._lock:
            broker._pending[snap["id"]]["expires_monotonic"] = time.monotonic() - 1
        started = time.time()
        with self.assertRaisesRegex(ValueError, "超时"):
            broker.complete({"id": snap["id"], "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"})
        self.join(thread, timeout=2.0)
        self.assertLess(time.time() - started, 2.0)
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())

    def test_create_failure_returns_empty_without_pending(self):
        broker = self.make_broker(create=FakeCreate(error=BBSVerificationError("发起人机验证失败：米游社要求完成人机验证（1034）")))
        result = broker.request_challenge("大别野 社区签到", ACCOUNT, DEVICE, object())
        self.assertEqual(result, "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertTrue(any("发起人机验证失败" in line for line in self.logs))
        self.assertEqual(broker._pending, {})

    def test_create_returning_invalid_captcha_returns_empty_without_pending(self):
        broker = self.make_broker(create=FakeCreate({"token": SECRET}))
        self.assertEqual(broker.request_challenge("大别野 社区签到", ACCOUNT, DEVICE, object()), "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertTrue(any("发起人机验证失败" in line for line in self.logs))

    def test_complete_unknown_id(self):
        broker = self.make_broker()
        with self.assertRaisesRegex(ValueError, "已过期或已使用"):
            broker.complete({"id": "does-not-exist", "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"})
        with self.assertRaisesRegex(ValueError, "缺少人机验证任务 ID"):
            broker.complete({"geetest_challenge": "a"})
        with self.assertRaisesRegex(ValueError, "格式异常"):
            broker.complete("bad")  # type: ignore[arg-type]

    def test_cancel_all_wakes_multiple_and_reports_count(self):
        broker = self.make_broker()
        thread, holder, snap = self.start(broker)
        started = time.time()
        count = broker.cancel_all("任务已结束")
        self.join(thread, timeout=2.0)
        self.assertLess(time.time() - started, 2.0)
        self.assertEqual(count, 1)
        self.assertEqual(holder["value"], "")
        self.assertIsNone(broker.pending_snapshot())
        self.assertEqual(broker.cancel_all("again"), 0)
        self.assertTrue(any("任务已结束" in line for line in self.logs))

    def test_new_request_supersedes_old_pending(self):
        broker = self.make_broker()
        thread1, holder1, snap1 = self.start(broker, scene="大别野 社区签到")
        thread2, holder2, snap2 = self.start(broker, scene="原神 社区签到")
        self.join(thread1, timeout=2.0)
        self.assertEqual(holder1["value"], "")
        self.assertNotEqual(snap1["id"], snap2["id"])
        self.assertEqual(snap2["scene"], "原神 社区签到")
        self.assertIsNotNone(broker.pending_snapshot())
        self.assertEqual(broker.pending_snapshot()["id"], snap2["id"])
        self.assertEqual(broker.cancel({"id": snap2["id"]}), {"ok": True, "cancelled": True})
        self.join(thread2, timeout=2.0)
        self.assertEqual(holder2["value"], "")
        self.assertTrue(any("取代" in line for line in self.logs))

    def test_pending_snapshot_hides_expired_before_thread_cleanup(self):
        broker = self.make_broker(timeout=1.0)
        thread, holder, snap = self.start(broker)
        with broker._lock:
            broker._pending[snap["id"]]["expires_monotonic"] = time.monotonic() - 1
        self.assertIsNone(broker.pending_snapshot())
        # 任务线程仍在 Event.wait，cancel_all 负责唤醒它
        self.assertEqual(broker.cancel_all("清理"), 1)
        self.join(thread, timeout=2.0)
        self.assertEqual(holder["value"], "")

    def test_default_create_verify_resolve_patched_functions_at_call_time(self):
        logs: list[str] = []
        broker = TaskVerificationBroker(emit=logs.append, timeout=2.0)
        with patch.object(verification_mod, "create_bbs_verification", return_value=dict(V3_CAPTCHA)) as fake_create, patch.object(
            verification_mod, "verify_bbs_verification", return_value="QA_PATCHED_CHALLENGE"
        ) as fake_verify:
            thread, holder, snap = self.start(broker)
            result = broker.complete({
                "id": snap["id"], "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c",
            })
            self.join(thread)
        self.assertEqual(result, {"ok": True, "verified": True})
        self.assertEqual(holder["value"], "QA_PATCHED_CHALLENGE")
        fake_create.assert_called_once()
        self.assertEqual(fake_verify.call_args.args[4], "v3")
        # 也可以 patch task_verification 模块里的名字（测试替身常用写法）
        broker2 = TaskVerificationBroker(emit=logs.append, timeout=2.0)
        with patch.object(task_verification_mod, "create_bbs_verification", return_value=dict(V3_CAPTCHA)) as fake_create2:
            thread2, holder2, snap2 = self.start(broker2)
            self.assertEqual(broker2.cancel({"id": snap2["id"]}), {"ok": True, "cancelled": True})
            self.join(thread2)
        fake_create2.assert_called_once()
        self.assertEqual(holder2["value"], "")


# ---------------------------------------------------------------------------
# WebApp：/api/status + 两个 POST 路由 + run_all 联动
# ---------------------------------------------------------------------------
def _web_config(accounts=None):
    return {
        "enable": True,
        "accounts": accounts if accounts is not None else [dict(ACCOUNT)],
        "device": dict(DEVICE),
        "features": {"game_checkin": False, "cloud_game_checkin": False, "bbs_tasks": True},
        "bbs": {
            "smart_mode": False,
            "forums": [5],
            "checkin": True,
            "read": False,
            "like": False,
            "share": False,
            "cancel_like": False,
            "post_limit": 2,
            "delay_seconds": [0, 0],
        },
        "update": {"check_on_start": False, "check_interval_hours": 6},
        "schedule": {"enable": False, "run_on_start": False},
        "shop_exchange": {"enable": False},
        "storage": {
            "data_dir": "data",
            "credentials_file": "credentials.yaml",
            "log_dir": "logs",
            "log_file": "momolauncher.log",
        },
    }


class _AppCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, _web_config())
        self._p1 = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._p2 = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p1.stop)
        # 只允许回环监听：桌面本地 API 一律绑定 127.0.0.1。
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self._server = None

    def start_server(self):
        self._server, _ = web_mod.create_server("127.0.0.1", 0)
        self.port = self._server.server_address[1]
        self._previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = self.app
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.addCleanup(self._close_server)

    def _close_server(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)
        if self._previous is None:
            try:
                del web_mod.Handler.app
            except AttributeError:
                pass
        else:
            web_mod.Handler.app = self._previous

    def _request(self, path, body=None):
        """发送本机请求，返回 (status, body, headers)；headers 用于检查是否误发 Cookie。"""
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers=headers,
            method="GET" if body is None else "POST",
        )
        try:
            with urllib.request.build_opener().open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)

    def request(self, path, body=None):
        status, payload, _headers = self._request(path, body)
        return status, payload

    def wait_for_pending(self, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status, body = self.request("/api/status")
            if status == 200 and body.get("task_verification"):
                return body["task_verification"], body
            time.sleep(0.01)
        raise AssertionError("task_verification pending 未出现")

    def inject_broker(self, *, verify=None, create=None):
        broker = self.app.task_verification
        fake_create = FakeCreate(create if create is not None else {**V3_CAPTCHA, "token": SECRET})
        fake_verify = verify if verify is not None else FakeVerify("QA_CHALLENGE_FROM_BROKER")
        broker._create = fake_create
        broker._verify = fake_verify
        broker._client_factory = lambda: FakeApi()
        return fake_create, fake_verify


class TaskVerificationApiTests(_AppCase):
    def test_status_exposes_daily_tasks_and_null_pending(self):
        self.start_server()
        self.assertEqual(task_verification_mod.TASK_VERIFICATION_TIMEOUT_SECONDS, 180.0)
        self.assertEqual(self.app.task_verification.timeout, 180.0)
        status, body = self.request("/api/status")
        self.assertEqual(status, 200)
        self.assertIn("daily_tasks", body)
        self.assertIn("task_verification", body)
        self.assertIsNone(body["task_verification"])
        daily = body["daily_tasks"]
        self.assertEqual(set(daily), {"date", "ran", "running", "updated_at", "game", "cloud", "bbs"})
        self.assertIs(daily["ran"], False)
        self.assertIs(daily["running"], False)

    def test_complete_and_cancel_route_validation_without_pending(self):
        self.start_server()
        status, body = self.request("/api/task-verification/complete", {})
        self.assertEqual((status, body["ok"]), (400, False))
        self.assertIn("缺少人机验证任务 ID", body["error"])
        status, body = self.request("/api/task-verification/complete", {"id": "nope", "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"})
        self.assertEqual((status, body["ok"]), (400, False))
        self.assertIn("过期或已使用", body["error"])
        status, body = self.request("/api/task-verification/cancel", {})
        self.assertEqual(status, 400)
        status, body = self.request("/api/task-verification/cancel", {"id": "nope"})
        self.assertEqual((status, body), (200, {"ok": True, "cancelled": False}))
        status, body = self.request("/api/task-verification/complete")
        self.assertEqual(status, 404)

    def test_run_all_with_broker_complete_end_to_end(self):
        self.start_server()
        create, verify = self.inject_broker()
        captured = {}
        holder: dict = {}

        def fake_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None, manual_challenge=None):
            captured["manual"] = manual_challenge
            captured["running"] = self.app.status()["daily_tasks"]["running"]
            emit_component("# 账号 1/1: 测试账号", "task")
            emit_component("== 米游币社区任务 ==", "bbs")
            emit_component("米游币今日进度：已获得 60，还可获得 40，预计总共可获得 100", "bbs")
            emit_component("智能模式本次执行任务：社区签到", "bbs")
            challenge = manual_challenge("大别野 社区签到", dict(ACCOUNT), dict(DEVICE), object())
            captured["challenge"] = challenge
            if challenge:
                emit_component("大别野 社区签到成功", "bbs")
                emit_component("米游币成功项：大别野社区签到", "bbs")
            else:
                emit_component("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", "bbs")
                emit_component("米游币失败项：大别野社区签到触发人机验证", "bbs")
            emit_component("社区任务结束：今日已得 80，还能获得 20，当前总计 999", "bbs")
            emit_component("米游币任务汇总：成功 1，失败 0，跳过 0，今日总共可获得 100，实际已获得 80，本次新增 20", "bbs")
            return []

        def worker():
            holder["result"] = self.app.run_all()

        with patch.object(web_mod, "run_tasks", fake_run_tasks):
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            pending, status_body = self.wait_for_pending()
            self.assertEqual(pending["account"], "测试账号")
            self.assertEqual(pending["scene"], "大别野 社区签到")
            self.assertEqual(pending["message"], "完成验证后将自动重试社区签到")
            self.assertEqual(pending["captcha"]["version"], "v3")
            self.assertEqual(pending["captcha"]["gt"], "qa-gt")
            self.assertEqual(pending["captcha"]["challenge"], "qa-challenge")
            self.assertNotIn(SECRET, json.dumps(pending, ensure_ascii=False))
            self.assertIs(status_body["daily_tasks"]["running"], True)
            self.assertIs(status_body["daily_tasks"]["ran"], True)
            # 等待期间 daily_tasks 已含进度
            self.assertEqual(status_body["daily_tasks"]["bbs"]["received"], 60)
            self.assertEqual(status_body["daily_tasks"]["bbs"]["possible"], 100)
            self.assertEqual(status_body["daily_tasks"]["bbs"]["forums"][0]["status"], "not_run")
            # 提交人工验证
            status, body = self.request("/api/task-verification/complete", {
                "id": pending["id"],
                "geetest_challenge": "ch-1",
                "geetest_validate": "va-1",
                "geetest_seccode": "se-1",
            })
            self.assertEqual((status, body), (200, {"ok": True, "verified": True}))
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(holder.get("result"), [])
        self.assertEqual(captured["challenge"], "QA_CHALLENGE_FROM_BROKER")
        self.assertIs(captured["manual"].__self__, self.app.task_verification)
        self.assertIs(captured["manual"].__func__, TaskVerificationBroker.request_challenge)
        self.assertIs(captured["running"], True)
        self.assertEqual(len(create.calls), 1)
        self.assertEqual(create.calls[0]["account"]["name"], "测试账号")
        self.assertEqual(create.calls[0]["client"] is not None, True)
        self.assertEqual(len(verify.calls), 1)
        self.assertEqual(verify.calls[0]["version"], "v3")
        self.assertEqual(verify.calls[0]["validate"]["geetest_challenge"], "ch-1")
        status, body = self.request("/api/status")
        self.assertIsNone(body["task_verification"])
        daily = body["daily_tasks"]
        self.assertIs(daily["ran"], True)
        self.assertIs(daily["running"], False)
        self.assertEqual(daily["date"], time.strftime("%Y-%m-%d"))
        self.assertTrue(daily["bbs"]["ran"])
        self.assertEqual(daily["bbs"]["forums"][0]["status"], "done")
        self.assertEqual(daily["bbs"]["items"][0]["status"], "done")
        self.assertEqual(daily["bbs"]["counts"], {"read": 0, "like": 0, "share": 0})
        self.assertEqual(daily["bbs"]["failures"], [])
        self.assertEqual(
            (daily["bbs"]["received"], daily["bbs"]["can_get"], daily["bbs"]["possible"], daily["bbs"]["total"]),
            (80, 20, 100, 999),
        )
        # 落盘文件：仅在 data/ 下，且不含任何 cookie / stoken / captcha 值
        status_file = self.root / "data" / "daily-status.json"
        self.assertTrue(status_file.is_file())
        raw = status_file.read_text(encoding="utf-8")
        for forbidden in ("QA_FAKE_STOKEN", "ltoken_v2=t", "QA_CHALLENGE_FROM_BROKER", "qa-gt", "qa-challenge"):
            self.assertNotIn(forbidden, raw)
        self.assertEqual(json.loads(raw)["date"], daily["date"])

    def test_run_all_cancel_end_to_end_marks_verify_and_failure(self):
        self.start_server()
        self.inject_broker()
        holder: dict = {}

        def fake_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None, manual_challenge=None):
            emit_component("# 账号 1/1: 测试账号", "task")
            emit_component("== 米游币社区任务 ==", "bbs")
            emit_component("米游币今日进度：已获得 80，还可获得 0，预计总共可获得 80", "bbs")
            emit_component("智能模式本次执行任务：社区签到", "bbs")
            challenge = manual_challenge("大别野 社区签到", dict(ACCOUNT), dict(DEVICE), object())
            if not challenge:
                emit_component("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", "bbs")
                emit_component("米游币失败项：大别野社区签到触发人机验证", "bbs")
            emit_component("米游币任务汇总：成功 0，失败 1，跳过 0，今日总共可获得 80，实际已获得 80，本次新增 0", "bbs")
            return []

        with patch.object(web_mod, "run_tasks", fake_run_tasks):
            thread = threading.Thread(target=lambda: holder.setdefault("result", self.app.run_all()), daemon=True)
            thread.start()
            pending, _ = self.wait_for_pending()
            status, body = self.request("/api/task-verification/cancel", {"id": pending["id"]})
            self.assertEqual((status, body), (200, {"ok": True, "cancelled": True}))
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            status, body = self.request("/api/status")
        self.assertIsNone(body["task_verification"])
        daily = body["daily_tasks"]
        self.assertIs(daily["running"], False)
        self.assertEqual(daily["bbs"]["forums"], [{"id": "5", "name": "大别野", "status": "verify", "note": "触发人机验证，未完成或已取消"}])
        self.assertEqual(daily["bbs"]["items"][0]["status"], "verify")
        self.assertIn("大别野社区签到触发人机验证", daily["bbs"]["failures"])
        self.assertEqual(daily["bbs"]["possible"], 80)
        self.assertEqual(daily["bbs"]["can_get"], 0)

    def test_run_all_complete_failure_http_400_wakes_task(self):
        self.start_server()
        self.inject_broker(verify=FakeVerify(error=BBSVerificationError("人机验证校验失败：安全验证票据无效或已过期（10306），请重新验证")))
        holder: dict = {}

        def fake_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None, manual_challenge=None):
            emit_component("# 账号 1/1: 测试账号", "task")
            emit_component("== 米游币社区任务 ==", "bbs")
            emit_component("米游币今日进度：已获得 10，还可获得 90，预计总共可获得 100", "bbs")
            challenge = manual_challenge("大别野 社区签到", dict(ACCOUNT), dict(DEVICE), object())
            holder["challenge"] = challenge
            emit_component("大别野 社区签到 触发人机验证，未完成或已取消，已跳过", "bbs")
            emit_component("米游币失败项：大别野社区签到触发人机验证", "bbs")
            return []

        with patch.object(web_mod, "run_tasks", fake_run_tasks):
            thread = threading.Thread(target=lambda: holder.setdefault("result", self.app.run_all()), daemon=True)
            thread.start()
            pending, _ = self.wait_for_pending()
            status, body = self.request("/api/task-verification/complete", {
                "id": pending["id"], "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c",
            })
            self.assertEqual(status, 400)
            self.assertEqual(body["ok"], False)
            self.assertIn("10306", body["error"])
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            status, state = self.request("/api/status")
        self.assertIsNone(state["task_verification"])
        self.assertEqual(holder["challenge"], "")
        self.assertEqual(state["daily_tasks"]["bbs"]["forums"][0]["status"], "verify")
        self.assertEqual(state["daily_tasks"]["running"], False)

    def test_run_all_exception_still_finishes_daily_status(self):
        self.start_server()

        def boom(*args, **kwargs):
            raise RuntimeError("QA boom")

        with patch.object(web_mod, "run_tasks", boom):
            with self.assertRaises(RuntimeError):
                self.app.run_all()
        status, body = self.request("/api/status")
        self.assertEqual(status, 200)
        self.assertIs(body["daily_tasks"]["ran"], True)
        self.assertIs(body["daily_tasks"]["running"], False)
        self.assertIsNone(body["task_verification"])

    def test_stop_wakes_pending_task_thread_quickly(self):
        self.start_server()
        self.inject_broker()
        holder: dict = {}
        broker = self.app.task_verification

        def worker():
            holder["value"] = broker.request_challenge("大别野 社区签到", dict(ACCOUNT), dict(DEVICE), object())

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        pending, _ = self.wait_for_pending()
        self.assertIsNotNone(pending)
        started = time.time()
        self.app.stop()
        thread.join(timeout=3)
        elapsed = time.time() - started
        self.assertFalse(thread.is_alive(), "stop() 后任务线程仍在等待人工验证")
        self.assertLess(elapsed, 2.5)
        self.assertEqual(holder["value"], "")
        status, body = self.request("/api/status")
        self.assertIsNone(body["task_verification"])


class TaskVerificationLocalOnlyTests(_AppCase):
    """12242：任务验证接口只允许本机回环；无 Web 密码/登录，非回环统一 403。"""

    def test_non_local_task_routes_are_403_without_pending(self):
        self.start_server()
        fake = FakeApi(get_responses=[_retcode(0, "OK", V3_CAPTCHA)], post_responses=[_ok()])
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False), patch.object(
            web_mod, "ApiClient", return_value=fake
        ):
            # 带 JSON 请求体的非回环 POST 也必须稳定读到 403（服务端拒绝前排空请求体）
            s1, b1 = self.request("/api/task-verification/cancel", {"id": "x"})
            s2, b2 = self.request(
                "/api/task-verification/complete",
                {"id": "x", "geetest_challenge": "a", "geetest_validate": "b", "geetest_seccode": "c"},
            )
            s3, b3 = self.request("/api/status")
        for label, status, payload in (
            ("POST /api/task-verification/cancel", s1, b1),
            ("POST /api/task-verification/complete", s2, b2),
            ("GET /api/status", s3, b3),
        ):
            with self.subTest(route=label):
                self.assertEqual((status, payload), (403, {"ok": False, "error": "仅允许本机访问"}))
        self.assertEqual(fake.calls, [], "非回环请求不得触达上游 create/verify")
        self.assertIsNone(self.app.task_verification.pending_snapshot())
        self.assertEqual(self.app.task_verification._pending, {})

    def test_auth_routes_removed_and_task_routes_work_without_login(self):
        self.start_server()
        for path, body in (
            ("/api/auth/status", None),
            ("/api/auth/login", {"password": "anything"}),
            ("/api/auth/setup", {"password": "anything"}),
        ):
            with self.subTest(path=path):
                status, payload, headers = self._request(path, body)
                self.assertEqual(status, 404, path)
                self.assertIs(payload["ok"], False, path)
                self.assertNotIn("need_auth", payload)
                self.assertNotIn("password_set", payload)
                self.assertIsNone(headers.get("Set-Cookie"), path)
        for name in ("need_auth", "password_is_set", "auth_setup", "auth_login", "auth_status", "_sessions"):
            self.assertFalse(hasattr(self.app, name), name)
        self.assertNotIn("web", self.app.config)
        # 本机回环无需登录即可使用任务验证接口
        status, payload, headers = self._request("/api/task-verification/cancel", {"id": "nope"})
        self.assertEqual((status, payload), (200, {"ok": True, "cancelled": False}))
        self.assertIsNone(headers.get("Set-Cookie"))
        status, payload = self.request("/api/task-verification/complete", {"id": "nope"})
        self.assertEqual((status, payload["ok"]), (400, False))
        self.assertIn("过期或已使用", payload["error"])
        status, payload, headers = self._request("/api/status")
        self.assertEqual(status, 200)
        self.assertIsNone(payload["task_verification"])
        self.assertIsNone(headers.get("Set-Cookie"))


# ---------------------------------------------------------------------------
# 旧自动打码不得回归
# ---------------------------------------------------------------------------
class AutoCaptchaStaysRemovedTests(unittest.TestCase):
    def test_captcha_module_still_absent_and_no_auto_solve_hooks(self):
        self.assertIsNone(importlib.util.find_spec("momolauncher.core.captcha"))
        source = pathlib.Path(verification_mod.__file__).read_text(encoding="utf-8")
        for needle in ("damagou", "pushplus", "captcha.solve", "is_enabled(config)"):
            self.assertNotIn(needle, source)
        self.assertIsNotNone(task_verification_mod.TaskVerificationBroker)

    def test_bbs_tasks_has_no_auto_recognition_imports(self):
        source = pathlib.Path(bbs_mod.__file__).read_text(encoding="utf-8")
        for needle in ("from ..core import captcha", "captcha.is_enabled", "captcha.solve", "captcha.parse_task", "damagou"):
            self.assertNotIn(needle, source)

    def test_verifier_default_sends_exactly_one_request(self):
        responses = [_retcode(1034, "risk")]
        seen = []
        verifier = Verifier(None, {}, dict(ACCOUNT), dict(DEVICE))  # type: ignore[arg-type]
        data = verifier.send(lambda extra: seen.append(extra) or responses.pop(0), "大别野 社区签到")
        self.assertEqual(data["retcode"], 1034)
        self.assertEqual(seen, [{}])


if __name__ == "__main__":
    unittest.main(verbosity=2)
