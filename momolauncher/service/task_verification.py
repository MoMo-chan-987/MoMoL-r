# -*- coding: utf-8 -*-
"""米游币 BBS 1034 人工 Geetest 验证 broker（Web 端专用）。

任务线程在 BBS 请求首次返回 1034 时，经 ``Verifier.manual_challenge`` 调到这里：

1. ``request_challenge``：用任务自己的 ``client`` 调 ``create_bbs_verification`` 申请一次 Geetest；
   生成一次性 ``id``，把 pending 存进内存并 ``Event.wait(timeout)``；最多只保留一个 pending。
2. 前端轮询 ``GET /api/status`` 的 ``task_verification`` 看到 pending，人工完成滑块后
   ``POST /api/task-verification/complete``；HTTP 线程调 ``verify_bbs_verification`` 换得
   ``x-rpc-challenge``，写入记录并唤醒任务线程。
3. 任务线程拿到 challenge 后由 ``Verifier`` 带 ``x-rpc-challenge`` 重试原请求一次。

任何一步失败（create 失败 / 校验失败 / 缺字段 / 用户取消 / 等待超时 / Web 停止）都保证
唤醒等待中的任务线程并返回空串，让它把这次请求按原样记为失败并继续后续任务，绝不永久挂起。
pending 只存在内存中，不写盘、不写日志；对外快照只包含白名单 captcha 与账号名/场景。
"""

from __future__ import annotations

import copy
import secrets
import threading
import time
from typing import Any, Callable, Mapping

from ..core import verification as verification_core
from ..core.http import ApiClient
from ..core.verification import (
    BBSVerificationError,
    create_bbs_verification,
    normalize_bbs_captcha,
    verify_bbs_verification,
)

# 默认 create/verify 在模块里保留原函数引用：调用时解析可让测试方便地 patch 任意一边
_DEFAULT_CREATE = create_bbs_verification
_DEFAULT_VERIFY = verify_bbs_verification

# 等待人工完成滑块的最长时间（秒）；超时后任务线程立刻被唤醒并跳过本次请求
TASK_VERIFICATION_TIMEOUT_SECONDS = 180.0
# complete 已取走 pending、正在调 verify 时，任务线程最多再等这么久（verify 自身有 20s 超时）
VERIFY_INFLIGHT_GRACE_SECONDS = 30.0

EmitFn = Callable[[str], None]
CreateFn = Callable[..., dict[str, Any]]
VerifyFn = Callable[..., str]
ClientFactory = Callable[[], Any]


def _scene_action(scene: str) -> str:
    """从 scene 提取动作文案：``大别野 社区签到`` → ``社区签到``，用于 pending.message。"""

    text = str(scene or "").strip()
    if not text:
        return "当前操作"
    head, sep, tail = text.rpartition(" ")
    if sep and tail.strip():
        return tail.strip()
    return text


class TaskVerificationBroker:
    """管理一个待人工完成的 BBS 验证任务（pending / Event / timeout / complete / cancel）。"""

    def __init__(
        self,
        *,
        emit: EmitFn | None = None,
        timeout: float | None = None,
        create_verification: CreateFn | None = None,
        verify_verification: VerifyFn | None = None,
        client_factory: ClientFactory | None = None,
        clock: Callable[[], float] | None = None,
        wall_clock: Callable[[], float] | None = None,
    ) -> None:
        self._emit = emit or (lambda message: None)
        # 允许测试注入很短的时间；生产默认 180 秒
        self.timeout = max(float(TASK_VERIFICATION_TIMEOUT_SECONDS if timeout is None else timeout), 0.01)
        # 显式注入（测试用）优先；未注入时在调用时解析模块级函数，便于 patch
        self._create = create_verification
        self._verify = verify_verification
        self._client_factory: ClientFactory = client_factory or (lambda: ApiClient(timeout=20.0))
        self._monotonic = clock or time.monotonic
        self._wall = wall_clock or time.time
        self._lock = threading.RLock()
        # 最多一个 pending：id -> record（record 含内部 account/device/event，不进快照）
        self._pending: dict[str, dict[str, Any]] = {}

    # ---- 内部工具 ------------------------------------------------------
    def _resolve_create(self) -> CreateFn:
        if self._create is not None:
            return self._create
        # 优先尊重对 task_verification.create_bbs_verification 的 patch，其次 core.verification 的 patch
        if create_bbs_verification is not _DEFAULT_CREATE:
            return create_bbs_verification
        return verification_core.create_bbs_verification

    def _resolve_verify(self) -> VerifyFn:
        if self._verify is not None:
            return self._verify
        if verify_bbs_verification is not _DEFAULT_VERIFY:
            return verify_bbs_verification
        return verification_core.verify_bbs_verification

    def _log(self, message: str) -> None:
        try:
            self._emit(message)
        except Exception:  # noqa: BLE001 - 日志失败不能影响任务
            pass

    @staticmethod
    def _public_record(record: Mapping[str, Any]) -> dict[str, Any]:
        """对外快照：只暴露前端画 Geetest 需要的字段，不含账号凭据 / device / token。"""

        return {
            "id": str(record.get("id") or ""),
            "account": str(record.get("account") or ""),
            "scene": str(record.get("scene") or ""),
            "message": str(record.get("message") or ""),
            "captcha": copy.deepcopy(record.get("captcha") or {}),
            "expires_at": int(record.get("expires_at") or 0),
        }

    def pending_snapshot(self) -> dict[str, Any] | None:
        """给 ``GET /api/status`` 的 ``task_verification``：无 pending 或已过期时为 None。"""

        now = self._monotonic()
        with self._lock:
            for record in self._pending.values():
                if record.get("outcome") is None and float(record.get("expires_monotonic") or 0) > now:
                    return self._public_record(record)
        return None

    def has_pending(self) -> bool:
        return self.pending_snapshot() is not None

    # ---- 任务线程：申请验证并等待人工完成 ------------------------------
    def request_challenge(
        self,
        scene: str,
        account: Mapping[str, Any] | None,
        device: Mapping[str, Any] | None,
        client: Any,
    ) -> str:
        """在任务线程里调用：申请 Geetest → 挂 pending → 等待 complete/cancel/timeout。

        返回可用的 ``x-rpc-challenge``；任何失败/取消/超时都返回空串（任务按失败跳过）。
        """

        scene = str(scene or "").strip() or "社区任务"
        account_dict: dict[str, Any] = dict(account or {})
        device_dict: dict[str, Any] = dict(device or {})
        account_name = str(account_dict.get("name") or account_dict.get("stuid") or "未命名账号")

        try:
            raw_captcha = self._resolve_create()(client, account_dict, device_dict)
            # 再过一遍白名单规范化：即使注入的 create 返回了多余字段/ token 也不会进入 pending
            captcha = normalize_bbs_captcha(raw_captcha)
        except Exception as exc:  # noqa: BLE001 - 发起失败只跳过本次请求，不打断任务
            message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            self._log(f"账号 {account_name} 的 {scene} 触发 1034，但发起人机验证失败：{message}")
            return ""

        verify_id = secrets.token_urlsafe(24)
        now_mono = self._monotonic()
        now_wall = self._wall()
        record: dict[str, Any] = {
            "id": verify_id,
            "account": account_name,
            "scene": scene,
            "message": f"完成验证后将自动重试{_scene_action(scene)}",
            "captcha": copy.deepcopy(captcha),
            # 仅内部用于 complete 时调 verify；绝不进入快照 / 日志
            "account_snapshot": copy.deepcopy(account_dict),
            "device_snapshot": copy.deepcopy(device_dict),
            "created_monotonic": now_mono,
            "expires_monotonic": now_mono + self.timeout,
            "expires_at": int(now_wall + self.timeout),
            "event": threading.Event(),
            "outcome": None,  # None | verifying | completed | failed | cancelled | timeout
            "challenge": "",
            "error": "",
        }

        superseded: list[dict[str, Any]] = []
        with self._lock:
            # 正常情况下串行任务不会同时有两个 pending；若出现（旧残留等），旧的按取消唤醒
            for old_id, old in list(self._pending.items()):
                self._pending.pop(old_id, None)
                if old.get("outcome") is None:
                    old["outcome"] = "cancelled"
                    superseded.append(old)
            self._pending[verify_id] = record
        for old in superseded:
            old["event"].set()
            self._log(f"账号 {old.get('account')} 的 {old.get('scene')} 人机验证已被新的验证取代，已跳过")

        self._log(
            f"账号 {account_name} 的 {scene} 触发 1034 人机验证，等待人工完成"
            f"（{int(round(self.timeout))} 秒内有效）"
        )

        finished = record["event"].wait(timeout=self.timeout)
        log_timeout = False
        with self._lock:
            if self._pending.get(verify_id) is record:
                self._pending.pop(verify_id, None)
                if record["outcome"] is None:
                    record["outcome"] = "timeout"
                    log_timeout = True
            outcome = str(record["outcome"] or ("timeout" if not finished else "cancelled"))
        if outcome == "timeout" and log_timeout:
            self._log(f"账号 {account_name} 的 {scene} 人机验证等待超时（{int(round(self.timeout))} 秒），已跳过")

        if outcome == "verifying":
            # 用户恰好在超时边界提交：complete 正在校验，等它给出最终结果（verify 自身有超时上限）
            record["event"].wait(timeout=VERIFY_INFLIGHT_GRACE_SECONDS)
            with self._lock:
                outcome = str(record["outcome"] or "timeout")
            if outcome == "timeout":
                self._log(f"账号 {account_name} 的 {scene} 人机验证等待超时，已跳过")

        with self._lock:
            challenge = str(record.get("challenge") or "")
        if outcome == "completed" and challenge:
            return challenge
        if outcome == "failed":
            # complete() 已经记录失败原因；这里只补一句任务侧结果
            self._log(f"账号 {account_name} 的 {scene} 人机验证失败，本次请求已跳过")
        elif outcome == "cancelled":
            self._log(f"账号 {account_name} 的 {scene} 人机验证未完成，本次请求已跳过")
        elif outcome == "timeout" and not log_timeout:
            # 其他路径（如 pending_snapshot 清理等）已记录过超时
            pass
        return ""

    # ---- HTTP 线程：完成 / 取消 -----------------------------------------
    def complete(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """提交人工验证结果；成功返回 ``{"ok": True, "verified": True}``，失败抛 ValueError。"""

        if not isinstance(payload, Mapping):
            raise ValueError("人机验证结果格式异常，请重新验证")
        verify_id = str(payload.get("id") or "").strip()
        if not verify_id:
            raise ValueError("缺少人机验证任务 ID，请重新验证")

        now = self._monotonic()
        record: dict[str, Any] | None = None
        expired = False
        with self._lock:
            record = self._pending.get(verify_id)
            if record is not None:
                if float(record.get("expires_monotonic") or 0) <= now:
                    # 已过期的 pending 直接按超时唤醒任务线程，不能再提交
                    self._pending.pop(verify_id, None)
                    record["outcome"] = "timeout"
                    record["event"].set()
                    expired = True
                else:
                    # 一次性消费：立刻从 pending 移除，防止重复提交；校验结果通过 Event 交给任务线程
                    self._pending.pop(verify_id, None)
                    record["outcome"] = "verifying"
        if record is None:
            raise ValueError("人机验证已过期或已使用，请重新验证")
        if expired:
            self._log(f"账号 {record.get('account')} 的 {record.get('scene')} 人机验证已超时，已跳过")
            raise ValueError("人机验证已超时，请重新验证")

        account_name = str(record.get("account") or "")
        scene = str(record.get("scene") or "")
        version = str((record.get("captcha") or {}).get("version") or "")
        account = record.get("account_snapshot") or {}
        device = record.get("device_snapshot") or {}
        challenge = ""
        error_message = ""
        try:
            challenge = self._call_verify(account, device, payload, version)
            challenge = str(challenge or "").strip()
            if not challenge:
                raise BBSVerificationError("人机验证已通过，但接口没有返回可用的验证凭证，请重新验证")
            outcome = "completed"
        except Exception as exc:  # noqa: BLE001 - 任何失败都必须唤醒任务线程
            outcome = "failed"
            error_message = getattr(exc, "message", None) or str(exc) or "人机验证失败，请重新验证"

        with self._lock:
            record["outcome"] = outcome
            record["challenge"] = challenge if outcome == "completed" else ""
            record["error"] = error_message
            record["event"].set()

        if outcome == "completed":
            self._log(f"账号 {account_name} 的 {scene} 人工验证通过，正在重试任务")
            return {"ok": True, "verified": True}
        self._log(f"账号 {account_name} 的 {scene} 人工验证失败：{error_message}")
        raise ValueError(error_message or "人机验证失败，请重新验证")

    def _call_verify(
        self,
        account: dict[str, Any],
        device: dict[str, Any],
        payload: Mapping[str, Any],
        version: str,
    ) -> str:
        """用注入的 client_factory + verify 回调完成校验；兼容带/不带上下文管理器的假 client。"""

        client = self._client_factory()
        validate = dict(payload)
        verify_fn = self._resolve_verify()
        if hasattr(client, "__enter__") and hasattr(client, "__exit__"):
            with client as entered:
                return verify_fn(entered, account, device, validate, version)
        return verify_fn(client, account, device, validate, version)

    def cancel(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """取消 pending 并立刻唤醒任务线程；幂等：已失效/已消费的 id 返回 cancelled=False。"""

        if not isinstance(payload, Mapping):
            raise ValueError("取消人机验证的参数格式异常")
        verify_id = str(payload.get("id") or "").strip()
        if not verify_id:
            raise ValueError("缺少人机验证任务 ID")
        record: dict[str, Any] | None = None
        with self._lock:
            candidate = self._pending.get(verify_id)
            if candidate is not None and candidate.get("outcome") is None:
                self._pending.pop(verify_id, None)
                candidate["outcome"] = "cancelled"
                candidate["event"].set()
                record = candidate
        if record is None:
            return {"ok": True, "cancelled": False}
        self._log(f"账号 {record.get('account')} 的 {record.get('scene')} 人机验证已取消，任务将跳过该请求")
        return {"ok": True, "cancelled": True}

    def cancel_all(self, reason: str = "") -> int:
        """唤醒并清空所有 pending（Web 停止 / 任务收尾时调用），返回被取消的数量。"""

        cancelled: list[dict[str, Any]] = []
        with self._lock:
            for verify_id, record in list(self._pending.items()):
                self._pending.pop(verify_id, None)
                if record.get("outcome") is None:
                    record["outcome"] = "cancelled"
                    record["event"].set()
                    cancelled.append(record)
        suffix = f"（{reason}）" if reason else ""
        for record in cancelled:
            self._log(f"账号 {record.get('account')} 的 {record.get('scene')} 人机验证已取消{suffix}")
        return len(cancelled)
