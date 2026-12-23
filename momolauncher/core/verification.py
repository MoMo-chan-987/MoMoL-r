# -*- coding: utf-8 -*-
"""米游社 App 请求头与 1034 人机验证占位。

原「验证码识别」模块（打码狗 / 自定义打码接口）已整体移除：本模块不再自动打码或重试，
只保留 App 请求头生成与一个只发一次请求的轻量 ``Verifier`` 包装；遇到 1034 时由调用方
提示并跳过。原神实时便笺页的 Geetest 人工验证走 ``tasks/daily_note.py`` 的独立链路，
不使用本模块的自动识别。
"""

from __future__ import annotations

from typing import Any, Callable

from .. import constants as c
from . import cookies, crypto
from . import device as devicelib
from .http import ApiClient

CAPTCHA_RETCODE = 1034

Log = Callable[[str], None]
Send = Callable[[dict[str, str]], dict[str, Any]]


def app_headers(account: dict[str, Any], device: dict[str, Any]) -> dict[str, str]:
    """米游社 App 请求头（stoken 鉴权）。"""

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


class Verifier:
    """兼容旧调用方的转发包装：不识别/不绕过验证码，只发送一次请求并原样返回。

    调用方（游戏签到 / 米游币 / 登录）自行检查 ``retcode == 1034`` 并提示跳过；
    登录 AIGIS 仍会抛 ``AigisRequired`` 交给网页人工 Geetest。
    """

    def __init__(
        self,
        client: ApiClient,
        config: dict[str, Any],
        account: dict[str, Any],
        device: dict[str, Any],
        emit: Log | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self.account = account
        self.device = device
        self.emit = emit

    def send(self, request: Send, scene: str = "", log: Log | None = None) -> dict[str, Any]:
        return request({})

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
