# -*- coding: utf-8 -*-
"""米游社 App 请求头、1034 人工 Geetest 验证链与请求转发包装。

原「验证码识别」模块（打码狗 / 自定义打码接口）已整体移除：本模块**不做任何自动打码**。

* 社区任务（米游币）遇到 1034 时，由 ``Verifier`` 的可选 ``manual_challenge`` 回调交给
  网页人工完成 Geetest：``create_bbs_verification`` 申请验证 → 前端用户完成滑块 →
  ``verify_bbs_verification`` 换取 ``x-rpc-challenge`` → 带该头重试原请求**一次**。
* 未提供回调（CLI、旧调用方、游戏签到）时仍只发一次请求并原样返回，保持旧行为。
* 原神实时便笺页的 Geetest 人工验证走 ``tasks/daily_note.py`` 的独立链路，与本模块无关。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .. import constants as c
from . import cookies, crypto
from . import device as devicelib
from .http import ApiClient, ApiError

CAPTCHA_RETCODE = 1034

Log = Callable[[str], None]
Send = Callable[[dict[str, str]], dict[str, Any]]
ManualChallenge = Callable[[str], str]

# createVerification 返回给前端的公开字段白名单（v3 / v4 共用；绝不透传 token 等其它字段）
_BBS_CAPTCHA_FIELDS = (
    "gt",
    "challenge",
    "new_captcha",
    "success",
    "captcha_id",
    "risk_type",
    "use_v4",
    "captcha_version",
)
_BBS_V3_FIELDS = ("geetest_challenge", "geetest_validate", "geetest_seccode")
_BBS_V4_FIELDS = ("lot_number", "captcha_output", "pass_token", "gen_time")
_BBS_V3_FIELD_MAX_LENGTH = 2048
_BBS_V4_FIELD_MAX_LENGTH = 4096


class BBSVerificationError(RuntimeError):
    """BBS 人机验证初始化 / 校验失败；``message`` 可直接展示给用户。"""

    def __init__(self, message: str, *, retcode: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.retcode = retcode


def app_headers(account: dict[str, Any], device: dict[str, Any]) -> dict[str, str]:
    """米游社 App 请求头（stoken 鉴权），社区接口和验证码接口共用。"""

    headers = {
        "DS": crypto.ds(web=False),
        "cookie": cookies.stoken_cookie(account),
        "x-rpc-client_type": "2",
        "x-rpc-app_version": c.BBS_VERSION,
        "x-rpc-sys_version": devicelib.sys_version(device),
        "x-rpc-channel": "miyousheluodi",
        "x-rpc-device_id": str(device["id"]),
        "x-rpc-device_name": devicelib.device_name(device),
        "x-rpc-device_model": devicelib.device_model(device),
        "x-rpc-h265_supported": "1",
        "Referer": "https://app.mihoyo.com",
        "Content-Type": "application/json; charset=UTF-8",
        "Host": "bbs-api.miyoushe.com",
        "x-rpc-verify_key": c.PASSPORT_APP_ID,
        "x-rpc-csm_source": "home",
        "User-Agent": "okhttp/4.9.3",
    }
    device_fp = devicelib.effective_fp(device)
    if device_fp:
        headers["x-rpc-device_fp"] = device_fp
    return headers


# ---------------------------------------------------------------------------
# 米游币 / BBS 社区 1034 人工 Geetest 验证链
# ---------------------------------------------------------------------------
def _as_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bbs_error_message(prefix: str, retcode: int, raw_message: Any = "") -> str:
    """把 BBS 验证接口的错误码翻译成用户能理解的中文提示。"""

    detail = str(raw_message or "").strip()
    if retcode == CAPTCHA_RETCODE:
        return f"{prefix}：米游社要求完成人机验证（{retcode}）"
    if retcode == 10306:
        return f"{prefix}：安全验证票据无效或已过期（10306），请重新验证"
    if retcode == 5003:
        return f"{prefix}：设备校验未通过（5003），请在「设备信息」中重新申请 device_fp 后重试"
    if detail:
        return f"{prefix}：{detail}（{retcode}）"
    return f"{prefix}（retcode={retcode}）"


def normalize_bbs_captcha(payload: Any) -> dict[str, Any]:
    """把 ``createVerification`` 的 ``data`` 整理成前端 Geetest 需要的公开字段 + ``version``。

    * v3：``gt`` / ``challenge``（以及 ``new_captcha`` 等公开字段），``version="v3"``；
    * v4：``captcha_id`` / ``risk_type``（以及 ``use_v4`` 等公开字段），``version="v4"``；
    * 只保留白名单字段，任何 token / 凭据 / 上游多余嵌套都不会返回给前端。
    """

    if not isinstance(payload, Mapping):
        raise BBSVerificationError("人机验证初始化结果格式异常，请稍后重试")
    captcha = {
        key: payload[key]
        for key in _BBS_CAPTCHA_FIELDS
        if key in payload and payload[key] is not None
    }
    is_v4 = bool(captcha.get("use_v4")) or (
        not captcha.get("challenge")
        and bool(captcha.get("captcha_id") or (captcha.get("gt") and captcha.get("risk_type")))
    )
    if is_v4:
        captcha_id = str(captcha.get("captcha_id") or captcha.get("gt") or "").strip()
        if not captcha_id:
            raise BBSVerificationError("人机验证初始化结果缺少必要字段，请稍后重试")
        # 极验 v4 前端（initGeetest4）读取 captcha_id；上游只给 gt 时补一个同值字段
        captcha["captcha_id"] = captcha_id
        captcha["version"] = "v4"
        return captcha
    if captcha.get("gt") and captcha.get("challenge"):
        captcha["version"] = "v3"
        return captcha
    raise BBSVerificationError("人机验证初始化结果缺少必要字段，请稍后重试")


def create_bbs_verification(
    client: ApiClient,
    account: Mapping[str, Any],
    device: Mapping[str, Any],
) -> dict[str, Any]:
    """为被 1034 拦截的 BBS 社区请求申请一次人工 Geetest 验证。

    ``GET BBS_CREATE_VERIFICATION_URL?is_high=true``，请求头为 ``app_headers``。
    返回前端可直接交给 ``initGeetest`` / ``initGeetest4`` 的公开字段与 ``version``，
    不包含 token、cookie、device_fp 等任何凭据。
    """

    try:
        headers = app_headers(dict(account), dict(device))
        data = client.get_json(c.BBS_CREATE_VERIFICATION_URL, headers=headers)
    except ApiError as exc:
        raise BBSVerificationError("发起人机验证失败，无法连接米游社验证接口") from exc
    except Exception as exc:  # noqa: BLE001 - 统一转成可展示的验证错误
        raise BBSVerificationError(f"发起人机验证失败：{exc}") from exc
    if not isinstance(data, Mapping):
        raise BBSVerificationError("人机验证初始化结果格式异常，请稍后重试")
    retcode = _as_int(data.get("retcode"), -1)
    if retcode != 0:
        raise BBSVerificationError(
            _bbs_error_message("发起人机验证失败", retcode, data.get("message")),
            retcode=retcode,
        )
    return normalize_bbs_captcha(data.get("data"))


def _verification_field(validate: Mapping[str, Any], key: str, max_length: int) -> str:
    raw = validate.get(key)
    if raw is None or isinstance(raw, (dict, list, bool)):
        raise ValueError("人机验证结果不完整，请重新验证")
    value = str(raw).strip()
    if not value:
        raise ValueError("人机验证结果不完整，请重新验证")
    if len(value) > max_length:
        raise ValueError("人机验证结果过长，请重新验证")
    return value


def verify_bbs_verification(
    client: ApiClient,
    account: Mapping[str, Any],
    device: Mapping[str, Any],
    validate: Mapping[str, Any],
    version: str,
) -> str:
    """提交人工完成的 Geetest 结果，换取可附带在重试请求上的 ``x-rpc-challenge``。

    * v3：``geetest_challenge`` / ``geetest_validate`` / ``geetest_seccode``；
    * v4：``captcha_version="v4"`` + ``lot_number`` / ``captcha_output`` / ``pass_token`` / ``gen_time``；
    * ``POST BBS_VERIFY_VERIFICATION_URL``，请求头为 ``app_headers``；返回值是挑战凭证字符串。
    """

    normalized_version = str(version or "").strip().lower()
    if normalized_version not in ("v3", "v4"):
        raise ValueError("人机验证版本未知，请重新验证")
    if not isinstance(validate, Mapping):
        raise ValueError("人机验证结果格式异常，请重新验证")
    fields: dict[str, str] = {}
    if normalized_version == "v3":
        for key in _BBS_V3_FIELDS:
            fields[key] = _verification_field(validate, key, _BBS_V3_FIELD_MAX_LENGTH)
    else:
        fields["captcha_version"] = "v4"
        for key in _BBS_V4_FIELDS:
            fields[key] = _verification_field(validate, key, _BBS_V4_FIELD_MAX_LENGTH)

    try:
        data = client.post_json(
            c.BBS_VERIFY_VERIFICATION_URL,
            json=fields,
            headers=app_headers(dict(account), dict(device)),
        )
    except ApiError as exc:
        raise BBSVerificationError("提交人机验证失败，无法连接米游社验证接口") from exc
    except Exception as exc:  # noqa: BLE001 - 统一转成可展示的验证错误
        raise BBSVerificationError(f"提交人机验证失败：{exc}") from exc
    if not isinstance(data, Mapping):
        raise BBSVerificationError("人机验证校验结果格式异常，请稍后重试")
    retcode = _as_int(data.get("retcode"), -1)
    if retcode != 0:
        raise BBSVerificationError(
            _bbs_error_message("人机验证校验失败", retcode, data.get("message")),
            retcode=retcode,
        )
    payload = data.get("data")
    challenge = str(payload.get("challenge") or "").strip() if isinstance(payload, Mapping) else ""
    if not challenge:
        raise BBSVerificationError("人机验证已通过，但接口没有返回可用的验证凭证，请重新验证")
    return challenge


class Verifier:
    """请求转发包装：不做自动打码；可选人工验证回调 + 带 challenge 重试一次。

    ``manual_challenge(scene) -> str`` 由 Web 端 broker 提供：首次请求返回 1034 时调用，
    回调返回 non-empty challenge 就带 ``x-rpc-challenge`` 重试**一次**（不循环）；回调返回空
    （用户取消 / 超时 / 验证失败）则原样返回最初那次 1034 响应。未提供回调时行为与旧版一致：
    只请求一次并原样返回，由调用方自行检查 1034。
    """

    def __init__(
        self,
        client: ApiClient,
        config: dict[str, Any],
        account: dict[str, Any],
        device: dict[str, Any],
        emit: Log | None = None,
        manual_challenge: ManualChallenge | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self.account = account
        self.device = device
        self.emit = emit
        self.manual_challenge = manual_challenge

    def send(self, request: Send, scene: str = "", log: Log | None = None) -> dict[str, Any]:
        data = request({})
        if data.get("retcode") != CAPTCHA_RETCODE:
            return data
        callback = self.manual_challenge
        if callback is None:
            return data
        note = log or self.emit
        scene_label = str(scene or "").strip() or "当前操作"
        challenge = ""
        try:
            challenge = str(callback(scene_label) or "").strip()
        except Exception as exc:  # noqa: BLE001 - 人工验证失败不能打断任务
            if note:
                note(f"{scene_label} 人工验证处理异常: {exc}")
            return data
        if not challenge:
            return data
        if note:
            note(f"{scene_label} 已通过人工验证，正在重试")
        return request({"x-rpc-challenge": challenge})

    def get(
        self,
        url: str,
        headers: Callable[[], dict[str, str]],
        scene: str = "",
        log: Log | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.send(
            lambda extra: self.client.get_json(url, headers={**headers(), **extra}, **kwargs),
            scene,
            log,
        )

    def post(
        self,
        url: str,
        headers: Callable[[], dict[str, str]],
        scene: str = "",
        log: Log | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.send(
            lambda extra: self.client.post_json(url, headers={**headers(), **extra}, **kwargs),
            scene,
            log,
        )
