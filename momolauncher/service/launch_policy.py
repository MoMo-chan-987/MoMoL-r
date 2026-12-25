# -*- coding: utf-8 -*-
"""启动策略拉取、last-known-good 缓存、override 与通知状态。"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import pathlib
import tempfile
import threading
import time
from typing import Any, Callable, Mapping

import httpx

from ..core import launch_policy as core
from ..core.config import resolve_storage_path
from ..core.updater import get_current_version

STATE_FILE_NAME = "launch-policy-state.json"
CHECK_INTERVAL_SECONDS = 30 * 60
INITIAL_DELAY_SECONDS = 0.2
REQUEST_TIMEOUT_SECONDS = 10.0


class LaunchPolicyError(RuntimeError):
    """启动策略服务操作错误（可直接展示）。"""


def _now_iso(ts: float | None = None) -> str:
    stamp = time.time() if ts is None else ts
    return _dt.datetime.fromtimestamp(stamp, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LaunchPolicyService:
    """远程启动策略的客户端状态机。

    * 启动时异步检查一次，之后每 30 分钟；设置页可立即检查。
    * 拉取失败保留 last-known-good；从未取得过策略时返回 never。
    * 只有更高 revision 才会替换当前策略并清除 override。
    """

    def __init__(
        self,
        config_path: pathlib.Path,
        config_provider: Callable[[], Mapping[str, Any]],
        *,
        log: Callable[[str], None] | None = None,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.time,
        interval: float = CHECK_INTERVAL_SECONDS,
        initial_delay: float = INITIAL_DELAY_SECONDS,
        start_thread: bool = False,
        public_key_b64: str | None = None,
        key_id: str | None = None,
    ) -> None:
        self.config_path = pathlib.Path(config_path)
        self._config_provider = config_provider
        self._log = log or (lambda message: None)
        self._clock = clock
        self.interval = float(interval)
        self.initial_delay = float(initial_delay)
        self._owned_client: httpx.Client | None = None
        self._client = client or httpx.Client(timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS), follow_redirects=True)
        if client is None:
            self._owned_client = self._client
        self._lock = threading.RLock()
        self._fetch_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._initial_checked = threading.Event()
        self._start_thread = bool(start_thread)
        self._public_key_b64 = public_key_b64 or core.POLICY_PUBLIC_KEY_B64
        self._key_id = key_id or core.POLICY_KEY_ID
        self._valid_envelope: str = ""
        self._valid_payload: dict[str, Any] | None = None
        self._etag: str = ""
        self._last_checked_at: str = ""
        self._last_error: str = ""
        self._override_revision: int | None = None
        self._override_rule_id: str = ""
        self._seen_notices: list[str] = []
        # 是否真的经历过 force_gfu（直到恢复通知被确认才清除）；用于避免新装/升级用户第一次运行
        # 在没有实际降级经历时看到“插件已恢复兼容”。
        self._forced_since_restore: bool = False
        self._load_state()

    # ------------------------------------------------------------------
    # 路径与持久化
    # ------------------------------------------------------------------
    def _state_path(self) -> pathlib.Path:
        config = self._config_provider() or {}
        storage = config.get("storage") if isinstance(config, Mapping) else {}
        data_dir = str((storage or {}).get("data_dir") or "data")
        return resolve_storage_path(self.config_path, data_dir) / STATE_FILE_NAME

    def _load_state(self) -> None:
        path = self._state_path()
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(loaded, Mapping):
            return
        envelope = loaded.get("last_valid_envelope")
        if isinstance(envelope, str) and envelope:
            try:
                payload = core.verify_policy_document(
                    envelope, public_key_b64=self._public_key_b64, key_id=self._key_id
                )
            except core.LaunchPolicyError:
                payload = None
            if payload is not None:
                self._valid_envelope = envelope
                self._valid_payload = payload
        self._etag = str(loaded.get("etag") or "")
        self._last_checked_at = str(loaded.get("last_checked_at") or "")
        self._last_error = str(loaded.get("last_error") or "")
        override_rev = loaded.get("override_revision")
        if isinstance(override_rev, int) and not isinstance(override_rev, bool):
            self._override_revision = override_rev
        self._override_rule_id = str(loaded.get("override_rule_id") or "")
        seen = loaded.get("seen_notices")
        if isinstance(seen, list):
            self._seen_notices = [str(item) for item in seen if isinstance(item, str)][-50:]
        self._forced_since_restore = loaded.get("forced_since_restore") is True
        # 旧状态没有该字段：如果最后有效策略仍是 force_gfu，说明这台客户端确实经历过强制，
        # 补记标记，之后收到恢复策略时仍会正常提示。
        self._sync_forced_marker()

    def _save_state(self) -> None:
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "version": 1,
            "last_valid_envelope": self._valid_envelope,
            "etag": self._etag,
            "last_checked_at": self._last_checked_at,
            "last_error": self._last_error,
            "override_revision": self._override_revision,
            "override_rule_id": self._override_rule_id,
            "seen_notices": list(self._seen_notices),
            "forced_since_restore": bool(self._forced_since_restore),
        }
        raw = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=".launch-policy-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(raw)
            os.replace(temp_name, path)
        finally:
            try:
                os.unlink(temp_name)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # 查询与解析
    # ------------------------------------------------------------------
    def _preference(self) -> str:
        config = self._config_provider() or {}
        desktop = config.get("desktop") if isinstance(config, Mapping) else {}
        value = str((desktop or {}).get("launch_backend") or "exh").strip().lower()
        return value if value in core.BACKENDS else "exh"

    def _last_error_safe(self, message: str) -> str:
        return str(message or "")[:240]

    def _resolution(self) -> dict[str, Any]:
        with self._lock:
            payload = copy.deepcopy(self._valid_payload)
            override_rev = self._override_revision
            override_rule = self._override_rule_id
            last_error = self._last_error
            last_checked_at = self._last_checked_at
            forced_since_restore = self._forced_since_restore
        resolution = core.resolve_launch_policy(
            payload=payload,
            app_version=get_current_version(),
            preference=self._preference(),
            override_revision=override_rev,
            override_rule_id=override_rule,
        )
        if payload is None:
            status = "never"
        elif last_error:
            status = "stale"
        else:
            status = "fresh"
        restore_notice_armed = (
            resolution.get("action") not in core.RESTORE_ACTIONS or forced_since_restore
        )
        resolution.update(
            {
                "status": status,
                "issued_at": str(payload.get("issued_at") or "") if payload else "",
                "last_checked_at": last_checked_at,
                "last_error": last_error,
                "notice_unseen": bool(
                    resolution.get("notice_key")
                    and resolution["notice_key"] not in self._seen_notices
                    and restore_notice_armed
                ),
                "source_url": core.POLICY_URL,
            }
        )
        return resolution

    def _sync_forced_marker(self, *, persist: bool = True) -> None:
        """命中 force_gfu 时记录“经历过强制”；不会自动清除，直到恢复通知被确认。"""

        if self._valid_payload is None or self._forced_since_restore:
            return
        if self._resolution().get("action") != "force_gfu":
            return
        self._forced_since_restore = True
        if persist:
            self._save_state()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._resolution()

    def effective_backend(self) -> str:
        with self._lock:
            return str(self._resolution()["effective_backend"])

    def wait_initial_check(self, timeout: float = 3.0) -> None:
        """首次启动时最多等待初始检查，避免刚打开就用旧后端启动。"""

        if not self._start_thread:
            return
        if not self._initial_checked.is_set():
            self._initial_checked.wait(timeout=max(0.0, float(timeout)))

    # ------------------------------------------------------------------
    # override / notices（只对本机 UI 暴露）
    # ------------------------------------------------------------------
    def set_override_exh(self) -> dict[str, Any]:
        with self._lock:
            resolution = self._resolution()
            if resolution.get("action") != "force_gfu" or resolution.get("preference") != "exh":
                raise LaunchPolicyError("当前没有可例外的强制 GFU 云控")
            self._override_revision = int(resolution["revision"])
            self._override_rule_id = str(resolution["rule_id"] or "")
            self._save_state()
            return self._resolution()

    def clear_override(self) -> dict[str, Any]:
        with self._lock:
            self._override_revision = None
            self._override_rule_id = ""
            self._save_state()
            return self._resolution()

    def ack_notice(self, key: str) -> dict[str, Any]:
        key = str(key or "").strip()
        if not key or len(key) > 200:
            raise LaunchPolicyError("通知标识无效")
        with self._lock:
            changed = False
            if key not in self._seen_notices:
                self._seen_notices.append(key)
                changed = True
            resolution = self._resolution()
            if (
                resolution.get("action") in core.RESTORE_ACTIONS
                and key == str(resolution.get("notice_key") or "")
                and self._forced_since_restore
            ):
                # 恢复通知已被用户确认，清除“经历过强制”标记；以后没有新的 force 就保持安静。
                self._forced_since_restore = False
                changed = True
            if changed:
                self._seen_notices = self._seen_notices[-50:]
                self._save_state()
            return self._resolution()

    # ------------------------------------------------------------------
    # 拉取
    # ------------------------------------------------------------------
    def check_now(self) -> dict[str, Any]:
        """立即拉取策略（线程安全、串行化）。返回最新 status。"""

        with self._fetch_lock:
            self._check_locked()
            self._initial_checked.set()
        return self.status()

    def _check_locked(self) -> None:
        with self._lock:
            headers = {
                "User-Agent": "MoMoLauncher-Policy",
                "Accept": "application/json",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
            if self._etag:
                headers["If-None-Match"] = self._etag
            now_iso = _now_iso(self._clock())
        try:
            with self._client.stream("GET", core.POLICY_URL, headers=headers) as response:
                if response.status_code == 304:
                    with self._lock:
                        self._last_checked_at = now_iso
                        self._last_error = ""
                        self._save_state()
                    return
                if response.status_code != 200:
                    raise LaunchPolicyError(f"启动策略请求失败（HTTP {response.status_code}）")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > core.MAX_POLICY_BYTES:
                        raise LaunchPolicyError("启动策略文件超过大小限制")
                    chunks.append(chunk)
                raw = b"".join(chunks).decode("utf-8")
                etag = str(response.headers.get("etag") or "")
            payload = core.verify_policy_document(
                raw, public_key_b64=self._public_key_b64, key_id=self._key_id
            )
            with self._lock:
                current = self._valid_payload
                if current is not None:
                    current_rev = int(current["revision"])
                    candidate_rev = int(payload["revision"])
                    if candidate_rev < current_rev:
                        raise LaunchPolicyError("启动策略 revision 低于本地有效版本，已忽略")
                    if candidate_rev == current_rev and payload != current:
                        raise LaunchPolicyError("启动策略 revision 相同但内容不同，已忽略")
                changed = current is None or int(payload["revision"]) > int(current["revision"])
                if changed:
                    self._valid_envelope = raw
                    self._valid_payload = payload
                    self._override_revision = None
                    self._override_rule_id = ""
                    prefix = f"{payload['revision']}:"
                    self._seen_notices = [key for key in self._seen_notices if key.startswith(prefix)]
                    self._log(f"启动策略已更新：revision {payload['revision']}，规则 {len(payload.get('rules') or [])} 条")
                self._etag = etag
                self._last_checked_at = now_iso
                self._last_error = ""
                # 当前生效规则若为 force_gfu，则记录实际经历；persist=False 由下面统一落盘。
                self._sync_forced_marker(persist=False)
                self._save_state()
        except Exception as exc:  # noqa: BLE001 - 拉取/校验失败不能影响 UI 与启动
            with self._lock:
                self._last_checked_at = now_iso
                self._last_error = self._last_error_safe(str(exc) or exc.__class__.__name__)
                try:
                    self._save_state()
                except OSError:
                    pass
            self._log(f"启动策略检查失败：{self._last_error}")

    # ------------------------------------------------------------------
    # 后台线程
    # ------------------------------------------------------------------
    def start(self) -> None:
        self._start_thread = True
        self._stop.clear()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="momolauncher-launch-policy", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        if self._stop.wait(timeout=max(0.0, self.initial_delay)):
            self._initial_checked.set()
            return
        while not self._stop.is_set():
            try:
                self.check_now()
            except Exception:  # noqa: BLE001
                pass
            if self._stop.wait(timeout=self.interval):
                break
        self._initial_checked.set()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        client = self._owned_client
        self._owned_client = None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
