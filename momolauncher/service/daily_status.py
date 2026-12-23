# -*- coding: utf-8 -*-
"""首页「今日任务」状态：解析本次任务运行的消息流并持久化到 ``data/daily-status.json``。

数据来源：``WebApp.run_all()`` 期间 ``run_tasks(..., emit_component=...)`` 的消息流。
任务线程是串行的，这里只做**只读解析**，不修改任务输出格式；解析失败/文件损坏/写盘失败
都不能影响任务执行（所有入口吞掉自身异常，只通过可选 ``on_error`` 上报一次）。

对外结构（``GET /api/status`` 的 ``daily_tasks``，同时也是落盘文件内容）：见 ``_build_empty``。
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import re
import threading
from datetime import datetime
from typing import Any, Callable, Mapping

from .. import constants as c
from ..core.config import resolve_storage_path

DAILY_STATUS_FILENAME = "daily-status.json"
MAX_FAILURES = 20
MAX_FAILURE_CHARS = 200
MAX_NOTE_CHARS = 300

BBS_ITEM_NAMES: tuple[tuple[str, str], ...] = (
    ("checkin", "社区签到"),
    ("read", "看帖"),
    ("like", "点赞"),
    ("share", "分享"),
)
_INTERACTION_KEYS = ("read", "like", "share")
_BBS_TASK_NAME_TO_KEY = {"社区签到": "checkin", "看帖任务": "read", "点赞任务": "like", "分享任务": "share"}

_GAME_KEY_BY_NAME = {str(item["name"]): key for key, item in c.GAMES.items()}
_GAME_NAMES = tuple(_GAME_KEY_BY_NAME)
_CLOUD_KEY_BY_NAME = {str(item["name"]): key for key, item in c.CLOUD_GAMES.items()}
_CLOUD_NAMES = tuple(_CLOUD_KEY_BY_NAME)
_FORUM_NAME_TO_ID = {str(item["name"]): forum_id for forum_id, item in c.BBS_FORUMS.items()}

_ACCOUNT_RE = re.compile(r"^# 账号 \d+/\d+: (.+)$")
_GAME_MARKER_RE = re.compile(r"^== (.+) ==$")
_GAME_FAIL_RE = re.compile(r"^(" + "|".join(re.escape(name) for name in _GAME_NAMES) + r") 签到失败: (.+)$")
_ROLE_RE = re.compile(r"^(?P<nick>.+)\((?P<uid>[^()]*)\) (?P<rest>.+)$")
_FORUM_SIGN_RE = re.compile(r"^(?P<forum>.+?) 社区签到(?P<rest>.*)$")
_FORUM_START_RE = re.compile(r"^正在进行(.+)社区签到$")
_BBS_PROGRESS_RE = re.compile(r"^米游币今日进度：已获得 (\d+)，还可获得 (\d+)，预计总共可获得 (\d+)$")
_BBS_FINAL_RE = re.compile(r"^社区任务结束：今日已得 (\d+)，还能获得 (\d+)，当前总计 (\d+)$")
_BBS_SUMMARY_RE = re.compile(
    r"^米游币任务汇总：成功 (\d+)，失败 (\d+)，跳过 (\d+)，今日总共可获得 (\d+)，实际已获得 (\d+)，本次新增 (\d+)$"
)
_BBS_MANUAL_DONE_RE = re.compile(r"^今日任务已完成，今日已得 (\d+)，当前总计 (\d+)$")
_BBS_MANUAL_SKIP_RE = re.compile(r"^(社区签到|看帖任务|点赞任务|分享任务)(未开启|已完成)，跳过$")
_CLOUD_GAIN_RE = re.compile(r"^签到成功，获得 (\d+) 分钟免费时长$")
_PLAN_COUNT_RE = re.compile(r"×\s*(\d+)")

_CLOUD_STAGE_ERROR_PREFIX = "云游戏失败项：云游戏签到执行异常"
_GAME_STAGE_ERROR_PREFIX = "游戏社区失败项：游戏社区签到执行异常"
_BBS_STAGE_ERROR_PREFIX = "米游币失败项：米游币任务执行异常"
_BBS_EARLY_LIMIT_MSG = "智能模式：今日米游币已达上限，无需执行任务"
_BBS_EARLY_NO_TASK_MSG = "智能模式：没有待执行的已支持任务"
_CLOUD_SKIP_MESSAGES = (
    "云游戏总开关已开启，但未选择具体云游戏，已跳过",
    "本账号未勾选需要签到的云游戏，已跳过",
    "本账号勾选的云游戏未在任务配置中启用，已跳过",
)


def daily_status_path(config_path: str | pathlib.Path, config: Mapping[str, Any]) -> pathlib.Path:
    """``data/daily-status.json`` 的绝对/相对路径（跟随 storage.data_dir）。"""

    storage = config.get("storage") if isinstance(config, Mapping) else None
    storage = storage if isinstance(storage, dict) else {}
    data_dir = resolve_storage_path(config_path, str(storage.get("data_dir") or "data"))
    return data_dir / DAILY_STATUS_FILENAME


def _today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _time_text() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _one_line(value: Any, limit: int = MAX_NOTE_CHARS) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) > limit:
        return text[: max(limit - 1, 0)] + "…"
    return text


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _aggregate_statuses(statuses: list[str]) -> str:
    """把一组子状态聚合成 done / partial / failed / verify / skipped / not_run。"""

    if not statuses:
        return "not_run"
    success = sum(1 for s in statuses if s in ("done", "already"))
    failed = sum(1 for s in statuses if s == "failed")
    verify = sum(1 for s in statuses if s == "verify")
    skipped = sum(1 for s in statuses if s == "skipped")
    pending = sum(1 for s in statuses if s in ("not_run", "", None))
    if success:
        return "partial" if (failed or verify or pending) else "done"
    if verify and failed:
        return "partial"
    if verify:
        return "verify"
    if failed:
        return "failed"
    if pending and not skipped:
        return "not_run"
    if skipped:
        return "skipped"
    return "not_run"


def _new_run(config: Mapping[str, Any], today: str, now_time: str) -> dict[str, Any]:
    """由配置快照构造一次运行的内部解析状态（不保留整份配置/凭据）。"""

    cfg = config if isinstance(config, Mapping) else {}
    features = cfg.get("features") if isinstance(cfg.get("features"), dict) else {}
    games_cfg = cfg.get("games") if isinstance(cfg.get("games"), dict) else {}
    cloud_cfg = cfg.get("cloud_games") if isinstance(cfg.get("cloud_games"), dict) else {}
    bbs_cfg = cfg.get("bbs") if isinstance(cfg.get("bbs"), dict) else {}

    game_enabled: list[str] = []
    for key in games_cfg.get("enabled") or []:
        key = str(key or "").strip()
        if key in c.GAMES and key not in game_enabled:
            game_enabled.append(key)
    cloud_enabled: list[str] = []
    for key in cloud_cfg.get("enabled") or []:
        key = str(key or "").strip()
        if key in c.CLOUD_GAMES and key not in cloud_enabled:
            cloud_enabled.append(key)
    forum_ids: list[int] = []
    for item in bbs_cfg.get("forums") or []:
        try:
            forum_id = int(item)
        except (TypeError, ValueError):
            continue
        if forum_id in c.BBS_FORUMS and forum_id not in forum_ids:
            forum_ids.append(forum_id)

    return {
        "date": today,
        "updated_at": now_time,
        "configured": {
            "game": bool(features.get("game_checkin", True)),
            "cloud": bool(features.get("cloud_game_checkin", False)),
            "bbs": bool(features.get("bbs_tasks", False)),
        },
        "current_account": "",
        "current_game": "",
        "game": {
            "ran": False,
            "order": game_enabled,
            "items": {},  # 插入顺序即展示顺序
            "notes": {},
            "failed_games": {},
            "stage_errors": [],
        },
        "cloud": {
            "ran": False,
            "order": cloud_enabled,
            "outcomes": {key: [] for key in cloud_enabled},
            "stage_errors": [],
        },
        "bbs": {
            "ran": False,
            "smart": bool(bbs_cfg.get("smart_mode", True)),
            "configured_forums": forum_ids,
            "forums": {str(fid): {"status": "not_run", "note": ""} for fid in forum_ids},
            "counts": {"read": 0, "like": 0, "share": 0},
            "counts_from_summary": False,
            "failures": [],
            "failures_from_summary": False,
            "direct_failures": [],
            "stats": {
                "received": 0,
                "can_get": 0,
                "possible": 0,
                "total": 0,
                "progress_seen": False,
                "final_seen": False,
            },
            "smart_plan_seen": False,
            "smart_planned": {},
            "smart_no_plan": False,
            "manual_done_all": False,
            "skipped_keys": {},
            "item_events": {key: {"failed": False, "verify": False} for key, _name in BBS_ITEM_NAMES},
            "state_failed": False,
            "stage_errors": [],
        },
    }


def _build_empty(config: Mapping[str, Any], today: str) -> dict[str, Any]:
    run = _new_run(config, today, "")
    snap = _finalize(run, running=False)
    snap["ran"] = False
    snap["updated_at"] = ""
    return snap


# ---------------------------------------------------------------------------
# 状态聚合
# ---------------------------------------------------------------------------
def _finalize_game(run: Mapping[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    state = run["game"]
    games: list[dict[str, Any]] = []
    for key in state["order"]:
        game = c.GAMES[key]
        items = [
            {
                "account": str(item.get("account") or ""),
                "role": str(item.get("role") or ""),
                "status": str(item.get("status") or "not_run"),
                "reward": str(item.get("reward") or ""),
                "note": str(item.get("note") or ""),
            }
            for item in state["items"].values()
            if item.get("game") == key
        ]
        statuses = [item["status"] for item in items]
        success = sum(1 for s in statuses if s in ("done", "already"))
        failed = sum(1 for s in statuses if s == "failed")
        verify = sum(1 for s in statuses if s == "verify")
        skipped = sum(1 for s in statuses if s == "skipped")
        stage_fail = len(state["stage_errors"])
        game_fail = 1 if state["failed_games"].get(key) else 0
        hard_fail = failed + stage_fail + game_fail

        if success:
            status = "partial" if (hard_fail or verify) else "done"
        elif verify and not hard_fail:
            status = "verify"
        elif verify and hard_fail:
            status = "partial"
        elif hard_fail:
            status = "failed"
        elif skipped:
            status = "skipped"
        elif state["notes"].get(key):
            status = "skipped"
        else:
            status = "skipped" if state["ran"] else "not_run"

        note_parts: list[str] = []
        if state["failed_games"].get(key):
            note_parts.append(str(state["failed_games"][key]))
        if state["notes"].get(key):
            note_parts.append(str(state["notes"][key]))
        # 角色级失败/验证原因也汇总到游戏说明里（前端可按需展示；没有也能从 items 看到）
        for item in items:
            if item["note"] and item["status"] in ("failed", "verify"):
                note_parts.append(item["note"])
        if state["stage_errors"]:
            note_parts.extend(str(item) for item in state["stage_errors"])
        games.append(
            {
                "key": key,
                "name": str(game["name"]),
                "status": status,
                "items": items,
                "note": _one_line("；".join(_unique(note_parts))),
            }
        )
    return bool(state["ran"]), games


def _finalize_cloud(run: Mapping[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    state = run["cloud"]
    games: list[dict[str, Any]] = []
    for key in state["order"]:
        game = c.CLOUD_GAMES[key]
        outcomes = state["outcomes"].get(key, [])
        done_notes = _unique([str(o.get("note") or "") for o in outcomes if o.get("status") == "done"])
        failed_notes = _unique([str(o.get("note") or "") for o in outcomes if o.get("status") == "failed"])
        skipped_notes = _unique([str(o.get("note") or "") for o in outcomes if o.get("status") == "skipped"])
        done_count = sum(1 for o in outcomes if o.get("status") == "done")
        failed_count = sum(1 for o in outcomes if o.get("status") == "failed")
        stage_errors = [str(item) for item in state["stage_errors"]]

        if done_count:
            status = "done"
            parts = list(done_notes)
            if failed_count:
                parts.append(f"{failed_count} 个账号失败")
            parts.extend(stage_errors)
            note = "；".join(_unique(parts))
        elif failed_count or stage_errors:
            status = "failed"
            note = "；".join(_unique(failed_notes + stage_errors))
        elif skipped_notes:
            status = "skipped"
            note = "；".join(skipped_notes)
        else:
            status = "skipped" if state["ran"] else "not_run"
            note = ""
        games.append(
            {
                "key": key,
                "name": str(game["name"]),
                "status": status,
                "note": _one_line(note),
            }
        )
    return bool(state["ran"]), games


def _finalize_bbs(run: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
    st = run["bbs"]
    smart = bool(st["smart"])
    stats = st["stats"]
    counts = {key: _safe_int(st["counts"].get(key)) for key in _INTERACTION_KEYS}
    raw_failures = st["failures"] if st["failures_from_summary"] else st["direct_failures"]
    failures = [_one_line(item, MAX_FAILURE_CHARS) for item in raw_failures if str(item or "").strip()][:MAX_FAILURES]

    forums: list[dict[str, Any]] = []
    for forum_id in st["configured_forums"]:
        rec = st["forums"].get(str(forum_id)) or {"status": "not_run", "note": ""}
        forums.append(
            {
                "id": str(forum_id),
                "name": str(c.BBS_FORUMS[forum_id]["name"]),
                "status": str(rec.get("status") or "not_run"),
                "note": _one_line(rec.get("note") or ""),
            }
        )

    events = st["item_events"]
    planned = st["smart_planned"]
    plan_seen = bool(st["smart_plan_seen"])
    no_plan = bool(st["smart_no_plan"])
    state_failed = bool(st["state_failed"])

    def _interaction_status(key: str) -> str:
        if not st["ran"]:
            return "not_run"
        success = counts.get(key, 0)
        failed = bool(events[key]["failed"])
        verify = bool(events[key]["verify"])
        skipped = key in st["skipped_keys"]
        if not smart and st["manual_done_all"] and success == 0 and not failed and not verify:
            skipped = True
        if smart and key not in planned and success == 0 and not failed and not verify:
            skipped = True
        if success > 0:
            if failed or verify:
                return "partial"
            target = _safe_int(planned.get(key), 0)
            if target and success < target:
                return "partial"
            return "done"
        if verify and failed:
            return "partial"
        if verify:
            return "verify"
        if failed:
            return "failed"
        if state_failed:
            return "failed"
        if skipped:
            return "skipped"
        if smart and key in planned:
            return "failed"  # 安排了但没有任何成功/失败记录
        if smart and (plan_seen or no_plan):
            return "skipped"
        return "not_run"

    def _checkin_status() -> str:
        if not st["ran"]:
            return "not_run"
        checkin_failed = bool(events["checkin"]["failed"])
        checkin_verify = bool(events["checkin"]["verify"])
        checkin_skipped = "checkin" in st["skipped_keys"]
        base = _aggregate_statuses([forum["status"] for forum in forums])
        if base in ("done", "partial", "failed", "verify"):
            status = base
            if checkin_failed and status == "done":
                status = "partial"
            if checkin_verify and status == "done":
                status = "partial"
            return status
        if checkin_failed or checkin_verify:
            if checkin_failed and checkin_verify:
                return "partial"
            return "verify" if checkin_verify else "failed"
        if state_failed:
            return "failed"
        if checkin_skipped:
            return "skipped"
        if smart:
            if "checkin" not in planned:
                return "skipped"
            if plan_seen:
                return "failed"
            if no_plan:
                return "skipped"
            return "not_run"
        if st["manual_done_all"]:
            return "skipped"
        return "not_run"

    items: list[dict[str, Any]] = []
    for key, name in BBS_ITEM_NAMES:
        status = _checkin_status() if key == "checkin" else _interaction_status(key)
        items.append({"key": key, "name": name, "status": status})
    # 整项社区签到都跳过（今日已完成/未开启/智能模式未安排）时，版块也显示为 skipped 而不是 not_run
    if items[0]["status"] == "skipped":
        for forum in forums:
            if forum["status"] == "not_run":
                forum["status"] = "skipped"

    return bool(st["ran"]), {
        "received": _safe_int(stats.get("received")),
        "can_get": _safe_int(stats.get("can_get")),
        "possible": _safe_int(stats.get("possible")),
        "total": _safe_int(stats.get("total")),
        "forums": forums,
        "items": items,
        "counts": counts,
        "failures": failures,
    }


def _finalize(run: Mapping[str, Any], *, running: bool) -> dict[str, Any]:
    cfg = run["configured"]
    game_ran, games = _finalize_game(run)
    cloud_ran, cloud_games = _finalize_cloud(run)
    bbs_ran, bbs_public = _finalize_bbs(run)
    return {
        "date": str(run["date"]),
        "ran": True,
        "running": bool(running),
        "updated_at": str(run.get("updated_at") or ""),
        "game": {"configured": bool(cfg["game"]), "ran": bool(game_ran), "games": games},
        "cloud": {"configured": bool(cfg["cloud"]), "ran": bool(cloud_ran), "games": cloud_games},
        "bbs": {
            "configured": bool(cfg["bbs"]),
            "ran": bool(bbs_ran),
            **bbs_public,
        },
    }


# ---------------------------------------------------------------------------
# 解析器：只读消费 run_tasks 的消息流
# ---------------------------------------------------------------------------
def _consume_account(run: dict[str, Any], text: str) -> bool:
    match = _ACCOUNT_RE.match(text)
    if not match:
        return False
    account = match.group(1).strip()
    if not account:
        return False
    run["current_account"] = account
    return True


def _role_item(run: dict[str, Any], text: str) -> bool:
    """解析游戏角色级消息，返回是否识别。"""

    match = _ROLE_RE.match(text)
    if not match:
        return False
    rest = match.group("rest").strip()
    status = ""
    reward = ""
    note = ""
    if rest.startswith("今日已签到，奖励 "):
        status, reward = "already", rest[len("今日已签到，奖励 "):].strip()
    elif rest.startswith("签到成功，奖励 "):
        status, reward = "done", rest[len("签到成功，奖励 "):].strip()
    elif rest.startswith("触发人机验证"):
        status, note = "verify", rest
    elif rest.startswith("签到失败: "):
        status, note = "failed", rest[len("签到失败: "):].strip()
    elif rest.startswith("首次绑定，请先手动签到一次"):
        status, note = "skipped", "首次绑定，请先手动签到一次"
    elif rest.startswith("在黑名单中，跳过"):
        status, note = "skipped", "在黑名单中，跳过"
    else:
        return False
    role = f"{match.group('nick')}({match.group('uid')})"
    account = str(run.get("current_account") or "未命名账号")
    game_key = str(run.get("current_game") or "")
    key = f"{game_key}\x00{account}\x00{role}"
    run["game"]["items"][key] = {
        "account": account,
        "role": role,
        "status": status,
        "reward": _one_line(reward, 120),
        "note": _one_line(note, 200),
        "game": game_key,
    }
    return True


def _consume_game(run: dict[str, Any], text: str) -> bool:
    state = run["game"]
    changed = False
    if not state["ran"]:
        state["ran"] = True
        changed = True

    match = _GAME_MARKER_RE.match(text)
    if match:
        key = _GAME_KEY_BY_NAME.get(match.group(1).strip())
        if key:
            run["current_game"] = key
            return True
        return changed

    if text.startswith(_GAME_STAGE_ERROR_PREFIX):
        state["stage_errors"].append(text)
        return True

    match = _GAME_FAIL_RE.match(text)
    if match:
        key = _GAME_KEY_BY_NAME.get(match.group(1))
        if key:
            state["failed_games"][key] = match.group(2).strip()
            return True

    if text == "未找到绑定角色":
        key = str(run.get("current_game") or "")
        if key:
            state["notes"][key] = "未找到绑定角色"
            return True
        return changed

    if _role_item(run, text):
        return True

    # 汇总/进度类消息不参与细项解析
    return changed


def _cloud_outcome(run: dict[str, Any], key: str, status: str, note: str) -> None:
    outcomes = run["cloud"]["outcomes"].setdefault(key, [])
    outcomes.append(
        {
            "account": str(run.get("current_account") or ""),
            "status": status,
            "note": _one_line(note, 200),
        }
    )


def _consume_cloud(run: dict[str, Any], text: str) -> bool:
    state = run["cloud"]
    changed = False
    if not state["ran"]:
        state["ran"] = True
        changed = True

    if text == "== 云游戏签到 ==":
        return True
    if text.startswith(_CLOUD_STAGE_ERROR_PREFIX):
        state["stage_errors"].append(text)
        return True
    if text in _CLOUD_SKIP_MESSAGES:
        for key in state["order"]:
            _cloud_outcome(run, key, "skipped", text)
        return True
    if text.startswith("云游戏签到汇总") or text.startswith("云游戏成功项") or text.startswith("云游戏失败项"):
        return changed

    for name, key in _CLOUD_KEY_BY_NAME.items():
        if not text.startswith(name + " "):
            continue
        rest = text[len(name) + 1:].strip()
        if rest == f"正在进行{name}签到":
            return changed
        if rest.startswith("签到成功，获得 "):
            match = _CLOUD_GAIN_RE.match(rest)
            if match:
                _cloud_outcome(run, key, "done", f"获得 {match.group(1)} 分钟")
                return True
            _cloud_outcome(run, key, "done", rest)
            return True
        if rest == "今日已签到或免费时长已达上限":
            _cloud_outcome(run, key, "done", rest)
            return True
        if rest.startswith("签到失败: "):
            _cloud_outcome(run, key, "failed", rest[len("签到失败: "):].strip())
            return True
        if rest == "已通过米游社登录自动获取新凭证":
            return changed
        if rest.endswith("，正在通过米游社登录自动换取云游戏凭证"):
            return changed
        if rest.startswith("当前免费时长 "):
            return changed
        # 其余 "{name} {reason}" 形态（如 未收到有效时长数据 / 时长复查失败）按失败记录
        _cloud_outcome(run, key, "failed", rest)
        return True
    return changed


def _bbs_mark_failure(run: dict[str, Any], entry: str, *, from_summary: bool) -> None:
    """把一条失败项映射到版块 / 任务项状态；未知项只记录到 failures。"""

    st = run["bbs"]
    text = str(entry or "").strip()
    if not text:
        return
    verify = ("触发人机验证" in text) or ("触发验证码" in text)
    events = st["item_events"]
    if text.startswith("看帖"):
        events["read"]["verify" if verify else "failed"] = True
    elif text.startswith("点赞"):
        events["like"]["verify" if verify else "failed"] = True
    elif text.startswith("分享"):
        events["share"]["verify" if verify else "failed"] = True
    elif "社区签到" in text:
        for forum_id in st["configured_forums"]:
            name = str(c.BBS_FORUMS[forum_id]["name"])
            if not text.startswith(name + "社区签到"):
                continue
            rec = st["forums"].get(str(forum_id))
            if rec is None:
                continue
            if rec.get("status") in ("done", "already"):
                break
            rec["status"] = "verify" if verify else "failed"
            reason = text[len(name + "社区签到"):].strip()
            rec["note"] = _one_line("触发人机验证，未完成或已取消" if verify else (reason or "签到失败"), 200)
            break
    elif "未选择有效版块" in text:
        events["checkin"]["failed"] = True
    elif text.startswith("看帖任务可用帖子不足"):
        events["read"]["failed"] = True
    elif text.startswith("获取帖子列表失败"):
        for key in _INTERACTION_KEYS:
            events[key]["failed"] = True
    # 其它失败项只进入 failures 列表
    if not from_summary:
        st["direct_failures"].append(text)


def _consume_bbs(run: dict[str, Any], text: str) -> bool:
    st = run["bbs"]
    changed = False
    if not st["ran"]:
        st["ran"] = True
        changed = True

    if text == "== 米游币社区任务 ==":
        return True
    if text.startswith(_BBS_STAGE_ERROR_PREFIX):
        st["stage_errors"].append(text)
        st["state_failed"] = True
        st["direct_failures"].append(text)
        return True

    match = _BBS_PROGRESS_RE.match(text)
    if match:
        stats = st["stats"]
        stats["received"] = int(match.group(1))
        stats["can_get"] = int(match.group(2))
        stats["possible"] = int(match.group(3))
        stats["progress_seen"] = True
        return True

    match = _BBS_FINAL_RE.match(text)
    if match:
        stats = st["stats"]
        received, can_get, total = int(match.group(1)), int(match.group(2)), int(match.group(3))
        stats["received"] = received
        stats["can_get"] = can_get
        stats["total"] = total
        stats["possible"] = max(_safe_int(stats.get("possible")), received + can_get)
        stats["final_seen"] = True
        return True

    match = _BBS_SUMMARY_RE.match(text)
    if match:
        stats = st["stats"]
        possible = int(match.group(4))
        received = int(match.group(5))
        stats["possible"] = max(_safe_int(stats.get("possible")), possible)
        stats["received"] = received
        if not stats.get("final_seen"):
            stats["can_get"] = max(_safe_int(stats.get("possible")) - received, 0)
        return True

    match = _BBS_MANUAL_DONE_RE.match(text)
    if match:
        stats = st["stats"]
        stats["received"] = max(_safe_int(stats.get("received")), int(match.group(1)))
        stats["total"] = int(match.group(2))
        st["manual_done_all"] = True
        return True

    match = _BBS_MANUAL_SKIP_RE.match(text)
    if match:
        key = _BBS_TASK_NAME_TO_KEY.get(match.group(1))
        if key:
            st["skipped_keys"][key] = text
            return True

    if text in (_BBS_EARLY_LIMIT_MSG, _BBS_EARLY_NO_TASK_MSG):
        st["smart_no_plan"] = True
        return True

    if text.startswith("智能模式：社区签到后"):
        # 签到后复查发现无需看帖/点赞/分享
        for key, label in (("read", "看帖"), ("like", "点赞"), ("share", "分享")):
            if label in text:
                st["skipped_keys"][key] = text
        return True

    if text.startswith("智能模式本次执行任务："):
        st["smart_plan_seen"] = True
        detail = text[len("智能模式本次执行任务："):]
        for part in detail.split("、"):
            part = part.strip()
            if not part:
                continue
            count_match = _PLAN_COUNT_RE.search(part)
            count = int(count_match.group(1)) if count_match else 1
            if "社区签到" in part:
                st["smart_planned"]["checkin"] = max(_safe_int(st["smart_planned"].get("checkin")), 1)
            elif "看帖" in part:
                st["smart_planned"]["read"] = max(_safe_int(st["smart_planned"].get("read")), max(count, 1))
            elif "点赞" in part:
                st["smart_planned"]["like"] = max(_safe_int(st["smart_planned"].get("like")), max(count, 1))
            elif "分享" in part:
                st["smart_planned"]["share"] = max(_safe_int(st["smart_planned"].get("share")), max(count, 1))
        return True

    if text.startswith("米游币成功项："):
        entries = [item.strip() for item in text[len("米游币成功项："):].split("; ") if item.strip()]
        counts = {"read": 0, "like": 0, "share": 0}
        for entry in entries:
            if entry.startswith("看帖 "):
                counts["read"] += 1
            elif entry.startswith("点赞 "):
                counts["like"] += 1
            elif entry.startswith("分享 "):
                counts["share"] += 1
            elif entry.endswith("社区签到"):
                forum_name = entry[: -len("社区签到")]
                forum_id = _FORUM_NAME_TO_ID.get(forum_name)
                if forum_id is not None and str(forum_id) in st["forums"]:
                    rec = st["forums"][str(forum_id)]
                    if rec.get("status") in ("not_run", "skipped"):
                        rec["status"] = "done"
        st["counts"] = counts
        st["counts_from_summary"] = True
        return True

    if text.startswith("米游币失败项："):
        entries = [item.strip() for item in text[len("米游币失败项："):].split("; ") if item.strip()]
        st["failures"] = entries
        st["failures_from_summary"] = True
        for entry in entries:
            _bbs_mark_failure(run, entry, from_summary=True)
        return True

    # 版块签到：正在进行 / 成功 / 已签到 / 失败 / 验证
    match = _FORUM_START_RE.match(text)
    if match:
        name = match.group(1).strip()
        if name in _FORUM_NAME_TO_ID:
            return changed
        return changed

    match = _FORUM_SIGN_RE.match(text)
    if match:
        forum_name = match.group("forum").strip()
        forum_id = _FORUM_NAME_TO_ID.get(forum_name)
        if forum_id is not None and str(forum_id) in st["forums"]:
            rec = st["forums"][str(forum_id)]
            rest = match.group("rest").strip()
            if rest == "成功":
                rec["status"], rec["note"] = "done", ""
                return True
            if rest.startswith("成功") and "今日已签到" in rest:
                rec["status"], rec["note"] = "already", ""
                return True
            if rest.startswith("失败: "):
                reason = rest[len("失败: "):].strip()
                rec["status"], rec["note"] = "failed", _one_line(reason or "签到失败", 200)
                st["direct_failures"].append(text)
                return True
            if "触发人机验证" in rest or "触发验证码" in rest:
                rec["status"], rec["note"] = "verify", "触发人机验证，未完成或已取消"
                st["direct_failures"].append(text)
                return True
            return changed

    # 帖子列表、阅读、点赞、分享
    # 看帖/点赞/分享触发 1034 后人工验证未完成：Verifier 返回原 1034，BbsTasks 用 _captcha_failure 文案记失败
    for prefix, key in (("看帖 ", "read"), ("点赞 ", "like"), ("分享 ", "share")):
        if text.startswith(prefix) and ("触发人机验证" in text or "触发验证码" in text):
            st["item_events"][key]["verify"] = True
            st["direct_failures"].append(text)
            return True
    if text.startswith("阅读成功: "):
        st["counts"]["read"] = _safe_int(st["counts"].get("read")) + 1
        return True
    if text.startswith("点赞成功: "):
        st["counts"]["like"] = _safe_int(st["counts"].get("like")) + 1
        return True
    if text.startswith("分享成功: "):
        st["counts"]["share"] = _safe_int(st["counts"].get("share")) + 1
        return True
    if text.startswith("阅读失败: "):
        st["item_events"]["read"]["verify" if "触发人机验证" in text or "触发验证码" in text else "failed"] = True
        st["direct_failures"].append(text)
        return True
    if text.startswith("点赞失败: "):
        st["item_events"]["like"]["verify" if "触发人机验证" in text or "触发验证码" in text else "failed"] = True
        st["direct_failures"].append(text)
        return True
    if text.startswith("分享失败: "):
        st["item_events"]["share"]["verify" if "触发人机验证" in text or "触发验证码" in text else "failed"] = True
        st["direct_failures"].append(text)
        return True
    if text.startswith("未选择有效版块"):
        st["item_events"]["checkin"]["failed"] = True
        st["direct_failures"].append("未选择有效版块")
        return True
    if text.startswith("获取帖子列表失败"):
        for key in _INTERACTION_KEYS:
            st["item_events"][key]["failed"] = True
        st["direct_failures"].append(text)
        return True
    if text == "任务状态获取失败，请检查 cookie/stoken":
        st["state_failed"] = True
        st["direct_failures"].append(text)
        return True

    return changed


# ---------------------------------------------------------------------------
# 持久化 + 对外入口
# ---------------------------------------------------------------------------
def _merge_loaded(template: Any, data: Any) -> Any:
    """用模板补齐/校验已加载文件：只接受与模板同类型的值，坏字段回退默认值。"""

    if isinstance(template, dict):
        if not isinstance(data, dict):
            return template
        merged: dict[str, Any] = {}
        for key, default in template.items():
            merged[key] = _merge_loaded(default, data[key]) if key in data else default
        return merged
    if isinstance(template, list):
        if not isinstance(data, list):
            return template
        return [item for item in data if isinstance(item, dict)]
    if isinstance(template, bool):
        return data if isinstance(data, bool) else template
    if isinstance(template, int):
        return data if isinstance(data, int) and not isinstance(data, bool) else template
    if isinstance(template, str):
        return data if isinstance(data, str) else template
    return template


class DailyStatus:
    """WebApp 持有的「今日任务」状态：解析消息、聚合、原子持久化、重启读回。"""

    def __init__(
        self,
        path: str | pathlib.Path,
        config_provider: Callable[[], Mapping[str, Any]] | Mapping[str, Any] | None = None,
        *,
        today_fn: Callable[[], str] | None = None,
        time_fn: Callable[[], str] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.path = pathlib.Path(path)
        # 方便测试/外部调用：既可以传返回配置的 callable，也可以直接传一份配置 dict
        if isinstance(config_provider, Mapping):
            static_config = copy.deepcopy(dict(config_provider))
            self._config_provider: Callable[[], Mapping[str, Any]] = lambda: static_config
        else:
            self._config_provider = config_provider or (lambda: {})
        self._today_text = today_fn or _today_text
        self._time_text = time_fn or _time_text
        self._on_error = on_error
        self._error_reported = False
        self._lock = threading.RLock()
        self._run: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._load()

    # ---- 配置 / 错误上报 ----------------------------------------------
    def _config_now(self) -> Mapping[str, Any]:
        try:
            config = self._config_provider()
        except Exception:  # noqa: BLE001
            return {}
        return config if isinstance(config, Mapping) else {}

    def _report_error(self, message: str) -> None:
        if self._error_reported:
            return
        self._error_reported = True
        if self._on_error is None:
            return
        try:
            self._on_error(message)
        except Exception:  # noqa: BLE001
            pass

    # ---- 读写盘 --------------------------------------------------------
    def _load(self) -> None:
        today = self._today_text()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            self._report_error("今日任务状态文件损坏，已忽略并回退为空状态")
            return
        if not isinstance(data, dict) or data.get("date") != today:
            # 不是今天的记录（昨天/未来/异常）→ 今日按未运行处理，不沿用旧结果
            return
        if not isinstance(data.get("ran"), bool) or not all(isinstance(data.get(key), dict) for key in ("game", "cloud", "bbs")):
            self._report_error("今日任务状态文件格式异常，已忽略并回退为空状态")
            return
        template = _build_empty(self._config_now(), today)
        merged = _merge_loaded(template, data)
        merged["date"] = today
        merged["running"] = False  # 进程已重启：上次没收尾的 running 一律视为结束
        self._snapshot = merged

    def _save(self, snapshot: Mapping[str, Any]) -> None:
        tmp_path = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tmp_path.open("w", encoding="utf-8", newline="\n") as file:
                json.dump(snapshot, file, ensure_ascii=False, indent=2)
                file.write("\n")
            os.replace(tmp_path, self.path)
        except OSError as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            self._report_error(f"今日任务状态写入失败（不影响任务执行）: {exc}")

    # ---- 运行生命周期 --------------------------------------------------
    def begin_run(self, config: Mapping[str, Any] | None = None) -> None:
        """``WebApp.run_all`` 开始时调用：重置为今日的 not_run 状态并标记 running。"""

        try:
            cfg = config if isinstance(config, Mapping) else self._config_now()
            today = self._today_text()
            with self._lock:
                self._run = _new_run(cfg, today, self._time_text())
                snap = _finalize(self._run, running=True)
                self._snapshot = snap
                self._save(snap)
        except Exception as exc:  # noqa: BLE001 - 状态模块失败不能影响任务
            self._report_error(f"今日任务状态初始化失败（不影响任务执行）: {exc}")

    def on_message(self, message: Any, component: Any = "task") -> bool:
        """消费一条任务消息；返回是否识别并更新了状态。永不抛异常。"""

        text = str(message or "").strip()
        comp = str(component or "task").strip().lower()
        if not text:
            return False
        try:
            with self._lock:
                run = self._run
                if run is None:
                    return False
                changed = False
                if comp == "task":
                    changed = _consume_account(run, text)
                elif comp == "game":
                    changed = _consume_game(run, text)
                elif comp == "cloud":
                    changed = _consume_cloud(run, text)
                elif comp == "bbs":
                    changed = _consume_bbs(run, text)
                if changed:
                    run["updated_at"] = self._time_text()
                    snap = _finalize(run, running=True)
                    self._snapshot = snap
                    self._save(snap)
                return bool(changed)
        except Exception as exc:  # noqa: BLE001 - 解析单条消息失败只忽略该消息
            self._report_error(f"今日任务状态解析消息失败（已忽略该条）: {exc}")
            return False

    def finish_run(self) -> None:
        """``WebApp.run_all`` 的 finally 中调用：标记 running=False 并落盘最终结果。"""

        try:
            with self._lock:
                run = self._run
                self._run = None
                if run is None:
                    return
                run["updated_at"] = self._time_text()
                snap = _finalize(run, running=False)
                self._snapshot = snap
                self._save(snap)
        except Exception as exc:  # noqa: BLE001
            self._report_error(f"今日任务状态收尾失败（不影响任务执行）: {exc}")

    def snapshot(self) -> dict[str, Any]:
        """返回当前 ``daily_tasks`` 结构（总是完整、可 JSON 序列化）。"""

        today = self._today_text()
        with self._lock:
            if self._run is not None:
                return copy.deepcopy(_finalize(self._run, running=True))
            snap = self._snapshot
            if isinstance(snap, dict) and snap.get("date") == today:
                return copy.deepcopy(snap)
        # 跨天 / 无文件 / 旧文件：按当前配置给出今日未运行结构（不落盘，等下次运行覆盖）
        return _build_empty(self._config_now(), today)
