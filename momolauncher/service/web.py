# -*- coding: utf-8 -*-
"""桌面版本地回环后端：为 WebView2 内嵌界面提供静态资源与本地 API。

从 12242 起不再提供独立浏览器 Web 控制台、外网监听或密码认证；服务固定仅监听
``127.0.0.1``，并拒绝非回环客户端。这里的「内嵌界面」是桌面窗口自身的渲染层。
"""

from __future__ import annotations

import base64
import copy
import ctypes
import errno
import hashlib
import io
import json
import mimetypes
import os
import pathlib
import secrets
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

import qrcode

from ..auth.login import AigisRequired, CaptchaLogin, QRLogin, _QrRefreshed
from ..core import cookies
from ..core import desktop as desktoplib
from ..core import device as devicelib
from ..core import gfu as gfulib
from ..core import updater as updaterlib
from ..core.config import (
    bind_shop_plan_accounts,
    find_account_index_by_stuid,
    find_shop_plan,
    load_config,
    log_path,
    normalize_config,
    parse_bool,
    preserve_account_cloud_tokens,
    preserve_official_settings,
    preserve_shop_plan_runtime,
    save_config,
    validate_official_background,
    validate_unique_account_uids,
)
from ..core.http import ApiClient
from ..core.logs import append_log, configure_logger, format_line
from ..core.profile import fetch_avatar_url
from ..tasks.daily_note import (
    DailyNoteError,
    RISK_RETCODES,
    create_note_verification,
    verify_note_verification,
)
from ..tasks.shop_exchange import BJT, ShopExchange
from .daily_status import DailyStatus, daily_status_path
from .daily_note import query_daily_notes
from .exchange_scheduler import ExchangeScheduler
from .launch_feedback import LaunchCapture, build_exm_launch_lines, build_exm_redirect_parameters
from .launch_policy import LaunchPolicyError, LaunchPolicyService
from .official_content import OfficialContent
from .runner import run_tasks
from .scheduler import DailyScheduler
from .task_verification import TaskVerificationBroker
from .update_installer import (
    UpdateInstallBusy,
    UpdateInstallError,
    UpdateInstallNotCancellable,
    UpdateInstaller,
)

WEB_ROOT = pathlib.Path(__file__).resolve().parents[1] / "webui"

# 标准库的 mimetypes 在部分环境（含 Docker 的 Python 3.11）不认识 .webp，
# 不注册的话头像会被当成 application/octet-stream 发出去
mimetypes.add_type("image/webp", ".webp")

# 账号头像的缓存时间：取到的留一天，没取到的（网络、接口异常）过几分钟再试
AVATAR_CACHE_SECONDS = 24 * 3600
AVATAR_RETRY_SECONDS = 300
AVATAR_MAX_UIDS = 20

# 自动检查更新：启动延迟、失败重试间隔、进入页面自动检测的防抖窗口
UPDATE_STARTUP_DELAY_SECONDS = 2.0
UPDATE_RETRY_ON_ERROR_SECONDS = 15 * 60
UPDATE_PAGE_CHECK_COOLDOWN_SECONDS = 30.0

# 实时便笺人工人机验证：一次验证任务 10 分钟内有效；验证通过后拿到的
# x-rpc-challenge 只在内存中短期复用（后续 dailyNote 请求携带），不落盘。
NOTE_VERIFICATION_TTL_SECONDS = 600
NOTE_CHALLENGE_TTL_SECONDS = 300

# 兑换失败后读取下次开抢时间的尝试次数（两次之间隔 1 秒）
NEXT_TIME_LOOKUP_TRIES = 3


def summarize_exchange_result(result: dict[str, Any]) -> str:
    """写进计划 last_result 的一句话。执行本身出了异常时没有 retcode，直接用异常说明。"""
    if result.get("error"):
        return str(result.get("message") or "异常")
    return f"{result.get('message', '未知结果')}({result.get('retcode')})，请求 {result.get('attempt', 1)} 次"


class WebApp:
    def __init__(self, config_path: pathlib.Path, host: str = "127.0.0.1", port: int = 5890) -> None:
        if not desktoplib.loopback_client(host):
            raise ValueError("仅支持本机回环监听")
        self.config_path = config_path
        self.config = load_config(config_path)
        self.host = host
        self.port = port
        self.log_file = log_path(config_path, self.config)
        configure_logger(self.log_file)
        self.lock = threading.RLock()
        self.logs: list[str] = []
        self.login_state: dict[str, Any] = {"running": False, "status": "idle"}
        self._qr_refresh = threading.Event()
        self._login_cancel = threading.Event()
        self._login_generation = 0
        # 官方内容（仅原神）：配置通过 self._config_snapshot() 在 self.lock 下实时读取
        self.official = OfficialContent(
            config_path,
            self._config_snapshot,
            log=lambda message: self.log(message, "official"),
        )
        self.launch_policy = LaunchPolicyService(
            config_path,
            self._config_snapshot,
            log=lambda message: self.log(message, "policy"),
        )
        self.scheduler = DailyScheduler(self.config, self.run_all, lambda message: self.log(message, "scheduler"))
        self.exchange_scheduler = ExchangeScheduler(
            self.config,
            self.run_shop_exchange_plan,
            lambda message: self.log(message, "exchange"),
        )
        # 实时便笺 1034 人工验证：id -> 待提交的验证任务；账号名 -> (challenge, 到期 monotonic)
        self._note_verifications: dict[str, dict[str, Any]] = {}
        self._note_challenges: dict[str, tuple[str, float]] = {}
        # 米游币 BBS 1034 人工 Geetest：broker 只保存内存 pending，由 /api/task-verification/* 完成/取消
        # 超时默认 180s（task_verification.TASK_VERIFICATION_TIMEOUT_SECONDS）；可在测试里改 app.task_verification.timeout
        self.task_verification = TaskVerificationBroker(emit=lambda message: self.log(message, "bbs"))
        # 首页「今日任务」：解析 run_all 消息流；持久化到 data/daily-status.json（今天的数据重启可读回）
        self.daily_status = DailyStatus(
            daily_status_path(config_path, self.config),
            config_provider=lambda: self.config,
            on_error=lambda message: self.log(message, "task"),
        )
        # uid -> (过期时间, 头像地址)，空地址表示这次没取到
        self._avatar_cache: dict[str, tuple[float, str]] = {}
        self._update_stop = threading.Event()
        self._update_wake = threading.Event()
        self._update_thread: threading.Thread | None = None
        self._update_check_lock = threading.Lock()
        self._last_update_check_monotonic = 0.0
        self._next_update_check_monotonic = 0.0
        self._update_last_logged_latest = ""
        self.update_state: dict[str, Any] = {
            "checking": False,
            "status": "idle",
            "message": "",
            "check": None,
            "last_error": "",
            "next_check_at": "",
        }
        # 安装版一键更新：下载→SHA-256 校验→静默安装→退出并重启；源码模式 supported=False
        self.quit_callback: Callable[[], None] | None = None
        self.update_installer = UpdateInstaller(
            log=lambda message: self.log(message, "update"),
            quit_callback=self._quit_for_update,
        )
        self._launch_capture: LaunchCapture | None = None
        self._server: ThreadingHTTPServer | None = None
        # Upgrade compatibility: the Inno installer keeps an existing
        # ex_m/Release/config, but older 12260 installers could replace it with
        # a blank gamepath. Restore the path already saved in config.yaml at
        # startup without touching the other Ex_M options.
        try:
            if desktoplib.reconcile_exm_gamepath(self.config):
                self.log("升级兼容：已按 config.yaml 恢复 Ex_M 游戏路径", "desktop")
        except OSError as exc:
            self.log(f"升级兼容：恢复 Ex_M 游戏路径失败：{exc}", "desktop")

    def start(self) -> None:
        self.scheduler.start()
        self.exchange_scheduler.start()
        self.launch_policy.start()
        self._update_stop.clear()
        self._update_wake.clear()
        if not (self._update_thread and self._update_thread.is_alive()):
            self._update_thread = threading.Thread(
                target=self._update_check_loop,
                name="momolauncher-update-watcher",
                daemon=True,
            )
            self._update_thread.start()

    def _update_interval_seconds(self) -> int:
        with self.lock:
            cfg = self.config.get("update") or {}
            hours = int(cfg.get("check_interval_hours", 6) or 6)
        return max(1, min(168, hours)) * 3600

    def _set_next_update_check(self, delay_seconds: float | None) -> None:
        if delay_seconds is None:
            with self.lock:
                self._next_update_check_monotonic = 0.0
                self.update_state["next_check_at"] = ""
            return
        delay = max(0.0, float(delay_seconds))
        next_wall = datetime.fromtimestamp(time.time() + delay).strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            self._next_update_check_monotonic = time.monotonic() + delay
            self.update_state["next_check_at"] = next_wall

    def _update_check_loop(self) -> None:
        if self._update_stop.wait(timeout=UPDATE_STARTUP_DELAY_SECONDS):
            return
        while not self._update_stop.is_set():
            with self.lock:
                cfg = copy.deepcopy(self.config.get("update") or {})
                next_due = self._next_update_check_monotonic
                last_checked = self._last_update_check_monotonic
            enabled = bool(cfg.get("check_on_start", True))
            if not enabled:
                self._set_next_update_check(None)
                self._update_wake.wait(timeout=60.0)
                self._update_wake.clear()
                continue

            now_mono = time.monotonic()
            interval_sec = self._update_interval_seconds()
            if next_due <= 0.0:
                if last_checked <= 0.0:
                    due = now_mono
                else:
                    remaining = max(0.0, (last_checked + interval_sec) - now_mono)
                    self._set_next_update_check(remaining)
                    due = now_mono + remaining
            else:
                due = next_due

            wait_sec = due - now_mono
            if wait_sec > 0:
                if self._update_wake.wait(timeout=min(wait_sec, 60.0)):
                    self._update_wake.clear()
                continue

            try:
                self.check_update(silent=True, auto=True, allow_cached=False)
                self._set_next_update_check(self._update_interval_seconds())
            except Exception as exc:
                self.log(f"后台自动检查更新失败: {exc}", "update")
                retry_sec = min(self._update_interval_seconds(), UPDATE_RETRY_ON_ERROR_SECONDS)
                self._set_next_update_check(retry_sec)

    def stop(self) -> None:
        # 先唤醒正在等待人工 Geetest 的任务线程，避免退出时白等 180 秒
        self.task_verification.cancel_all("桌面版正在停止")
        self._update_stop.set()
        self._update_wake.set()
        if self._update_thread and self._update_thread.is_alive():
            self._update_thread.join(timeout=2)
        try:
            self.launch_policy.close()
        except Exception:  # noqa: BLE001 - 退出清理失败不影响停止流程
            pass
        self.scheduler.stop()
        self.exchange_scheduler.stop()
        try:
            self.official.close()
        except Exception:  # noqa: BLE001 - 退出清理失败不影响停止流程
            pass
        self._clear_launch_capture()

    def log(self, message: str, component: str = "web") -> None:
        line = format_line(message, component)
        with self.lock:
            self.logs.append(line)
            self.logs = self.logs[-500:]
            log_file = self.log_file
        append_log(log_file, line, component=component)

    def run_all(self) -> list[str]:
        with self.lock:
            config = self.config
        self.log("任务编排开始", "task")
        self.daily_status.begin_run(config)
        try:
            self._run_tasks_with_manual_challenge(config)
        finally:
            # 任务结束/异常中断时若还有 pending，立刻唤醒任务线程；今日任务标记 running=False 并落盘
            self.task_verification.cancel_all("任务已结束")
            self.daily_status.finish_run()
            self.log("任务编排完成", "task")
        return []

    def _run_tasks_with_manual_challenge(self, config: dict[str, Any]) -> None:
        """执行 run_tasks 并接入人工验证 broker。

        兼容旧签名的测试替身 / 外部 monkeypatch：若 ``run_tasks`` 不认识新增的
        ``manual_challenge`` 关键字（且尚未产生任何消息），退回旧调用方式；
        真实 ``run_tasks`` 始终带该关键字，人工验证链正常工作。
        """

        emitted = False

        def emit(message: str, component: str = "task") -> None:
            nonlocal emitted
            emitted = True
            self._emit_task_message(message, component)

        try:
            run_tasks(
                config,
                str(self.config_path),
                emit_component=emit,
                manual_challenge=self.task_verification.request_challenge,
            )
        except TypeError as exc:
            if emitted or "manual_challenge" not in str(exc):
                raise
            run_tasks(config, str(self.config_path), emit_component=emit)

    def _emit_task_message(self, message: str, component: str = "task") -> None:
        """任务消息出口：先喂给「今日任务」解析器（失败只忽略该条、不影响任务），再写日志。"""

        try:
            self.daily_status.on_message(message, component)
        except Exception:  # noqa: BLE001 - 解析失败不能影响任务执行
            pass
        self.log(message, component)

    def status(self) -> dict[str, Any]:
        with self.lock:
            logs = list(self.logs[-300:])
            login_state = dict(self.login_state)
            shop_exchange = copy.deepcopy(self.config.get("shop_exchange", {}))
            update_snapshot = copy.deepcopy(self.update_state)
        daily_tasks = self.daily_status.snapshot()
        task_verification = self.task_verification.pending_snapshot()
        return {
            "scheduler": self.scheduler.status(),
            "exchange_scheduler": self.exchange_scheduler.status(),
            "shop_exchange": shop_exchange,
            "login": login_state,
            "logs": logs,
            "update": update_snapshot,
            "daily_tasks": daily_tasks,
            "task_verification": task_verification,
        }

    def get_config(self) -> dict[str, Any]:
        with self.lock:
            payload = json.loads(json.dumps(self.config, ensure_ascii=False))
        for account in payload.get("accounts", []):
            cloud = account.get("cloud_games")
            if isinstance(cloud, dict):
                cloud.pop("tokens", None)
        return payload

    def _config_snapshot(self) -> dict[str, Any]:
        """当前配置的深拷贝（在 self.lock 下），供官方内容服务读取实时配置。"""
        with self.lock:
            return copy.deepcopy(self.config)

    def set_config(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise ValueError("配置必须是 JSON 对象")
        normalize_config(payload)
        validate_unique_account_uids(payload)
        with self.lock:
            old_config = copy.deepcopy(self.config)
            preserve_account_cloud_tokens(old_config, payload)
            preserve_shop_plan_runtime(old_config, payload)
            # 设备档案只通过「设备信息」的专用接口改；页面里那份可能是旧的，
            # 照单全收会把刚申请到的 device_fp 覆盖掉
            payload["device"] = copy.deepcopy(old_config["device"])
            # 桌面设置只通过 /api/desktop/settings 修改：普通配置保存一律沿用服务端当前值，
            # 避免页面拿着旧快照把刚保存的关闭行为 / 游戏路径覆盖回去
            payload["desktop"] = copy.deepcopy(old_config.get("desktop") or {})
            # 官方内容设置只通过 /api/official/settings 修改：普通配置保存同样沿用服务端当前值
            preserve_official_settings(old_config, payload)
            normalize_config(payload)
            bind_shop_plan_accounts(payload)
            self._guard_running_plans(old_config, payload)
            changes = diff_config(old_config, payload)
            self.config = payload
            save_config(self.config_path, self.config)
            self.log_file = log_path(self.config_path, self.config)
            configure_logger(self.log_file)
            self.scheduler.reload(self.config)
            self.exchange_scheduler.reload(self.config)
            old_update = old_config.get("update") or {}
            new_update = self.config.get("update") or {}
            if (
                old_update.get("check_on_start") != new_update.get("check_on_start")
                or old_update.get("check_interval_hours") != new_update.get("check_interval_hours")
            ):
                self._next_update_check_monotonic = 0.0
                if not new_update.get("check_on_start", True):
                    self.update_state["next_check_at"] = ""
                self._update_wake.set()
        visible_changes = [change for change in changes if should_log_config_change(*change)]
        if visible_changes:
            self.log(f"配置已保存，共 {len(visible_changes)} 项变更", "config")
            for path, old_value, new_value in visible_changes[:50]:
                self.log(
                    f"配置项变更 {path}: {format_config_value(path, old_value)} -> {format_config_value(path, new_value)}",
                    "config",
                )
            if len(visible_changes) > 50:
                self.log(f"配置项变更过多，已省略 {len(visible_changes) - 50} 项", "config")
        else:
            self.log("配置已保存，未检测到配置项变化", "config")

    def _guard_running_plans(self, old_config: dict[str, Any], payload: dict[str, Any]) -> None:
        """正在兑换的计划不能删，也不能改会影响这次请求的字段（页面也会拦，这里兜底旧页面）。"""
        guarded = ("goods_id", "exchange_at", "account_stuid", "address_id", "uid", "region", "game_biz")
        new_plans = {plan.get("id"): plan for plan in (payload.get("shop_exchange") or {}).get("plans") or []}
        for plan_id in self.exchange_scheduler.status().get("running_plans", []):
            old = find_shop_plan(old_config, plan_id)
            if old is None:
                continue
            new = new_plans.get(plan_id)
            if new is None:
                raise ValueError("该兑换计划正在执行，暂不能删除")
            if any(old.get(key) != new.get(key) for key in guarded):
                raise ValueError("该兑换计划正在执行，暂不能修改")

    def account_avatars(self, keys: list[str]) -> dict[str, Any]:
        """账号头像地址（按 UID）。纯展示用，取不到的账号不出现在结果里，页面继续用默认头像。"""
        keys = list(dict.fromkeys(key for key in map(parse_avatar_key, keys) if key))
        keys = keys[:AVATAR_MAX_UIDS]
        now = time.monotonic()
        with self.lock:
            cached = {key: self._avatar_cache[key] for key in keys if key in self._avatar_cache}
        pending = [key for key in keys if key not in cached or cached[key][0] <= now]
        fresh: dict[str, tuple[float, str]] = {}
        if pending:
            def lookup(uid: str) -> tuple[str, tuple[float, str]]:
                try:
                    return uid, (now + AVATAR_CACHE_SECONDS, fetch_avatar_url(client, uid))
                except Exception as exc:
                    self.log(f"账号头像获取失败: {uid}，{exc}", "web")
                    return uid, (now + AVATAR_RETRY_SECONDS, "")

            # 网络差时单个请求可能要等很久（比如 IPv6 不通要先等超时），并发取免得账号越多越慢
            with ApiClient(timeout=8.0) as client, ThreadPoolExecutor(max_workers=min(len(pending), 5)) as pool:
                fresh = dict(pool.map(lookup, pending))
            with self.lock:
                self._avatar_cache.update(fresh)
        known = {**cached, **fresh}
        return {"avatars": {key: known[key][1] for key in keys if known[key][1]}}

    def shop_goods(self, game: str = "") -> dict[str, Any]:
        game_label = game or "全部分区"
        self.log(f"开始获取商品列表: {game_label}", "exchange")
        with self.lock:
            config = copy.deepcopy(self.config)
        try:
            with ApiClient(timeout=20.0) as client:
                result = ShopExchange(client, config, emit=lambda message: self.log(message, "exchange")).goods(game=game)
        except Exception as exc:
            self.log(f"商品列表获取失败: {game_label}，{exc}", "exchange")
            raise
        goods_count = len(result.get("goods") or [])
        self.log(f"商品列表获取完成: {game_label}，共 {goods_count} 个商品", "exchange")
        return result

    def shop_good_detail(self, goods_id: str) -> dict[str, Any]:
        self.log(f"开始获取商品详情: {goods_id}", "exchange")
        with self.lock:
            config = copy.deepcopy(self.config)
        try:
            with ApiClient(timeout=20.0) as client:
                result = ShopExchange(client, config).good_detail(goods_id)
        except Exception as exc:
            self.log(f"商品详情获取失败: {goods_id}，{exc}", "exchange")
            raise
        self.log(f"商品详情获取完成: {result.get('goods_name') or goods_id}", "exchange")
        return result

    def ensure_device_fp(
        self, client: ApiClient, force: bool = False, component: str = "device"
    ) -> tuple[bool, str]:
        """保证设备档案里有可信的 device_fp，新申请到的立刻落盘。返回 (是否可信, 失败原因)。"""
        with self.lock:
            device = self.config["device"]
        before = (devicelib.effective_fp(device), device.get("fp_source"))
        ok, reason = devicelib.ensure_device_fp(
            client, device, force=force, emit=lambda message: self.log(message, component)
        )
        if (devicelib.effective_fp(device), device.get("fp_source")) != before:
            with self.lock:
                live = self.config["device"]
                # 申请期间页面刚好保存过配置时 self.config 已经换了一份，把结果同步过去
                if live is not device and live.get("id") == device.get("id"):
                    live.update({key: device[key] for key in ("fp", "fp_source", "fp_time")})
                save_config(self.config_path, self.config)
        return ok, reason

    def ensure_shop_device_fp(self) -> dict[str, Any]:
        """兑换计划用的 device_fp：和其它请求共用设备档案里那一枚，不再单独申请、覆盖。"""
        self.log("开始预获取商品兑换 device_fp", "exchange")
        with ApiClient(timeout=20.0) as client:
            ok, reason = self.ensure_device_fp(client, component="exchange")
        with self.lock:
            device_fp = devicelib.effective_fp(self.config["device"])
        if not device_fp:
            self.log(f"商品兑换 device_fp 获取失败: {reason}", "exchange")
            raise RuntimeError(f"device_fp 获取失败: {reason}。可以在「设备信息」里导入真机的 device_fp")
        if not ok:
            self.log(f"向服务器申请 device_fp 失败（{reason}），先沿用已有的", "exchange")
        self.log("已预获取商品兑换 device_fp", "exchange")
        return {"device_fp": device_fp}

    def device_info(self) -> dict[str, Any]:
        with self.lock:
            return devicelib.device_view(self.config["device"])

    def import_device(self, text: str) -> dict[str, Any]:
        parsed = devicelib.parse_device_import(text)
        with self.lock:
            changed = devicelib.apply_device_import(self.config["device"], parsed)
            if changed:
                save_config(self.config_path, self.config)
            view = devicelib.device_view(self.config["device"])
        if changed:
            self.log(f"已导入设备信息: {'、'.join(changed)}", "device")
        return {"changed": changed, "device": view}

    def issue_device_fp(self) -> dict[str, Any]:
        """手动向服务器重新申请 device_fp。"""
        self.log("开始向服务器申请 device_fp", "device")
        with ApiClient(timeout=20.0) as client:
            ok, reason = self.ensure_device_fp(client, force=True)
        if not ok:
            raise RuntimeError(f"申请失败: {reason}")
        return {"device": self.device_info()}

    def reset_device(self, model: str = "") -> dict[str, Any]:
        """换一台全新的虚拟设备（新 device_id，旧 fp 作废）。"""
        with self.lock:
            devicelib.reset_device(self.config["device"], model)
            save_config(self.config_path, self.config)
            view = devicelib.device_view(self.config["device"])
        self.log(f"已重新生成虚拟设备: {view['name']}", "device")
        return {"device": view}

    # -----------------------------------------------------------------------
    # 官方内容（仅原神）：feed / 媒体 / 设置 / 刷新 / 清缓存
    # -----------------------------------------------------------------------
    def official_feed(self) -> dict[str, Any]:
        """``GET /api/official/feed``：公开 feed（不含原始 CDN 地址）；失败回退 stale/unavailable。"""
        return self.official.feed()

    def refresh_official_feed(self) -> dict[str, Any]:
        """``POST /api/official/refresh``：绕过 TTL 强制刷新；失败保留旧缓存（stale）。"""
        return self.official.refresh()

    def official_media(self, media_id: str) -> tuple[bytes, str] | None:
        """``GET /api/official/media/<media_id>``：按需读取/下载图片；不可用返回 None（404）。"""
        return self.official.get_media(media_id)

    def clear_official_cache(self) -> dict[str, Any]:
        """``POST /api/official/cache/clear``：删除官方内容缓存目录，不修改 official 配置。"""
        self.official.clear_cache()
        self.log("cache cleared: 官方内容缓存已清空", "official")
        return {"ok": True}

    def update_official_settings(self, payload: dict[str, Any], *, local: bool = True) -> dict[str, Any]:
        """``POST /api/official/settings``：仅回环可调用；只接受 enabled / background。

        enabled 用 parse_bool 解析（true/false、\"0\"/\"off\" 等）；background 严格校验为
        ``auto`` 或 ``[A-Za-z0-9_-]{1,64}``，非法值抛 ValueError（路由转 400，不静默回退）。
        普通 ``/api/config`` 保存不会修改 official，只有这里能改。保存后返回 feed 并附带
        ``official`` 当前值；禁用时 feed 不读缓存也不联网。
        """

        if not local:
            raise PermissionError("仅允许本机操作")
        if not isinstance(payload, dict):
            raise ValueError("设置数据必须是 JSON 对象")
        with self.lock:
            current = self.config.get("official")
            if not isinstance(current, dict):
                current = {}
            enabled = parse_bool(current.get("enabled", True))
            background = str(current.get("background") or "auto")
            if "enabled" in payload:
                raw_enabled = payload.get("enabled")
                if isinstance(raw_enabled, (dict, list, tuple, set)):
                    raise ValueError("enabled 必须是布尔值")
                enabled = parse_bool(raw_enabled)
            if "background" in payload:
                background = validate_official_background(payload.get("background"))
            self.config["official"] = {"enabled": bool(enabled), "background": background}
            normalize_config(self.config)
            save_config(self.config_path, self.config)
            saved_official = copy.deepcopy(self.config["official"])
        self.log(
            "settings changed: 官方内容设置已更新"
            f"（enabled={'true' if saved_official['enabled'] else 'false'}，"
            f"background={saved_official['background']}）",
            "official",
        )
        # 启用时顺带取一次 feed（可能走网络）；禁用时 feed 直接返回不可用，不读缓存也不联网
        feed = self.official.feed()
        return {**feed, "official": saved_official}

    # -----------------------------------------------------------------------
    # 桌面版：桌面设置 / Ex_M / 启动原神
    # -----------------------------------------------------------------------
    def desktop_info(self, *, local: bool = True) -> dict[str, Any]:
        """``GET /api/desktop/info``：本机可读写，非回环只返回 local=false 的只读信息。"""
        with self.lock:
            config = copy.deepcopy(self.config)
        info = desktoplib.build_desktop_info(config, local=local)
        info.update(gfulib.gfu_launch_info(config, local=local))
        preference = str((config.get("desktop") or {}).get("launch_backend") or "exh").strip().lower()
        if preference not in ("exh", "gfu"):
            preference = "exh"
        policy = self.launch_policy.status()
        info.update(
            {
                "launch_backend_preference": preference,
                "launch_backend_effective": policy.get("effective_backend") or preference,
                "launch_policy": policy,
            }
        )
        return info

    def update_desktop_settings(self, payload: dict[str, Any], *, local: bool = True) -> dict[str, Any]:
        """``POST /api/desktop/settings``：仅回环客户端可调用。

        支持任意子集的 ``close_behavior`` / ``post_launch_behavior`` / ``autostart`` / ``game_path`` / ``exm_options``：
        * close_behavior 必须是三个允许值之一；
        * post_launch_behavior 必须是 minimize_to_taskbar / minimize_to_tray / stay_open 之一；
        * autostart：仅安装版（Windows 且 frozen）可用，开启时写入 HKCU Run，关闭时删除；
        * game_path：必须是存在的 .exe，校验通过后写入 Ex_M config 的 gamepath 行（保留其它行）。
        * exm_options：``fpsvalue`` / ``ndither`` / ``hideuid`` 的任意子集，写入 Ex_M config
          对应行；fpsvalue 为 1–1000 的整数，ndither/hideuid 只能是 0 或 1。
        成功返回 ``{"ok": True, ...与 GET /api/desktop/info 相同字段}``。
        """

        if not local:
            raise PermissionError("仅允许本机操作")
        if not isinstance(payload, dict):
            raise ValueError("设置数据必须是 JSON 对象")
        with self.lock:
            current = copy.deepcopy(self.config.get("desktop") or {})
        close_applied = False
        post_launch_applied = False
        autostart_applied = False
        game_path_applied = False
        exm_options_applied = False
        launch_backend_applied = False
        gfu_fps_applied = False
        new_close = str(current.get("close_behavior") or desktoplib.CLOSE_BEHAVIOR_DEFAULT)
        if "close_behavior" in payload:
            value = str(payload.get("close_behavior") or "").strip()
            if value not in desktoplib.CLOSE_BEHAVIOR_VALUES:
                raise ValueError("关闭行为取值无效")
            new_close = value
            close_applied = True
        new_post_launch = str(current.get("post_launch_behavior") or desktoplib.POST_LAUNCH_BEHAVIOR_DEFAULT)
        if new_post_launch not in desktoplib.POST_LAUNCH_BEHAVIOR_VALUES:
            new_post_launch = desktoplib.POST_LAUNCH_BEHAVIOR_DEFAULT
        if "post_launch_behavior" in payload:
            value = str(payload.get("post_launch_behavior") or "").strip()
            if value not in desktoplib.POST_LAUNCH_BEHAVIOR_VALUES:
                raise ValueError("游戏启动后行为取值无效")
            new_post_launch = value
            post_launch_applied = True
        new_autostart = bool(current.get("autostart", False))
        if "autostart" in payload:
            new_autostart = parse_bool(payload.get("autostart"))
            if new_autostart and not desktoplib.autostart_supported():
                raise ValueError("开机自启仅在安装版中可用")
            autostart_applied = True
        new_game_path = str(current.get("game_path") or "")
        release_dir: pathlib.Path | None = None
        exm_updates: dict[str, int] = {}
        if "game_path" in payload:
            validated = desktoplib.validate_game_exe(payload.get("game_path"))
            release_dir = desktoplib.find_exm_release_dir()
            if release_dir is None or not (release_dir / desktoplib.EXM_CONFIG_NAME).is_file():
                raise ValueError("未找到 Ex_M 配置文件（Release/config），无法写入原神游戏路径")
            new_game_path = validated
            game_path_applied = True
        if "exm_options" in payload:
            exm_updates = desktoplib.validate_exm_options(payload.get("exm_options"))
            if exm_updates:
                release_dir = release_dir or desktoplib.find_exm_release_dir()
                if release_dir is None or not (release_dir / desktoplib.EXM_CONFIG_NAME).is_file():
                    raise ValueError("未找到 Ex_M 配置文件（Release/config），无法修改 Ex_M 选项")
                exm_options_applied = True
        # 先把有外部副作用的操作做完（注册表 / Ex_M config），全部成功后才保存配置
        if autostart_applied and desktoplib.autostart_supported():
            try:
                desktoplib.set_autostart_registry(new_autostart)
            except OSError as exc:
                raise ValueError(f"设置开机自启失败: {exc}") from exc
        exm_config_updates: dict[str, Any] = {}
        new_launch_backend = str(current.get("launch_backend") or "exh").strip().lower()
        if "launch_backend" in payload:
            candidate = str(payload.get("launch_backend") or "").strip().lower()
            if candidate not in ("exh", "gfu"):
                raise ValueError("启动后端只能是 Ex_M 或 GFU")
            new_launch_backend = candidate
            launch_backend_applied = True
        new_gfu_fps = int(current.get("gfu_fps", gfulib.GFU_FPS_DEFAULT) or gfulib.GFU_FPS_DEFAULT)
        if "gfu_fps" in payload:
            new_gfu_fps = gfulib.validate_gfu_fps(payload.get("gfu_fps"))
            gfu_fps_applied = True
        if game_path_applied:
            exm_config_updates["gamepath"] = new_game_path
        exm_config_updates.update(exm_updates)
        if exm_config_updates and release_dir is not None:
            try:
                desktoplib.write_exm_config(release_dir, exm_config_updates)
            except FileNotFoundError as exc:
                raise ValueError("未找到 Ex_M 配置文件（Release/config），无法写入 Ex_M 配置") from exc
            except OSError as exc:
                raise ValueError(f"写入 Ex_M 配置失败: {exc}") from exc
        with self.lock:
            desktop = self.config.setdefault("desktop", {})
            if close_applied:
                desktop["close_behavior"] = new_close
            if post_launch_applied:
                desktop["post_launch_behavior"] = new_post_launch
            if autostart_applied:
                desktop["autostart"] = new_autostart
            if game_path_applied:
                desktop["game_path"] = new_game_path
            if launch_backend_applied:
                desktop["launch_backend"] = new_launch_backend
            if gfu_fps_applied:
                desktop["gfu_fps"] = new_gfu_fps
            normalize_config(self.config)
            save_config(self.config_path, self.config)
        info = self.desktop_info(local=local)
        changed = [
            label
            for label, applied in (
                ("关闭行为", close_applied),
                ("游戏启动后行为", post_launch_applied),
                ("开机自启", autostart_applied),
                ("原神游戏路径", game_path_applied),
                ("Ex_M 启动选项", exm_options_applied),
                ("启动后端", launch_backend_applied),
                ("GFU 帧率设置", gfu_fps_applied),
            )
            if applied
        ]
        self.log("桌面设置已保存" + (f"：{'、'.join(changed)}" if changed else "（无改动）"), "desktop")
        return {"ok": True, **info}

    def launch_policy_status(self) -> dict[str, Any]:
        return {**self.launch_policy.status()}

    def check_launch_policy(self) -> dict[str, Any]:
        return self.launch_policy.check_now()

    def update_launch_policy_override(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise LaunchPolicyError("策略操作数据必须是 JSON 对象")
        action = str(payload.get("action") or "").strip()
        if action == "use_exh":
            return self.launch_policy.set_override_exh()
        if action == "clear":
            return self.launch_policy.clear_override()
        raise LaunchPolicyError("策略操作只能是 use_exh 或 clear")

    def ack_launch_policy_notice(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise LaunchPolicyError("通知数据必须是 JSON 对象")
        return self.launch_policy.ack_notice(str(payload.get("key") or ""))

    def _clear_launch_capture(self) -> None:
        with self.lock:
            capture = self._launch_capture
            self._launch_capture = None
        if capture is not None:
            capture.cleanup()

    def _new_launch_capture(self, fallback_lines: list[str] | None = None) -> LaunchCapture:
        capture = LaunchCapture(backend="exh", fallback_lines=fallback_lines)
        with self.lock:
            previous = self._launch_capture
            self._launch_capture = capture
        if previous is not None:
            previous.cleanup()
        return capture

    def launch_info_status(self) -> dict[str, Any]:
        """``GET /api/desktop/launch-info``：最近一次 Ex_M 启动输出的应用内快照。"""
        with self.lock:
            capture = self._launch_capture
        if capture is None:
            return {"launch": {"backend": "", "state": "idle", "lines": []}}
        return {"launch": capture.snapshot()}

    def _start_detached(
        self,
        exe: pathlib.Path,
        cwd: pathlib.Path,
        backend: str,
        *,
        output_path: pathlib.Path | None = None,
    ) -> dict[str, Any]:
        creationflags = 0
        if os.name == "nt":
            if output_path is not None:
                # 让 Ex_M 仍可调用控制台 API，但控制台没有可见窗口；stdout/stderr 重定向到日志。
                creationflags = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            if output_path is not None:
                with output_path.open("wb") as captured_output:
                    process = subprocess.Popen(
                        [str(exe)],
                        cwd=str(cwd),
                        close_fds=True,
                        stdout=captured_output,
                        stderr=subprocess.STDOUT,
                        creationflags=creationflags,
                    )
            else:
                process = subprocess.Popen(
                    [str(exe)],
                    cwd=str(cwd),
                    close_fds=True,
                    creationflags=creationflags,
                )
        except OSError as exc:
            # Ex_M loader 清单要求管理员权限。直接 CreateProcess 得到 WinError 740 时回退到
            # ShellExecuteW("runas")；由 Windows 弹 UAC，用户取消则明确报错，不静默换后端。
            if os.name == "nt" and getattr(exc, "winerror", None) == 740:
                try:
                    shell_execute = ctypes.windll.shell32.ShellExecuteW
                    shell_execute.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_wchar_p,
                        ctypes.c_wchar_p,
                        ctypes.c_wchar_p,
                        ctypes.c_wchar_p,
                        ctypes.c_int,
                    ]
                    shell_execute.restype = ctypes.c_void_p
                    if output_path is not None:
                        # 用已提升权限的隐藏 cmd 做输出重定向：ShellExecuteW 本身不能重定向标准流，
                        # nShow=SW_HIDE 只隐藏窗口；Ex_M 在隐藏控制台里运行并写出实际输出。
                        shell_file = os.environ.get("ComSpec") or str(
                            pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows"))
                            / "System32"
                            / "cmd.exe"
                        )
                        shell_parameters = build_exm_redirect_parameters(exe, output_path)
                        shell_show = 0
                    else:
                        shell_file = str(exe)
                        shell_parameters = None
                        shell_show = 1
                    result = int(
                        shell_execute(
                            None,
                            "runas",
                            shell_file,
                            shell_parameters,
                            str(cwd),
                            shell_show,
                        )
                        or 0
                    )
                except Exception as uac_exc:  # noqa: BLE001
                    self.log(f"启动原神失败（申请管理员权限出错）: {uac_exc}", "desktop")
                    raise ValueError(f"启动原神失败: {uac_exc}") from exc
                if result <= 32:
                    self.log(f"启动原神失败：需要管理员授权，ShellExecuteW 返回 {result}", "desktop")
                    raise ValueError(
                        "启动原神需要管理员授权，已取消或未获授权；请重试并在 Windows 的 UAC 提示中选择“是”"
                    ) from exc
                capture_note = "隐藏控制台并捕获输出" if output_path is not None else "不等待进程退出"
                self.log(
                    f"已请求以管理员权限启动原神：运行 {exe.name}（backend={backend}，"
                    f"ShellExecuteW runas，{capture_note}，工作目录 {cwd}）",
                    "desktop",
                )
                return {
                    "ok": True,
                    "started": True,
                    "backend": backend,
                    "message": "正在启动原神（请在 Windows 管理员授权提示中允许）…",
                }
            self.log(f"启动原神失败: {exc}", "desktop")
            raise ValueError(f"启动原神失败: {exc}") from exc
        pid = getattr(process, "pid", "未知")
        self.log(f"已启动原神：运行 {exe.name}（backend={backend}，pid={pid}，工作目录 {cwd}）", "desktop")
        return {"ok": True, "started": True, "backend": backend, "message": "正在启动原神…"}

    def launch_game(self, *, local: bool = True) -> dict[str, Any]:
        """``POST /api/desktop/launch-game``：按当前有效后端启动 Ex_M 或 GFU。

        无参数、不等待；GFU 走 DETACHED_PROCESS，Ex_M 走隐藏控制台并捕获 stdout/stderr。
        只校验路径、后端 loader 与配置；测试里 mock ``subprocess.Popen``，不会真的启动游戏。
        """

        if not local:
            raise PermissionError("仅允许本机操作")
        self.launch_policy.wait_initial_check(3.0)
        policy = self.launch_policy.status()
        backend = str(policy.get("effective_backend") or "exh")
        self._clear_launch_capture()
        if backend == "gfu":
            gfu_dir = gfulib.find_gfu_dir()
            if gfu_dir is None:
                raise ValueError("未找到 GFU（unlockfps_nc.exe），请确认程序文件完整或使用安装版")
            with self.lock:
                config = copy.deepcopy(self.config)
            game_path = desktoplib.effective_game_path(config)
            if not game_path or not desktoplib.is_valid_game_exe(game_path):
                raise ValueError(desktoplib.GAME_PATH_UNSET_ERROR)
            desktop = config.get("desktop") or {}
            try:
                fps = gfulib.validate_gfu_fps(desktop.get("gfu_fps", gfulib.GFU_FPS_DEFAULT))
            except ValueError:
                fps = gfulib.GFU_FPS_DEFAULT
            try:
                gfulib.prepare_gfu_config(gfu_dir, game_path=game_path, fps=fps)
            except OSError as exc:
                self.log(f"写入 GFU 配置失败: {exc}", "desktop")
                raise ValueError(f"写入 GFU 配置失败: {exc}") from exc
            loader = gfu_dir / gfulib.GFU_LOADER_NAME
            self.log(f"启动后端解析：policy revision={policy.get('revision')} action={policy.get('action')} → GFU", "desktop")
            return self._start_detached(loader, gfu_dir, "gfu")

        release_dir = desktoplib.find_exm_release_dir()
        if release_dir is None:
            raise ValueError("未找到 Ex_M（loader.release.exe），请确认程序文件完整或使用安装版")
        loader = release_dir / desktoplib.EXM_LOADER_NAME
        with self.lock:
            config = copy.deepcopy(self.config)
        game_path = desktoplib.effective_game_path(config)
        if not game_path or not desktoplib.is_valid_game_exe(game_path):
            raise ValueError(desktoplib.GAME_PATH_UNSET_ERROR)
        self.log(f"启动后端解析：policy revision={policy.get('revision')} action={policy.get('action')} → Ex_M", "desktop")
        try:
            capture = self._new_launch_capture(build_exm_launch_lines(game_path, release_dir))
        except OSError as exc:
            self.log(f"创建 Ex_M 启动信息临时目录失败: {exc}", "desktop")
            raise ValueError(f"启动原神失败: {exc}") from exc
        try:
            return self._start_detached(
                loader,
                release_dir,
                "exh",
                output_path=capture.log_path,
            )
        except Exception:
            with self.lock:
                if self._launch_capture is capture:
                    self._launch_capture = None
            capture.cleanup()
            raise

    def game_status(self) -> dict[str, Any]:
        """``GET /api/desktop/game-status``：供前端轮询原神是否已启动，用于自动最小化窗口。"""

        processes = desktoplib.detect_game_processes()
        return {"running": bool(processes), "processes": processes}

    def account_points(self, uid: str) -> dict[str, Any]:
        with self.lock:
            index = find_account_index_by_stuid(self.config.get("accounts") or [], uid)
            if index is None:
                raise ValueError("未找到账号")
            config = copy.deepcopy(self.config)
        account = config["accounts"][index]
        cookie_before = str(account.get("cookie") or "")
        if not cookie_before.strip():
            raise ValueError("账号未登录")
        with ApiClient(timeout=8.0) as client:
            points = ShopExchange(client, config, account).points()
        self._keep_refreshed_cookie(account, cookie_before)
        return {"points": points}

    def daily_notes(self, account_name: str = "") -> dict[str, Any]:
        """查询原神实时便笺；只读请求，不执行签到或兑换。"""

        account_name = str(account_name or "").strip()
        with self.lock:
            config = copy.deepcopy(self.config)
            now_monotonic = time.monotonic()
            challenges = {
                name: challenge
                for name, (challenge, expires_at) in self._note_challenges.items()
                if expires_at > now_monotonic
            }
            before_cookies = {
                str(account.get("name") or ""): str(account.get("cookie") or "")
                for account in config.get("accounts") or []
            }
            before_device = copy.deepcopy(config.get("device") or {})
        self.log("开始查询原神实时便笺", "note")
        result = query_daily_notes(
            config,
            account_name or None,
            emit=lambda message: self.log(message, "note"),
            challenges=challenges,
        )
        # 如果带上了 challenge 仍被 1034 拦截，说明它已失效，清掉让用户重新验证。
        with self.lock:
            for item in result.get("accounts") or []:
                name = str(item.get("name") or "")
                if name not in self._note_challenges:
                    continue
                if any(
                    str(error.get("stage") or "") == "daily_note"
                    and error.get("retcode") in RISK_RETCODES
                    for error in item.get("errors") or []
                ):
                    self._note_challenges.pop(name, None)
        # 查询期间可能用 stoken 刷新了 cookie 或申请了 device_fp。只合并本次发生的字段，
        # 不整份覆盖 self.config，避免覆盖用户同时保存的其它配置。
        for account in config.get("accounts") or []:
            name = str(account.get("name") or "")
            self._keep_refreshed_cookie(account, before_cookies.get(name, ""))
        device = config.get("device") or {}
        if device.get("id") and device.get("id") == before_device.get("id"):
            fields = ("fp", "fp_source", "fp_time")
            if any(device.get(key) != before_device.get(key) for key in fields):
                with self.lock:
                    live = self.config.get("device") or {}
                    if live.get("id") == device.get("id"):
                        live.update({key: device.get(key) for key in fields})
                        save_config(self.config_path, self.config)
        return result

    def _prune_note_verifications_locked(self, now_monotonic: float) -> None:
        expired = [
            verify_id
            for verify_id, record in self._note_verifications.items()
            if float(record.get("expires_monotonic") or 0) <= now_monotonic
        ]
        for verify_id in expired:
            self._note_verifications.pop(verify_id, None)

    def _note_verification_account(self, account_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.lock:
            accounts = self.config.get("accounts") or []
            account = next(
                (
                    item
                    for item in accounts
                    if str(item.get("name") or "") == str(account_name or "")
                ),
                None,
            )
            if account is None:
                raise ValueError("未找到账号，请刷新便笺后重试")
            return copy.deepcopy(account), copy.deepcopy(self.config.get("device") or {})

    def start_note_verification(
        self,
        account_name: str,
        uid: str = "",
        server: str = "",
        trace_id: str = "",
    ) -> dict[str, Any]:
        """为返回 1034 的 dailyNote 请求申请一次人工 Geetest 验证。"""

        account_name = str(account_name or "").strip()
        uid = str(uid or "").strip()
        server = str(server or "").strip()
        trace_id = str(trace_id or "").strip()[:256]
        if not account_name:
            raise ValueError("缺少账号信息，请刷新便笺后重试")
        account, device = self._note_verification_account(account_name)
        if not str(account.get("cookie") or "").strip():
            raise ValueError("账号未登录，请先完成登录后再试")
        if not devicelib.effective_fp(device):
            raise ValueError("缺少 device_fp，请先在「设备信息」中重新申请后再试")
        self.log(f"账号 {account_name} 触发实时便笺人机验证，等待人工完成", "note")
        with ApiClient(timeout=20.0) as client:
            try:
                captcha = create_note_verification(client, account, device, trace_id=trace_id)
            except DailyNoteError as exc:
                self.log(f"账号 {account_name} 发起人机验证失败：{exc.message}", "note")
                message = exc.message + (f"。{exc.hint}" if exc.hint else "")
                raise ValueError(message) from exc
            except Exception as exc:
                self.log(f"账号 {account_name} 发起人机验证异常：{exc}", "note")
                raise ValueError(f"发起人机验证失败：{exc}") from exc
        verify_id = secrets.token_urlsafe(24)
        now_monotonic = time.monotonic()
        now = time.time()
        record = {
            "account": account_name,
            "uid": uid,
            "server": server,
            "trace_id": trace_id,
            "created_at": now,
            "expires_monotonic": now_monotonic + NOTE_VERIFICATION_TTL_SECONDS,
        }
        with self.lock:
            self._prune_note_verifications_locked(now_monotonic)
            self._note_verifications[verify_id] = record
        self.log(f"账号 {account_name} 的人机验证任务已创建，等待用户在页面完成", "note")
        return {
            "ok": True,
            "id": verify_id,
            "expires_at": int(now + NOTE_VERIFICATION_TTL_SECONDS),
            "captcha": captcha,
        }

    def complete_note_verification(self, payload: dict[str, Any]) -> dict[str, Any]:
        """提交人工完成的 Geetest 结果，换取并缓存 challenge，供后续便笺查询使用。"""

        if not isinstance(payload, dict):
            raise ValueError("人机验证结果格式异常")
        verify_id = str(payload.get("id") or "").strip()
        if not verify_id:
            raise ValueError("缺少人机验证任务 ID，请重新发起验证")
        now_monotonic = time.monotonic()
        with self.lock:
            self._prune_note_verifications_locked(now_monotonic)
            record = self._note_verifications.pop(verify_id, None)
        if record is None:
            raise ValueError("人机验证已过期或已使用，请重新点击「去验证」")
        account_name = str(record.get("account") or "")
        account, device = self._note_verification_account(account_name)
        try:
            with ApiClient(timeout=20.0) as client:
                challenge = verify_note_verification(
                    client,
                    account,
                    device,
                    payload,
                    trace_id=str(record.get("trace_id") or ""),
                )
        except DailyNoteError as exc:
            self.log(f"账号 {account_name} 人机验证失败：{exc.message}", "note")
            message = exc.message + (f"。{exc.hint}" if exc.hint else "")
            raise ValueError(message) from exc
        except ValueError:
            raise
        except Exception as exc:
            self.log(f"账号 {account_name} 人机验证异常：{exc}", "note")
            raise ValueError(f"人机验证失败：{exc}") from exc
        with self.lock:
            self._note_challenges[account_name] = (
                challenge,
                time.monotonic() + NOTE_CHALLENGE_TTL_SECONDS,
            )
        self.log(f"账号 {account_name} 已完成人机验证，后续便笺请求将携带验证凭证", "note")
        return {
            "ok": True,
            "verified": True,
            "account": account_name,
            "expires_at": int(time.time() + NOTE_CHALLENGE_TTL_SECONDS),
        }

    # -----------------------------------------------------------------------
    # 米游币 BBS 1034 人工 Geetest（HTTP 线程调用；pending 由任务线程的 broker 持有）
    # -----------------------------------------------------------------------
    def complete_task_verification(self, payload: dict[str, Any]) -> dict[str, Any]:
        """``POST /api/task-verification/complete``：提交人工完成的 Geetest 结果。

        broker 会校验 pending → 调 ``verifyVerification`` 换 challenge → 唤醒任务线程自动重试；
        失败/缺字段/过期时抛 ``ValueError``（HTTP 400），同时已唤醒任务线程（不会死等）。
        """

        result = self.task_verification.complete(payload)
        return {"ok": True, "verified": bool(result.get("verified", True))}

    def cancel_task_verification(self, payload: dict[str, Any]) -> dict[str, Any]:
        """``POST /api/task-verification/cancel``：取消 pending 并唤醒任务线程（幂等）。"""

        return self.task_verification.cancel(payload)

    def shop_account_meta(self, account_index: int, game_biz: str = "") -> dict[str, Any]:
        account = self._account_by_index(account_index)
        cookie_before = str(account.get("cookie") or "")
        account_name = display_account_name(account)
        self.log(f"开始获取兑换账号信息: {account_name}，game_biz={game_biz or '无'}", "exchange")
        with self.lock:
            config = copy.deepcopy(self.config)
        with ApiClient(timeout=20.0) as client:
            shop = ShopExchange(client, config, account)
            result: dict[str, Any] = {"points": {}, "addresses": [], "roles": []}
            try:
                result["points"] = shop.points()
            except Exception as exc:
                result["points_error"] = str(exc)
                self.log(f"米游币余额获取失败: {account_name}，{exc}", "exchange")
            try:
                result["addresses"] = shop.addresses()
            except Exception as exc:
                result["addresses_error"] = str(exc)
                self.log(f"收货地址获取失败: {account_name}，{exc}", "exchange")
            self._keep_refreshed_cookie(account, cookie_before)
            if game_biz:
                try:
                    result["roles"] = shop.roles(game_biz)
                except Exception as exc:
                    result["roles_error"] = str(exc)
                    self.log(f"游戏角色获取失败: {account_name}，{game_biz}，{exc}", "exchange")
                    raise
            self.log(
                f"兑换账号信息获取完成: {account_name}，地址 {len(result.get('addresses') or [])} 个，角色 {len(result.get('roles') or [])} 个",
                "exchange",
            )
            return result

    def shop_exchange_once(self, plan: dict[str, Any], on_progress: Callable[[int, str], None] | None = None) -> dict[str, Any]:
        account = self._account_by_index(self._plan_account_index(plan))
        cookie_before = str(account.get("cookie") or "")
        account_name = display_account_name(account)
        goods_name = str(plan.get("goods_name") or plan.get("goods_id") or "未知商品")
        log_prefix = f"【账号 {account_name}｜商品 {goods_name}】"
        self.log(f"{log_prefix}开始商品兑换", "exchange")
        with self.lock:
            config = copy.deepcopy(self.config)
        if not str(plan.get("device_fp") or "").strip() and not devicelib.effective_fp(config["device"]):
            raise ValueError("兑换计划缺少 device_fp，请先在「设备信息」里申请或导入")
        try:
            with ApiClient(timeout=15.0) as client:
                result = ShopExchange(
                    client,
                    config,
                    account,
                    emit=lambda message: self.log(f"{log_prefix}{message}", "exchange"),
                ).exchange_with_retry(plan, on_progress=on_progress)
        except Exception as exc:
            self.log(f"{log_prefix}商品兑换请求异常: {exc}", "exchange")
            raise
        finally:
            self._keep_refreshed_cookie(account, cookie_before)
        summary = f"{result.get('message', '未知结果')}({result.get('retcode')})，请求 {result.get('attempt', 1)} 次"
        self.log(f"{log_prefix}商品兑换结束: {summary}", "exchange")
        return result

    def shop_exchange_plan_once(self, plan_id: str) -> dict[str, Any]:
        """手动执行一个已保存的计划。"""
        return self._execute_plan(plan_id, manual=True)

    def run_shop_exchange_plan(self, plan_id: str) -> None:
        """调度器到点触发的入口。"""
        self._execute_plan(plan_id, manual=False)

    def shop_exchange_adhoc(self, plan: dict[str, Any]) -> dict[str, Any]:
        """不保存计划的一次性兑换（商品列表里的「兑换」）。
        进度挂在临时 key 上，界面同样能看到第几次尝试。"""
        goods_name = str(plan.get("goods_name") or plan.get("goods_id") or "未知商品")
        key = f"adhoc:{plan.get('goods_id', '')}:{plan.get('account_stuid') or plan.get('account_index', 0)}"
        if not self.exchange_scheduler.begin(key, goods_name):
            raise ValueError("该商品正在兑换中，请稍候")
        try:
            result = self.shop_exchange_once(
                plan,
                on_progress=lambda attempt, msg: self.exchange_scheduler.update_progress(
                    key, attempt=attempt, message=msg
                ),
            )
        finally:
            self.exchange_scheduler.end(key)
        return result

    def _scheduled_run_allowed(self, plan: dict[str, Any]) -> bool:
        shop = self.config.get("shop_exchange") or {}
        if not shop.get("enable") or plan.get("enable") is False or plan.get("auto") is False:
            return False
        # 调度器按服务器时间校准后触发，本机时钟可能快慢几秒；差得远说明时间已被改到之后，
        # 这次旧触发不该去消耗新的一轮
        return int(plan.get("exchange_at") or 0) - time.time() <= 300

    def _execute_plan(self, plan_id: str, *, manual: bool) -> dict[str, Any]:
        """定时触发和手动执行共用：登记进度 → 兑换 → 按 id 写回结果。

        结果一律按 id 写回：兑换要等好几秒，期间页面可能删了、排序了别的计划，
        按下标写回会把结果记到别的计划头上。"""
        with self.lock:
            live = find_shop_plan(self.config, plan_id)
            if live is None:
                raise ValueError("兑换计划不存在")
            plan = copy.deepcopy(live)
            goods_name = str(plan.get("goods_name") or plan.get("goods_id") or "未知商品")
            if not manual and not self._scheduled_run_allowed(live):
                self.log(f"计划已暂停或改期，跳过本次定时兑换: {goods_name}", "exchange")
                return {"ok": False, "skipped": True, "message": "计划已暂停或改期"}
            # 定时触发和手动执行（或连点两次）不能同时下单
            if not self.exchange_scheduler.begin(plan_id, goods_name):
                raise ValueError("该计划正在兑换中，请稍候")
        error: Exception | None = None
        try:
            if not manual:
                # 先打上「已尝试」标记，调度器重载时才不会把同一个时间点再排一次
                with self.lock:
                    live = find_shop_plan(self.config, plan_id)
                    if live is not None:
                        exchange_at = int(live.get("exchange_at") or 0)
                        live["last_attempt_key"] = f"{live.get('goods_id', '')}:{exchange_at}"
                        live["last_run"] = datetime.now().isoformat(timespec="seconds")
                        save_config(self.config_path, self.config)
            self.log(f"开始{'手动' if manual else ''}执行商品兑换计划: {goods_name}", "exchange")
            try:
                result = self.shop_exchange_once(
                    plan,
                    on_progress=lambda attempt, msg: self.exchange_scheduler.update_progress(
                        plan_id, attempt=attempt, message=msg
                    ),
                )
            except Exception as exc:
                error = exc
                result = {"ok": False, "retcode": None, "message": f"异常: {exc}", "attempt": 0, "error": True}
            next_at = 0
            if not manual and not result.get("ok") and not result.get("error"):
                # 定时兑换没成（不是程序异常）：商品若还有下一次开抢，计划就续到那个时间
                self.exchange_scheduler.update_progress(plan_id, message="正在读取下次兑换时间")
                next_at = self._lookup_next_exchange_at(plan, goods_name)
            summary = summarize_exchange_result(result)
            with self.lock:
                live = find_shop_plan(self.config, plan_id)
                if live is not None:
                    live["last_ok"] = bool(result.get("ok"))
                    live["last_run"] = datetime.now().isoformat(timespec="seconds")
                    if result.get("ok"):
                        live["enable"] = False
                    elif next_at and self._can_roll_plan(live, plan):
                        # 期间页面把时间改了或暂停了就不动，以用户的为准
                        live["exchange_at"] = next_at
                        live["auto_rolls"] = int(live.get("auto_rolls") or 0) + 1
                        result["rescheduled_to"] = next_at
                        result["rescheduled_text"] = datetime.fromtimestamp(next_at, BJT).strftime("%Y-%m-%d %H:%M:%S")
                        summary = f"{summary}；已顺延到 {result['rescheduled_text']}"
                    live["last_result"] = summary
                    save_config(self.config_path, self.config)
        finally:
            self.exchange_scheduler.end(plan_id)
        # 移出锁外：重载会等被移除的线程退出，持锁等待可能互相卡住
        self.exchange_scheduler.reload(self.config)
        self.log(f"商品兑换计划完成: {goods_name}，{summary}", "exchange")
        if error is not None:
            raise error
        return result

    def _can_roll_plan(self, live: dict[str, Any], ran: dict[str, Any]) -> bool:
        """顺延前再确认一次：计划还在自动执行，且时间还是刚才跑的那个。"""
        return (
            live.get("enable") is not False
            and live.get("auto") is not False
            and int(live.get("exchange_at") or 0) == int(ran.get("exchange_at") or 0)
        )

    def _lookup_next_exchange_at(self, plan: dict[str, Any], goods_name: str) -> int:
        """重新读商品详情里的下次开抢时间。商品没有下一次、或始终读不到时返回 0，计划照常停下。"""
        goods_id = str(plan.get("goods_id") or "")
        with self.lock:
            config = copy.deepcopy(self.config)
        for attempt in range(1, NEXT_TIME_LOOKUP_TRIES + 1):
            try:
                with ApiClient(timeout=10.0) as client:
                    detail = ShopExchange(client, config).good_detail(goods_id)
            except Exception as exc:
                self.log(f"读取下次兑换时间失败（第 {attempt} 次）: {goods_name}，{exc}", "exchange")
                if attempt < NEXT_TIME_LOOKUP_TRIES:
                    time.sleep(1)
                continue
            next_at = int(detail.get("exchange_timestamp") or 0)
            # 只认比这次兑换时间和此刻都晚的时间，否则就是已经过去的开抢点
            if next_at > max(int(plan.get("exchange_at") or 0), int(time.time())):
                return next_at
            self.log(f"商品暂无下次兑换时间，不再顺延: {goods_name}", "exchange")
            return 0
        return 0

    def _plan_account_index(self, plan: dict[str, Any]) -> int:
        """兑换计划所属账号在当前列表里的下标：优先按 stuid 找，避免账号列表变动后指向别的账号。"""
        stuid = str(plan.get("account_stuid") or "").strip()
        if not stuid:
            return int(plan.get("account_index") or 0)
        with self.lock:
            index = find_account_index_by_stuid(self.config.get("accounts") or [], stuid)
        if index is None:
            raise ValueError("兑换计划所属账号已不存在，请重新选择执行账号")
        return index

    def _keep_refreshed_cookie(self, account: dict[str, Any], cookie_before: str) -> None:
        """商店接口用的是账号副本，期间用 stoken 刷新过 cookie_token 的话写回配置，下次不用再换。"""
        cookie = str(account.get("cookie") or "")
        if cookie == cookie_before:
            return
        with self.lock:
            accounts = self.config.get("accounts") or []
            index = find_account_index_by_stuid(accounts, str(account.get("stuid") or ""))
            if index is None:
                return
            accounts[index]["cookie"] = cookie
            save_config(self.config_path, self.config)

    def _account_by_index(self, account_index: int) -> dict[str, Any]:
        with self.lock:
            accounts = self.config.get("accounts") or []
            if account_index < 0 or account_index >= len(accounts):
                raise ValueError("请选择已登录账号")
            account = copy.deepcopy(accounts[account_index])
        if not str(account.get("cookie") or "").strip():
            raise ValueError("账号未登录或缺少 cookie")
        return account

    def start_login(
        self,
        account_index: int,
        timeout: int,
        account_payload: dict[str, Any] | None = None,
        draft: bool = False,
    ) -> None:
        with self.lock:
            if self.login_state.get("running"):
                raise RuntimeError("扫码登录正在进行")
            accounts = self.config.get("accounts") or []
            if not draft and (account_index < 0 or account_index >= len(accounts)):
                raise ValueError("请先添加账号")
            account_snapshot = dict(account_payload or {})
            if not draft:
                account_snapshot = dict(accounts[account_index])
            account_name = display_account_name(account_snapshot)
            self.login_state = {
                "running": True,
                "status": "starting",
                "account_index": account_index,
                "account": account_name,
                "draft": draft,
                "message": "正在生成二维码",
                "qr": "",
            }
            self._qr_refresh.clear()
            self._login_cancel.clear()
            self._login_generation += 1
            generation = self._login_generation
        thread = threading.Thread(
            target=self._login_worker,
            args=(account_index, timeout, account_snapshot, draft, generation),
            name="momolauncher-web-login",
            daemon=True,
        )
        thread.start()
        self.log(f"账号 {account_name} 开始扫码登录", "auth")

    def send_login_captcha(
        self,
        account_index: int,
        phone: str,
        account_payload: dict[str, Any] | None = None,
        draft: bool = False,
        aigis: str = "",
    ) -> dict[str, str]:
        phone = normalize_cn_phone(phone)
        account_snapshot, account_name = self._login_account_snapshot(account_index, account_payload, draft)
        with self.lock:
            if self.login_state.get("running"):
                raise RuntimeError("扫码登录正在进行")
        with ApiClient() as client:
            login = self._captcha_login(client)
            result = login.create_captcha(phone, aigis)
        self.log(f"账号 {account_name} 已发送验证码", "auth")
        return result

    def complete_login_captcha(
        self,
        account_index: int,
        phone: str,
        captcha: str,
        action_type: str,
        account_payload: dict[str, Any] | None = None,
        draft: bool = False,
        aigis: str = "",
    ) -> dict[str, Any]:
        phone = normalize_cn_phone(phone)
        captcha = str(captcha or "").strip()
        action_type = str(action_type or "").strip()
        if not captcha:
            raise ValueError("请输入短信验证码")
        if not action_type:
            raise ValueError("请先发送短信验证码")
        account_snapshot, account_name = self._login_account_snapshot(account_index, account_payload, draft)
        with self.lock:
            if self.login_state.get("running"):
                raise RuntimeError("扫码登录正在进行")
        with ApiClient() as client:
            login = self._captcha_login(client)
            token_data = login.login_by_mobile_captcha(phone, captcha, action_type, aigis)
            account_data = self._complete_login_data(login, token_data)
        account = self._save_login_account(account_index, account_snapshot, account_data, draft)
        account_name = display_account_name(account)
        if draft:
            self.log(f"账号 {account_name} 验证码登录成功，等待保存", "auth")
        else:
            self.log(f"账号 {account_name} 验证码登录成功，凭证已保存", "auth")
        return {
            "account_index": account_index,
            "draft": draft,
            "message": f"账号 {account_name} 登录成功" + ("，请保存账号" if draft else ""),
            "account_data": account_data,
        }

    def _login_account_snapshot(
        self,
        account_index: int,
        account_payload: dict[str, Any] | None,
        draft: bool,
    ) -> tuple[dict[str, Any], str]:
        with self.lock:
            accounts = self.config.get("accounts") or []
            if not draft and (account_index < 0 or account_index >= len(accounts)):
                raise ValueError("请先添加账号")
            account_snapshot = dict(account_payload or {})
            if not draft:
                account_snapshot = dict(accounts[account_index])
            account_name = display_account_name(account_snapshot)
        return account_snapshot, account_name

    def _captcha_login(self, client: ApiClient) -> CaptchaLogin:
        return CaptchaLogin(
            client,
            self._login_device(client),
            emit=lambda message: self.log(message, "auth"),
        )

    def _login_device(self, client: ApiClient) -> dict[str, Any]:
        """登录用的设备档案快照。fp 先尽量申请好；申请不到就不带这个头，不拿随机串顶替。"""
        self.ensure_device_fp(client, component="auth")
        with self.lock:
            return dict(self.config["device"])

    def _complete_login_data(self, login: QRLogin | CaptchaLogin, token_data: dict[str, str]) -> dict[str, str]:
        account_data = {**token_data, **login.get_additional_tokens(token_data["stoken"], token_data["mid"])}
        account_data["cookie"] = cookies.build_cookie(
            account_data["stuid"],
            account_data["mid"],
            account_data["ltoken"],
            account_data["cookie_token"],
        )
        return account_data

    def _save_login_account(
        self,
        account_index: int,
        account_snapshot: dict[str, Any],
        account_data: dict[str, str],
        draft: bool,
    ) -> dict[str, Any]:
        with self.lock:
            new_uid = str(account_data.get("stuid") or "").strip()
            duplicate = find_duplicate_uid(
                self.config.get("accounts") or [], new_uid, None if draft else account_index
            )
            if duplicate is not None:
                raise ValueError(f"UID {new_uid} 已存在，不能重复添加同一账号")
            account = {**account_snapshot, **account_data}
            if not str(account.get("name") or "").strip():
                account["name"] = account_data["stuid"]
            if not draft:
                self.config["accounts"][account_index] = account
                # 这个位置换成了另一个米游社账号时，绑定旧账号的兑换计划要停用，不能改用新账号的 cookie
                bind_shop_plan_accounts(self.config)
                save_config(self.config_path, self.config)
                self.log_file = log_path(self.config_path, self.config)
                configure_logger(self.log_file)
                self.scheduler.reload(self.config)
                self.exchange_scheduler.reload(self.config)
        return account

    def _login_worker(
        self,
        account_index: int,
        timeout: int,
        account_snapshot: dict[str, Any],
        draft: bool,
        generation: int,
    ) -> None:
        try:
            if self._login_cancel.is_set():
                return
            with self.lock:
                account_name = display_account_name(account_snapshot)
            with ApiClient() as client:
                login = QRLogin(client, self._login_device(client))
                url, ticket = login.fetch()
                qr = make_qr_data_uri(url)
                with self.lock:
                    self.login_state.update(
                        {
                            "status": "waiting",
                            "message": "等待扫码确认",
                            "qr": qr,
                            "qr_url": url,
                        }
                    )
                self.log(f"账号 {account_name} 等待扫码登录", "auth")
                scan = self._wait_with_refresh(login, ticket, timeout, account_name)
                if self._login_cancel.is_set():
                    return
                with self.lock:
                    self.login_state.update({"status": "exchanging", "message": "正在获取完整凭证"})
                account_data = self._complete_login_data(login, scan)
            account = self._save_login_account(account_index, account_snapshot, account_data, draft)
            with self.lock:
                account_name = display_account_name(account)
                if self._login_generation == generation:
                    self.login_state.update(
                        {
                            "running": False,
                            "status": "success",
                            "message": f"账号 {account_name} 登录成功" + ("，请保存账号" if draft else ""),
                            "qr": "",
                            "account_data": account_data,
                        }
                    )
            if draft:
                self.log(f"账号 {account_name} 登录成功，等待保存", "auth")
            else:
                self.log(f"账号 {account_name} 登录成功，凭证已保存", "auth")
        except Exception as exc:
            with self.lock:
                if self._login_generation == generation:
                    self.login_state.update(
                        {
                            "running": False,
                            "status": "error",
                            "message": str(exc),
                            "qr": "",
                        }
                    )
            self.log(f"扫码登录失败: {exc}", "auth")

    def _wait_with_refresh(self, login: QRLogin, ticket: str, timeout: int, account_name: str) -> dict[str, str]:
        while True:
            if self._login_cancel.is_set():
                raise RuntimeError("登录已取消")
            try:
                return login.wait(ticket, timeout=timeout, cancel=self._qr_refresh, cancel_events=[self._login_cancel])
            except _QrRefreshed:
                if self._login_cancel.is_set():
                    raise RuntimeError("登录已取消")
                self._qr_refresh.clear()
                self.log(f"账号 {account_name} 刷新二维码", "auth")
                url, ticket = login.fetch()
                qr = make_qr_data_uri(url)
                with self.lock:
                    self.login_state.update(
                        {
                            "status": "waiting",
                            "message": "等待扫码确认",
                            "qr": qr,
                            "qr_url": url,
                        }
                    )

    def refresh_login_qr(self) -> None:
        with self.lock:
            if not self.login_state.get("running"):
                raise RuntimeError("当前没有进行中的登录")
            if self.login_state.get("status") != "waiting":
                raise RuntimeError("当前不在等待扫码状态")
        self._qr_refresh.set()

    def cancel_login(self) -> None:
        with self.lock:
            if not self.login_state.get("running"):
                raise RuntimeError("当前没有进行中的登录")
            self.login_state.update(
                {
                    "running": False,
                    "status": "error",
                    "message": "登录流程已取消",
                    "qr": "",
                }
            )
        self._login_cancel.set()
        self.log("登录流程已取消", "auth")

    # -----------------------------------------------------------------------
    # 检查更新（GitHub Releases，仅提示下载，不自动安装）
    # -----------------------------------------------------------------------
    def update_status(self) -> dict[str, Any]:
        """``GET /api/update/status``：本地版本、检查状态与最近一次 Release 检查结果。"""
        with self.lock:
            state = copy.deepcopy(self.update_state)
            cfg = copy.deepcopy(self.config.get("update") or {})
        check = state.get("check")
        return {
            "local": updaterlib.local_version_info(),
            "checking": bool(state.get("checking", False)),
            "status": str(state.get("status") or "idle"),
            "message": str(state.get("message") or ""),
            "last_error": str(state.get("last_error") or ""),
            "next_check_at": str(state.get("next_check_at") or ""),
            "config": {
                "check_on_start": bool(cfg.get("check_on_start", True)),
                "check_interval_hours": int(cfg.get("check_interval_hours", 6) or 6),
            },
            "check": copy.deepcopy(check) if isinstance(check, dict) else None,
            "install_supported": bool(self.update_installer.supported),
            "install": self.update_installer.status(),
        }

    def update_install_status(self) -> dict[str, Any]:
        """``GET /api/update/install-status``：一键更新的下载/校验/安装状态。"""

        return {"ok": True, **self.update_installer.status()}

    def start_update_install(self, *, local: bool = True) -> dict[str, Any]:
        """``POST /api/update/install``：仅本机安装版可调用；立即返回并后台开始。"""

        if not local:
            raise PermissionError("仅允许本机操作")
        if not self.update_installer.supported:
            raise UpdateInstallError("只有安装版支持一键更新；请前往 GitHub Release 下载安装包")
        with self.lock:
            check = copy.deepcopy(self.update_state.get("check"))
        if not isinstance(check, dict):
            raise ValueError("请先点击「检查更新」，确认有新版本后再一键更新")
        latest = str(check.get("latest") or "")
        self.log(f"准备一键更新到 v{latest}…", "update")
        state = self.update_installer.start(check)
        return {"ok": True, **state}

    def cancel_update_install(self, *, local: bool = True) -> dict[str, Any]:
        """``POST /api/update/install/cancel``：仅本机可取消下载中的更新。"""
        if not local:
            raise PermissionError("仅允许本机操作")
        state = self.update_installer.cancel()
        return {"ok": True, **state}

    def _quit_for_update(self) -> None:
        """一键更新：下载/校验/辅助脚本就绪后让出主程序（桌面壳保存状态并退出窗口）。"""

        callback = self.quit_callback
        if callable(callback):
            self.log("一键更新：保存状态并退出应用以完成安装", "update")
            callback()
            return
        self.log("一键更新：结束本地服务以完成安装", "update")
        threading.Timer(0.8, lambda: os._exit(0)).start()

    def check_update(
        self,
        payload: dict[str, Any] | None = None,
        *,
        silent: bool = False,
        auto: bool = False,
        allow_cached: bool = False,
    ) -> dict[str, Any]:
        """检查 GitHub Release 最新版本；成功返回 ``check`` 结构。

        失败时把状态置为 ``error``（同时写 ``last_error``）并原样抛出，由 HTTP 层映射成 400。
        ``auto=True`` 且调用方在短时间内刚检查过时直接复用缓存，不重复打 GitHub API。
        """
        with self._update_check_lock:
            if allow_cached:
                with self.lock:
                    cached = copy.deepcopy(self.update_state.get("check"))
                    age = time.monotonic() - self._last_update_check_monotonic
                if cached and self._last_update_check_monotonic > 0 and age < UPDATE_PAGE_CHECK_COOLDOWN_SECONDS:
                    return cached
            if not silent:
                self.log("正在检查 GitHub Release 最新版本…", "update")
            with self.lock:
                self.update_state["checking"] = True
                self.update_state["status"] = "checking"
                self.update_state["message"] = "正在检查更新…"
                self.update_state["last_error"] = ""
            try:
                check = updaterlib.check_for_updates()
            except Exception as exc:
                message = str(exc) or "检查更新失败"
                with self.lock:
                    self.update_state["checking"] = False
                    self.update_state["status"] = "error"
                    self.update_state["message"] = message
                    self.update_state["last_error"] = message
                self.log(f"检查更新失败: {message}", "update")
                raise
            message = updaterlib.format_check_message(check)
            now_mono = time.monotonic()
            should_log_discovery = False
            with self.lock:
                self._last_update_check_monotonic = now_mono
                self.update_state["checking"] = False
                self.update_state["status"] = "checked"
                self.update_state["message"] = message
                self.update_state["last_error"] = ""
                self.update_state["check"] = check
                latest = str(check.get("latest") or "")
                if silent and check.get("has_update") and latest and latest != self._update_last_logged_latest:
                    self._update_last_logged_latest = latest
                    should_log_discovery = True
            if not silent:
                self.log(f"检查更新完成：{message}", "update")
            elif should_log_discovery:
                self.log(
                    f"检测到新版本 v{check.get('latest')}（{check.get('release_name') or 'MoMoLauncher'}），"
                    "可在「版本更新」中前往 GitHub Release 下载",
                    "update",
                )
            return check

    def update_apply(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """``POST /api/update/apply``：不再安装或重启，只给出 Release / 下载地址提示。

        已有检查结果时带上对应 Release 链接；还没检查过就回落到仓库 Releases 主页（不联网）。
        """
        with self.lock:
            check = copy.deepcopy(self.update_state.get("check"))
        guide = updaterlib.build_manual_update_guide(check if isinstance(check, dict) else None)
        self.log(guide["message"], "update")
        return guide

def make_qr_data_uri(text: str) -> str:
    image = qrcode.make(text)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    encoded = base64.b64encode(stream.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def display_account_name(account: dict[str, Any]) -> str:
    return str(account.get("name") or account.get("stuid") or "未命名账号")


def parse_avatar_key(value: str) -> str:
    """把页面传来的头像键规整成 UID（纯数字，≤20 位），不合法返回空串。"""
    uid = str(value or "").strip()
    if not (uid.isascii() and uid.isdigit() and len(uid) <= 20):
        return ""
    return uid


def normalize_cn_phone(phone: str) -> str:
    digits = "".join(char for char in str(phone or "") if char.isdigit())
    if len(digits) != 11:
        raise ValueError("请输入 11 位手机号")
    return digits


def find_duplicate_uid(
    accounts: list[dict[str, Any]], uid: str, exclude_index: int | None = None
) -> int | None:
    if not uid:
        return None
    for index, account in enumerate(accounts):
        if exclude_index is not None and index == exclude_index:
            continue
        if str(account.get("stuid") or "").strip() == uid:
            return index
    return None


def diff_config(old: Any, new: Any, path: str = "") -> list[tuple[str, Any, Any]]:
    if type(old) is not type(new):
        return [(path or "<root>", old, new)]
    if isinstance(old, dict):
        changes: list[tuple[str, Any, Any]] = []
        keys = sorted(set(old) | set(new), key=str)
        for key in keys:
            child_path = f"{path}.{key}" if path else str(key)
            if key not in old:
                changes.extend(diff_added_config(new[key], child_path))
            elif key not in new:
                changes.extend(diff_removed_config(old[key], child_path))
            else:
                changes.extend(diff_config(old[key], new[key], child_path))
        return changes
    if isinstance(old, list):
        changes = []
        common = min(len(old), len(new))
        for index in range(common):
            changes.extend(diff_config(old[index], new[index], f"{path}[{index}]"))
        for index in range(common, len(old)):
            changes.extend(diff_removed_config(old[index], f"{path}[{index}]"))
        for index in range(common, len(new)):
            changes.extend(diff_added_config(new[index], f"{path}[{index}]"))
        return changes
    if old != new:
        return [(path or "<root>", old, new)]
    return []


def diff_added_config(value: Any, path: str) -> list[tuple[str, Any, Any]]:
    if isinstance(value, dict):
        changes: list[tuple[str, Any, Any]] = []
        for key in sorted(value, key=str):
            changes.extend(diff_added_config(value[key], f"{path}.{key}"))
        return changes
    if isinstance(value, list):
        changes = []
        for index, item in enumerate(value):
            changes.extend(diff_added_config(item, f"{path}[{index}]"))
        return changes
    return [(path, None, value)]


def diff_removed_config(value: Any, path: str) -> list[tuple[str, Any, Any]]:
    if isinstance(value, dict):
        changes: list[tuple[str, Any, Any]] = []
        for key in sorted(value, key=str):
            changes.extend(diff_removed_config(value[key], f"{path}.{key}"))
        return changes
    if isinstance(value, list):
        changes = []
        for index, item in enumerate(value):
            changes.extend(diff_removed_config(item, f"{path}[{index}]"))
        return changes
    return [(path, value, None)]


def format_config_value(path: str, value: Any) -> str:
    if is_sensitive_config_path(path):
        return mask_sensitive_value(value)
    text = json.dumps(redact_config_value(value), ensure_ascii=False, sort_keys=True)
    if len(text) > 120:
        return text[:117] + "..."
    return text


def redact_config_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: mask_sensitive_value(child) if is_sensitive_config_path(str(key)) else redact_config_value(child)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [redact_config_value(item) for item in value]
    return value


def mask_sensitive_value(value: Any) -> str:
    return "<空>" if value in (None, "") else "<已设置>"


def should_log_config_change(path: str, old_value: Any, new_value: Any) -> bool:
    if format_config_value(path, old_value) == format_config_value(path, new_value):
        return False
    if old_value is None and new_value in ("", [], {}, None):
        return False
    return True


def is_sensitive_config_path(path: str) -> bool:
    sensitive_names = {
        "cookie",
        "stoken",
        "mid",
        "token",
        "tokens",
        "webhook",
        "userkey",
        "api_key",
        "secret",
        "client_secret",
        "password",
        "smtp_password",
        "fp",
    }
    parts = [part.split("[", 1)[0].lower() for part in path.replace("]", "").split(".")]
    return any(part in sensitive_names or part.endswith("_token") for part in parts)


def first_query(query: dict[str, list[str]], key: str, default: str = "") -> str:
    values = query.get(key)
    if not values:
        return default
    return values[0]


class Handler(BaseHTTPRequestHandler):
    app: WebApp

    def log_message(self, format: str, *args: object) -> None:
        return

    def _client_is_local(self) -> bool:
        """当前请求是否来自回环地址；桌面本地 API 一律只接受回环客户端。"""
        address = self.client_address[0] if self.client_address else ""
        return desktoplib.loopback_client(address)

    def _require_local(self) -> bool:
        if self._client_is_local():
            return True
        # 拒绝前先排空（有界的）请求体，避免客户端发送 JSON 后只收到连接重置而读不到 403。
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except (TypeError, ValueError):
            length = 0
        if 0 < length <= 1024 * 1024:
            try:
                self.rfile.read(length)
            except OSError:
                pass
        self.send_error_json("仅允许本机访问", HTTPStatus.FORBIDDEN)
        return False

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if not self._require_local():
                return
            if path == "/api/config":
                self.send_json(self.app.get_config())
                return
            if path == "/api/status":
                self.send_json(self.app.status())
                return
            if path == "/api/daily-note":
                try:
                    self.send_json(self.app.daily_notes(str(first_query(query, "account"))))
                except ValueError as exc:
                    self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                return
            if path == "/api/account/points":
                self.send_json(self.app.account_points(first_query(query, "uid", "")))
                return
            if path == "/api/account/avatars":
                uids = [uid.strip() for uid in first_query(query, "uids").split(",")]
                self.send_json(self.app.account_avatars(uids))
                return
            if path == "/api/shop/goods":
                self.send_json(self.app.shop_goods(str(first_query(query, "game"))))
                return
            if path == "/api/shop/good-detail":
                self.send_json(self.app.shop_good_detail(str(first_query(query, "goods_id"))))
                return
            if path == "/api/shop/account-meta":
                account_index = int(first_query(query, "account_index", "0") or 0)
                game_biz = str(first_query(query, "game_biz", ""))
                self.send_json(self.app.shop_account_meta(account_index, game_biz))
                return
            if path == "/api/shop/device-fp":
                self.send_json(self.app.ensure_shop_device_fp())
                return
            if path == "/api/device":
                self.send_json(self.app.device_info())
                return
            if path == "/api/desktop/info":
                self.send_json(self.app.desktop_info(local=self._client_is_local()))
                return
            if path == "/api/desktop/game-status":
                self.send_json(self.app.game_status())
                return
            if path == "/api/desktop/launch-info":
                self.send_json(self.app.launch_info_status())
                return
            if path == "/api/launch-policy/status":
                self.send_json({"ok": True, **self.app.launch_policy_status()})
                return
            if path == "/api/official/feed":
                self.send_json(self.app.official_feed())
                return
            if path.startswith("/api/official/media/"):
                media_id = unquote(path[len("/api/official/media/"):])
                media = self.app.official_media(media_id)
                if media is None:
                    self.send_error_json("官方图片不存在", HTTPStatus.NOT_FOUND)
                    return
                data, content_type = media
                self.send_bytes(data, content_type)
                return
            if path == "/api/update/status":
                self.send_json(self.app.update_status())
                return
            if path == "/api/update/install-status":
                self.send_json(self.app.update_install_status())
                return
            self.serve_static(path)
        except Exception as exc:
            self.send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if not self._require_local():
                return
            payload = self.read_json()
            if path == "/api/config":
                self.app.set_config(payload)
                self.send_json({"ok": True})
                return
            if path == "/api/daily-note/verification/start":
                result = self.app.start_note_verification(
                    str(payload.get("account") or ""),
                    str(payload.get("uid") or ""),
                    str(payload.get("server") or ""),
                    str(payload.get("trace_id") or ""),
                )
                self.send_json(result)
                return
            if path == "/api/daily-note/verification/complete":
                self.send_json(self.app.complete_note_verification(payload))
                return
            if path == "/api/task-verification/complete":
                self.send_json(self.app.complete_task_verification(payload))
                return
            if path == "/api/task-verification/cancel":
                self.send_json(self.app.cancel_task_verification(payload))
                return
            if path == "/api/device/import":
                self.send_json({"ok": True, **self.app.import_device(str(payload.get("text") or ""))})
                return
            if path == "/api/device/fp":
                self.send_json({"ok": True, **self.app.issue_device_fp()})
                return
            if path == "/api/device/reset":
                self.send_json({"ok": True, **self.app.reset_device(str(payload.get("model") or ""))})
                return
            if path == "/api/desktop/settings":
                result = self.app.update_desktop_settings(payload, local=self._client_is_local())
                self.send_json(result)
                return
            if path == "/api/desktop/launch-game":
                result = self.app.launch_game(local=self._client_is_local())
                self.send_json(result)
                return
            if path == "/api/launch-policy/check":
                result = self.app.check_launch_policy()
                self.send_json({"ok": True, **result})
                return
            if path == "/api/launch-policy/override":
                result = self.app.update_launch_policy_override(payload)
                self.send_json({"ok": True, **result})
                return
            if path == "/api/launch-policy/notice/ack":
                result = self.app.ack_launch_policy_notice(payload)
                self.send_json({"ok": True, **result})
                return
            if path == "/api/official/settings":
                result = self.app.update_official_settings(payload, local=self._client_is_local())
                self.send_json(result)
                return
            if path == "/api/official/refresh":
                self.send_json(self.app.refresh_official_feed())
                return
            if path == "/api/official/cache/clear":
                self.send_json(self.app.clear_official_cache())
                return
            if path == "/api/update/check":
                is_auto = bool(payload.get("auto")) if isinstance(payload, dict) else False
                self.app.check_update(
                    payload,
                    silent=is_auto,
                    auto=is_auto,
                    allow_cached=is_auto,
                )
                self.send_json({"ok": True, **self.app.update_status()})
                return
            if path == "/api/update/apply":
                result = self.app.update_apply(payload)
                self.send_json({"ok": True, **result})
                return
            if path == "/api/update/install":
                try:
                    result = self.app.start_update_install(local=self._client_is_local())
                except UpdateInstallBusy as exc:
                    self.send_error_json(str(exc), HTTPStatus.CONFLICT)
                    return
                except UpdateInstallError as exc:
                    self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self.send_json(result)
                return
            if path == "/api/update/install/cancel":
                try:
                    result = self.app.cancel_update_install(local=self._client_is_local())
                except UpdateInstallNotCancellable as exc:
                    self.send_error_json(str(exc), HTTPStatus.CONFLICT)
                    return
                except UpdateInstallError as exc:
                    self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
                    return
                self.send_json(result)
                return
            if path == "/api/run":
                self.app.log("收到手动执行请求", "web")
                started = self.app.scheduler.run_now()
                if not started:
                    self.app.log("手动执行请求被拒绝：任务正在运行", "scheduler")
                    self.send_error_json("任务正在运行", HTTPStatus.CONFLICT)
                    return
                self.send_json({"ok": True})
                return
            if path == "/api/login/start":
                account_index = int(payload.get("account_index", -1))
                timeout = int(payload.get("timeout") or 120)
                account_payload = payload.get("account")
                if account_payload is not None and not isinstance(account_payload, dict):
                    raise ValueError("账号数据必须是 JSON 对象")
                self.app.start_login(account_index, timeout, account_payload, bool(payload.get("draft")))
                self.send_json({"ok": True})
                return
            if path == "/api/login/captcha/send":
                account_index = int(payload.get("account_index", -1))
                account_payload = payload.get("account")
                if account_payload is not None and not isinstance(account_payload, dict):
                    raise ValueError("账号数据必须是 JSON 对象")
                result = self.app.send_login_captcha(
                    account_index,
                    str(payload.get("phone") or ""),
                    account_payload,
                    bool(payload.get("draft")),
                    str(payload.get("aigis") or ""),
                )
                self.send_json({"ok": True, **result})
                return
            if path == "/api/login/captcha/verify":
                account_index = int(payload.get("account_index", -1))
                account_payload = payload.get("account")
                if account_payload is not None and not isinstance(account_payload, dict):
                    raise ValueError("账号数据必须是 JSON 对象")
                result = self.app.complete_login_captcha(
                    account_index,
                    str(payload.get("phone") or ""),
                    str(payload.get("captcha") or ""),
                    str(payload.get("action_type") or ""),
                    account_payload,
                    bool(payload.get("draft")),
                    str(payload.get("aigis") or ""),
                )
                self.send_json({"ok": True, **result})
                return
            if path == "/api/login/refresh":
                self.app.refresh_login_qr()
                self.send_json({"ok": True})
                return
            if path == "/api/login/cancel":
                self.app.cancel_login()
                self.send_json({"ok": True})
                return
            if path == "/api/shop/exchange":
                plan_id = str(payload.get("plan_id") or "")
                if not plan_id and "plan_index" in payload:
                    # 旧页面缓存还在发下标，翻译成 id
                    plans = self.app.config.get("shop_exchange", {}).get("plans") or []
                    index = int(payload.get("plan_index"))
                    if 0 <= index < len(plans):
                        plan_id = str(plans[index].get("id") or "")
                if plan_id:
                    result = self.app.shop_exchange_plan_once(plan_id)
                    self.send_json({"ok": True, "result": result, "config": self.app.get_config()})
                    return
                plan = payload.get("plan")
                if not isinstance(plan, dict):
                    raise ValueError("兑换计划必须是 JSON 对象")
                self.send_json({"ok": True, "result": self.app.shop_exchange_adhoc(plan)})
                return
            self.send_error_json("接口不存在", HTTPStatus.NOT_FOUND)
        except AigisRequired as exc:
            self.send_json(
                {
                    "ok": False,
                    "error": str(exc),
                    "code": "aigis_required",
                    "aigis": exc.aigis,
                },
                HTTPStatus.PRECONDITION_REQUIRED,
            )
        except PermissionError as exc:
            # 桌面设置 / 启动游戏仅允许回环客户端
            self.send_error_json(str(exc), HTTPStatus.FORBIDDEN)
        except Exception as exc:
            self.send_error_json(str(exc), HTTPStatus.BAD_REQUEST)

    def serve_static(self, path: str) -> None:
        if path == "/":
            path = "/index.html"
        relative = pathlib.Path(unquote(path).lstrip("/"))
        # 移除版本参数（如 /app.js?v=123 -> /app.js）
        if len(relative.parts) > 0:
            file_part = relative.parts[-1]
            if "?" in file_part:
                file_part = file_part.split("?")[0]
                relative = pathlib.Path(*relative.parts[:-1], file_part)

        target = (WEB_ROOT / relative).resolve()
        root = WEB_ROOT.resolve()
        if root not in target.parents and target != root:
            self.send_error_json("路径非法", HTTPStatus.FORBIDDEN)
            return
        if not target.exists() or not target.is_file():
            self.send_error_json("文件不存在", HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()

        # 如果是 HTML 文件，给静态资源添加版本号
        if content_type == "text/html":
            html_content = data.decode("utf-8")
            for script in ("shop.js", "app.js", "official.js", "home.js", "settings.js", "shell.js", "launch_policy.js"):
                script_path = WEB_ROOT / script
                if script_path.exists():
                    mtime = int(script_path.stat().st_mtime)
                    html_content = html_content.replace(f'src="/{script}"', f'src="/{script}?v={mtime}"')
            for stylesheet in ("ui.css",):
                style_path = WEB_ROOT / stylesheet
                if style_path.exists():
                    mtime = int(style_path.stat().st_mtime)
                    html_content = html_content.replace(
                        f'href="/{stylesheet}"', f'href="/{stylesheet}?v={mtime}"'
                    )
            data = html_content.encode("utf-8")

        # ETag 取最终发出的内容：HTML 里注入了脚本版本号，只看 HTML 文件本身会让旧页面一直 304
        etag = f'"{hashlib.sha1(data).hexdigest()[:16]}"'

        # 检查 If-None-Match 头
        if self.headers.get("If-None-Match") == etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.end_headers()
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def send_json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def send_bytes(self, data: bytes, content_type: str) -> None:
        """发送二进制响应（官方图片）：不套 JSON、不加 charset。"""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        # 本机磁盘缓存已负责省流量；浏览器不长期缓存，清缓存 / 刷新后能立即重新取图
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_error_json(self, message: str, status: HTTPStatus) -> None:
        self.send_json({"ok": False, "error": message}, status=status)


def local_app_url(host: str, port: int) -> str:
    """构造桌面 WebView2 加载的本地回环界面 URL。"""

    raw_host = str(host or "").strip()
    if raw_host in ("", "0.0.0.0", "::", "[::]"):
        display_host = "127.0.0.1"
    elif raw_host.startswith("["):
        display_host = raw_host
    elif ":" in raw_host:
        display_host = f"[{raw_host}]"
    else:
        display_host = raw_host
    return f"http://{display_host}:{int(port)}"


class LocalHTTPServer(ThreadingHTTPServer):
    """桌面内嵌界面使用的本地回环 HTTP 服务。

    Windows 上 ``SO_REUSEADDR`` 允许多个监听者绑定同一端口，会让 ``create_server``
    误以为端口可用；关闭地址复用，让 bind 抛出 10048 并触发端口顺延；POSIX 保留
    地址复用，便于重启。服务只允许绑定回环地址，不再提供外网访问。
    """

    allow_reuse_address = os.name != "nt"


def create_server(host: str, port: int) -> tuple[LocalHTTPServer, int]:
    if not desktoplib.loopback_client(host):
        raise ValueError("仅支持本机回环监听")
    last_error: OSError | None = None
    for candidate in range(port, port + 30):
        try:
            server = LocalHTTPServer((host, candidate), Handler)
            # port=0 时由系统分配实际端口；FakeServer 测试替身没有 server_address 时回退候选值。
            try:
                actual = int(server.server_address[1])
            except (AttributeError, IndexError, TypeError, ValueError):
                actual = candidate
            return server, actual
        except OSError as exc:
            last_error = exc
            winerror = getattr(exc, "winerror", None)
            posix_errno = getattr(exc, "errno", None)
            if winerror not in (10013, 10048) and posix_errno not in (errno.EADDRINUSE, errno.EACCES):
                raise
    raise OSError(f"端口 {port}-{port + 29} 都无法监听: {last_error}")
