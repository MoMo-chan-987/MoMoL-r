# -*- coding: utf-8 -*-
"""配置加载与保存。"""

from __future__ import annotations

import copy
import pathlib
import re
import uuid
from typing import Any

import yaml

from .. import constants as c
from .desktop import CLOSE_BEHAVIOR_DEFAULT, CLOSE_BEHAVIOR_VALUES, POST_LAUNCH_BEHAVIOR_DEFAULT, POST_LAUNCH_BEHAVIOR_VALUES
from .device import normalize_device

SENSITIVE_ACCOUNT_FIELDS = ("cookie", "stuid", "stoken", "mid")
SUPPORTED_CLOUD_GAME_KEYS = ("genshin", "zzz")
SUPPORTED_GAME_KEYS = c.SUPPORTED_GAME_KEYS

DEFAULT_CONFIG: dict[str, Any] = {
    "enable": True,
    "accounts": [],
    "storage": {
        "data_dir": "data",
        "credentials_file": "credentials.yaml",
        "log_dir": "logs",
        "log_file": "momolauncher.log",
    },
    # 设备档案由 core.device 维护：id 本地生成，fp 向服务器申请或导入，其余字段来自机型预设或导入
    "device": {"id": "", "fp": "", "name": "", "model": ""},
    "features": {"game_checkin": True, "cloud_game_checkin": False, "bbs_tasks": False},
    "schedule": {"enable": False, "time": "09:00", "jitter_minutes": 45, "run_on_start": False},
    "games": {
        "enabled": ["genshin", "zzz", "planet"],
        "black_list": {"genshin": [], "zzz": [], "planet": []},
    },
    "cloud_games": {
        "enabled": ["genshin", "zzz"],
    },
    "bbs": {
        "smart_mode": True,
        "forums": [5, 2],
        "checkin": True,
        "read": False,
        "like": False,
        "share": False,
        "cancel_like": True,
        "post_limit": 5,
        "delay_seconds": [1, 3],
    },
    "shop_exchange": {
        "enable": True,
        "retry_seconds": 20,
        "retry_interval": 0.4,
        "plans": [],
    },
    # 桌面版设置：只通过 /api/desktop/settings 修改；关闭行为、安装版开机自启、原神游戏路径
    "desktop": {
        "close_behavior": CLOSE_BEHAVIOR_DEFAULT,
        "post_launch_behavior": POST_LAUNCH_BEHAVIOR_DEFAULT,
        "autostart": False,
        "game_path": "",
        "launch_backend": "exh",
        "gfu_fps": 120,
    },
    # 官方内容（仅原神）：只通过 /api/official/settings 修改；普通配置保存一律沿用服务端当前值
    "official": {"enabled": True, "background": "auto"},
    "update": {
        "check_on_start": True,
        "check_interval_hours": 6,
    },
}


def load_config(path: str | pathlib.Path) -> dict[str, Any]:
    config_path = pathlib.Path(path)
    if not config_path.exists():
        config = copy.deepcopy(DEFAULT_CONFIG)
        normalize_config(config)
        return config
    with config_path.open("r", encoding="utf-8") as file:
        loaded = yaml.safe_load(file) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"配置文件格式错误: {config_path}")
    config = merge_dict(copy.deepcopy(DEFAULT_CONFIG), loaded)
    raw_accounts = config.get("accounts")
    if isinstance(raw_accounts, dict):
        raw_accounts = [raw_accounts]
    legacy_missing_cloud_enabled = {
        index
        for index, acc in enumerate(raw_accounts if isinstance(raw_accounts, list) else [])
        if isinstance(acc, dict) and not (isinstance(acc.get("cloud_games"), dict) and "enabled" in acc["cloud_games"])
    }
    normalize_config(config)
    merge_credentials(
        config,
        load_credentials(config_path, config),
        legacy_missing_cloud_enabled=legacy_missing_cloud_enabled,
    )
    normalize_config(config)
    bind_shop_plan_accounts(config)
    return config


def save_config(path: str | pathlib.Path, config: dict[str, Any]) -> None:
    normalize_config(config)
    config_path = pathlib.Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    save_credentials(credentials_path(config_path, config), config)
    public_config = strip_credentials(config)
    with config_path.open("w", encoding="utf-8", newline="\n") as file:
        yaml.safe_dump(public_config, file, allow_unicode=True, sort_keys=False)


def create_config(path: str | pathlib.Path, force: bool = False) -> pathlib.Path:
    config_path = pathlib.Path(path)
    if config_path.exists() and not force:
        raise FileExistsError(f"配置已存在: {config_path}")
    config = copy.deepcopy(DEFAULT_CONFIG)
    save_config(config_path, config)
    return config_path


def merge_dict(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge_dict(base[key], value)
        else:
            base[key] = value
    return base


def normalize_config(config: dict[str, Any]) -> None:
    storage = config.setdefault("storage", {})
    storage.setdefault("data_dir", "data")
    storage.setdefault("credentials_file", "credentials.yaml")
    storage.setdefault("log_dir", "logs")
    storage.setdefault("log_file", "momolauncher.log")
    cloud_games = config.setdefault("cloud_games", {})
    if not isinstance(cloud_games, dict):
        cloud_games = {}
        config["cloud_games"] = cloud_games
    cloud_games["enabled"] = normalize_cloud_game_enabled(cloud_games.get("enabled", SUPPORTED_CLOUD_GAME_KEYS))
    desktop = config.get("desktop")
    if not isinstance(desktop, dict):
        desktop = {}
    close_behavior = str(desktop.get("close_behavior") or "").strip()
    launch_backend = str(desktop.get("launch_backend") or "").strip().lower()
    if launch_backend not in ("exh", "gfu"):
        launch_backend = "exh"
    try:
        raw_gfu_fps = desktop.get("gfu_fps", 120)
        gfu_fps = int(raw_gfu_fps)
        if isinstance(raw_gfu_fps, bool) or gfu_fps < 1 or gfu_fps > 1000:
            gfu_fps = 120
    except (TypeError, ValueError):
        gfu_fps = 120
    post_launch_behavior = str(desktop.get("post_launch_behavior") or "").strip()
    config["desktop"] = {
        "close_behavior": close_behavior if close_behavior in CLOSE_BEHAVIOR_VALUES else CLOSE_BEHAVIOR_DEFAULT,
        "post_launch_behavior": post_launch_behavior if post_launch_behavior in POST_LAUNCH_BEHAVIOR_VALUES else POST_LAUNCH_BEHAVIOR_DEFAULT,
        "autostart": parse_bool(desktop.get("autostart", False)),
        "game_path": str(desktop.get("game_path") or "").strip(),
        "launch_backend": launch_backend,
        "gfu_fps": gfu_fps,
    }
    normalize_official(config)
    accounts = config.setdefault("accounts", [])
    if isinstance(accounts, dict):
        config["accounts"] = [accounts]
    for index, account in enumerate(config["accounts"], start=1):
        account["name"] = str(account.get("name") or "")[:10]
        # 国际服（HoYoLAB）支持已移除：所有账号统一按国服处理，旧配置里的 region 字段直接清理
        account.pop("region", None)
        for field in SENSITIVE_ACCOUNT_FIELDS:
            account.setdefault(field, "")
        raw_cloud = account.get("cloud_games")
        if not isinstance(raw_cloud, dict):
            raw_cloud = {}
        raw_enabled = raw_cloud.get("enabled")
        account["cloud_games"] = {
            "enabled": normalize_cloud_game_enabled(raw_enabled) if isinstance(raw_enabled, (list, str)) else [],
            "tokens": normalize_cloud_game_tokens(raw_cloud.get("tokens")),
        }
    normalize_device(config)
    # 验证码识别（打码渠道）模块已整体移除：旧配置里的 captcha 字段直接丢弃
    config.pop("captcha", None)
    # 独立浏览器 Web 控制台已整体移除：旧配置里的 web 段（host/port/password）直接丢弃
    config.pop("web", None)
    # 推送功能已整体移除：旧配置里的 push 字段直接丢弃
    config.pop("push", None)
    update_cfg = config.get("update")
    if not isinstance(update_cfg, dict):
        update_cfg = {}
    # 只保留这两项；旧的镜像加速 / 更新通知等字段不再读取
    config["update"] = {
        "check_on_start": parse_bool(update_cfg.get("check_on_start", True)),
        "check_interval_hours": normalize_update_interval_hours(update_cfg.get("check_interval_hours", 6)),
    }
    normalize_games(config)
    features = config.setdefault("features", {})
    features.setdefault("game_checkin", True)
    features.setdefault("cloud_game_checkin", False)
    features.setdefault("bbs_tasks", False)
    bbs = config.get("bbs")
    if not isinstance(bbs, dict):
        bbs = {}
    bbs["smart_mode"] = parse_bool(bbs.get("smart_mode", True))
    bbs["checkin"] = parse_bool(bbs.get("checkin", True))
    raw_forums = bbs.get("forums")
    if isinstance(raw_forums, list):
        forums: list[int] = []
        for item in raw_forums:
            try:
                forum_id = int(item)
            except (TypeError, ValueError):
                continue
            # 只保留仍受支持的论坛版块（2 原神 / 5 大别野 / 8 绝区零 / 9 因缘精灵 / 10 星布谷地）
            if forum_id in c.BBS_FORUMS and forum_id not in forums:
                forums.append(forum_id)
    else:
        forums = list(DEFAULT_CONFIG["bbs"]["forums"])
    bbs["forums"] = forums
    for key in ("read", "like", "share"):
        bbs[key] = parse_bool(bbs.get(key, False))
    config["bbs"] = bbs
    normalize_shop_exchange(config)


def normalize_games(config: dict[str, Any]) -> None:
    """游戏列表只保留仍然支持的三款（原神 / 绝区零 / 星布谷地），旧配置里被移除的游戏自动过滤。"""
    raw_games = config.get("games")
    if not isinstance(raw_games, dict):
        raw_games = {}
    raw_enabled = raw_games.get("enabled")
    if isinstance(raw_enabled, (list, tuple)):
        enabled: list[str] = []
        for item in raw_enabled:
            key = str(item or "").strip()
            if key in SUPPORTED_GAME_KEYS and key not in enabled:
                enabled.append(key)
    else:
        enabled = list(DEFAULT_CONFIG["games"]["enabled"])
    raw_black = raw_games.get("black_list")
    if not isinstance(raw_black, dict):
        raw_black = {}
    black_list: dict[str, list[str]] = {}
    for key in SUPPORTED_GAME_KEYS:
        raw_items = raw_black.get(key)
        if isinstance(raw_items, (list, tuple)):
            black_list[key] = [str(item).strip() for item in raw_items if str(item).strip()]
        else:
            black_list[key] = []
    config["games"] = {"enabled": enabled, "black_list": black_list}


def normalize_shop_exchange(config: dict[str, Any]) -> None:
    shop = config.setdefault("shop_exchange", {})
    if not isinstance(shop, dict):
        shop = {}
        config["shop_exchange"] = shop
    shop.pop("push", None)
    shop["enable"] = parse_bool(shop.get("enable", True))
    try:
        shop["retry_seconds"] = max(float(shop.get("retry_seconds", 20)), 0)
    except (TypeError, ValueError):
        shop["retry_seconds"] = 20
    try:
        shop["retry_interval"] = max(float(shop.get("retry_interval", 0.4)), 0.05)
    except (TypeError, ValueError):
        shop["retry_interval"] = 0.4
    raw_plans = shop.get("plans")
    if not isinstance(raw_plans, list):
        raw_plans = []
    plans: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in raw_plans:
        if not isinstance(raw, dict):
            continue
        # 计划靠 id 认人：下标会随删除、排序变化，执行结果不能按下标写回
        plan_id = str(raw.get("id") or "").strip()
        if not plan_id or plan_id in seen_ids:
            plan_id = uuid.uuid4().hex[:12]
        seen_ids.add(plan_id)
        try:
            account_index = max(int(raw.get("account_index", 0)), 0)
        except (TypeError, ValueError):
            account_index = 0
        try:
            exchange_at = int(float(raw.get("exchange_at") or 0))
        except (TypeError, ValueError):
            exchange_at = 0
        plan = {
            "id": plan_id,
            "enable": parse_bool(raw.get("enable", True)),
            "auto": parse_bool(raw.get("auto", True)),
            "account_index": account_index,
            "account_stuid": str(raw.get("account_stuid") or "").strip(),
            "goods_id": str(raw.get("goods_id") or "").strip(),
            "goods_name": str(raw.get("goods_name") or raw.get("name") or "").strip(),
            "icon": str(raw.get("icon") or ""),
            "price": parse_int(raw.get("price"), 0),
            "stock": str(raw.get("stock") or ""),
            "type": parse_int(raw.get("type"), 0),
            "exchange_at": exchange_at,
            "game": str(raw.get("game") or ""),
            "game_biz": str(raw.get("game_biz") or ""),
            "device_fp": str(raw.get("device_fp") or ""),
            "uid": str(raw.get("uid") or "").strip(),
            "region": str(raw.get("region") or "").strip(),
            "role_name": str(raw.get("role_name") or "").strip(),
            "region_name": str(raw.get("region_name") or "").strip(),
            "address_id": str(raw.get("address_id") or "").strip(),
            "last_result": str(raw.get("last_result") or ""),
            # 最近一次兑换是否成功；None 表示还没执行过，界面靠它区分「已成功 / 失败 / 已错过」
            "last_ok": raw["last_ok"] if isinstance(raw.get("last_ok"), bool) else None,
            "last_attempt_key": str(raw.get("last_attempt_key") or ""),
            "last_run": str(raw.get("last_run") or ""),
            "auto_rolls": max(parse_int(raw.get("auto_rolls"), 0), 0),
        }
        if plan["goods_id"]:
            plans.append(plan)
    shop["plans"] = plans


OFFICIAL_BACKGROUND_AUTO = "auto"
OFFICIAL_BACKGROUND_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
OFFICIAL_BACKGROUND_ERROR = "官方背景取值无效：只能是 auto 或 1-64 位字母、数字、下划线、连字符"


def normalize_official_background(value: Any) -> str:
    """背景值规整：auto 或 1-64 位字母数字下划线连字符，其它一律回到 auto。"""
    text = str(value if value is not None else "").strip()
    if text == OFFICIAL_BACKGROUND_AUTO or OFFICIAL_BACKGROUND_PATTERN.fullmatch(text):
        return text
    return OFFICIAL_BACKGROUND_AUTO


def validate_official_background(value: Any) -> str:
    """校验 /api/official/settings 提交的 background：不合规抛 ValueError（不静默回退）。"""
    if not isinstance(value, str):
        raise ValueError(OFFICIAL_BACKGROUND_ERROR)
    text = value.strip()
    if text == OFFICIAL_BACKGROUND_AUTO or OFFICIAL_BACKGROUND_PATTERN.fullmatch(text):
        return text
    raise ValueError(OFFICIAL_BACKGROUND_ERROR)


def normalize_official_values(value: Any) -> dict[str, Any]:
    official = value if isinstance(value, dict) else {}
    return {
        "enabled": parse_bool(official.get("enabled", True)),
        "background": normalize_official_background(official.get("background", OFFICIAL_BACKGROUND_AUTO)),
    }


def normalize_official(config: dict[str, Any]) -> None:
    config["official"] = normalize_official_values(config.get("official"))


def preserve_official_settings(old_config: dict[str, Any], new_config: dict[str, Any]) -> None:
    """官方内容设置只能通过 /api/official/settings 修改。

    页面提交的普通配置可能是旧快照，不能用它覆盖服务端已保存的 official 值。
    """
    old = old_config.get("official") if isinstance(old_config, dict) else None
    new_config["official"] = normalize_official_values(old)


# 这几项只由服务端在执行兑换时写入。页面提交的配置可能是几秒前的旧快照，
# 照单全收会把刚写好的执行结果、防重复触发的标记覆盖掉
SHOP_PLAN_RUNTIME_FIELDS = ("last_result", "last_ok", "last_attempt_key", "last_run")
# 结果属于某一个兑换时间点：用户把时间改了就是新的一轮，上一轮的结果不再适用
SHOP_PLAN_RESULT_FIELDS = ("last_result", "last_ok", "last_run")


def _plan_timestamp(plan: dict[str, Any]) -> int:
    try:
        return int(float(plan.get("exchange_at") or 0))
    except (TypeError, ValueError):
        return 0


def _plan_rolls(plan: dict[str, Any]) -> int:
    return parse_int(plan.get("auto_rolls"), 0)


def preserve_shop_plan_runtime(old_config: dict[str, Any], new_config: dict[str, Any]) -> None:
    """页面保存的配置里，执行结果一类的字段以服务端为准：
    页面拿到的可能是兑换完成之前的旧快照，不能把刚写进去的结果盖掉。"""
    old_plans = {
        plan.get("id"): plan
        for plan in (old_config.get("shop_exchange") or {}).get("plans") or []
        if isinstance(plan, dict) and plan.get("id")
    }
    for plan in (new_config.get("shop_exchange") or {}).get("plans") or []:
        old = old_plans.get(plan.get("id"))
        if not old:
            continue
        if _plan_rolls(old) > _plan_rolls(plan):
            # 服务端在兑换失败后已经把时间顺延到了下一次，页面还停在顺延之前：
            # 它带来的旧时间不是用户改的，整条以服务端为准，不然顺延会被改回去、结果也被清掉
            plan["exchange_at"] = old.get("exchange_at", plan.get("exchange_at"))
            plan["auto_rolls"] = old.get("auto_rolls", 0)
        rescheduled = _plan_timestamp(old) != _plan_timestamp(plan)
        if not rescheduled and old.get("last_ok") is True and plan.get("last_ok") is not True:
            # 成功后的停用也是运行结果，旧页面不能随保存其他设置把计划重新打开。
            plan["enable"] = old.get("enable", False)
        for key in SHOP_PLAN_RUNTIME_FIELDS:
            if rescheduled and key in SHOP_PLAN_RESULT_FIELDS:
                plan[key] = None if key == "last_ok" else ""
            else:
                plan[key] = old.get(key, plan.get(key))


def find_shop_plan(config: dict[str, Any], plan_id: str) -> dict[str, Any] | None:
    for plan in (config.get("shop_exchange") or {}).get("plans") or []:
        if isinstance(plan, dict) and plan.get("id") == plan_id:
            return plan
    return None


def normalize_cloud_game_tokens(value: Any) -> dict[str, str]:
    tokens = value if isinstance(value, dict) else {}
    return {key: str(tokens.get(key) or "") for key in SUPPORTED_CLOUD_GAME_KEYS}


def normalize_cloud_game_enabled(value: Any) -> list[str]:
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = list(SUPPORTED_CLOUD_GAME_KEYS)
    enabled: list[str] = []
    for item in raw_items:
        key = str(item or "").strip()
        if key in SUPPORTED_CLOUD_GAME_KEYS and key not in enabled:
            enabled.append(key)
    return enabled


def parse_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


def parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_update_interval_hours(value: Any, default: int = 6) -> int:
    """后台自动检查更新间隔（小时），限制在 1~168 小时之间。"""
    try:
        hours = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default
    if hours <= 0:
        return default
    return max(1, min(168, hours))


def validate_unique_account_uids(config: dict[str, Any]) -> None:
    seen: dict[str, int] = {}
    for index, account in enumerate(config.get("accounts", []), start=1):
        uid = str(account.get("stuid") or "").strip()
        if not uid:
            continue
        if uid in seen:
            raise ValueError(f"UID {uid} 已存在于账号 {seen[uid]}，不能重复添加同一账号")
        seen[uid] = index


def find_account_index_by_stuid(accounts: list[dict[str, Any]], stuid: str) -> int | None:
    """按 stuid 找账号下标（商店兑换、头像等按 UID 绑定账号）。"""
    stuid = str(stuid or "").strip()
    if not stuid:
        return None
    for index, account in enumerate(accounts):
        if str(account.get("stuid") or "").strip() == stuid:
            return index
    return None


def bind_shop_plan_accounts(config: dict[str, Any]) -> None:
    """让兑换计划跟着账号走，而不是跟着账号在列表里的下标走。

    计划里的 account_index 只是账号列表下标，删除或重排账号后会悄悄指向另一个账号，
    而 uid/region 仍是原账号的角色。这里按 account_stuid 重新算下标；
    还没有 account_stuid 的旧计划按当前下标补上；找不到对应账号的计划直接停用。
    stuid 存在凭证文件里，所以必须在凭证合并之后调用，否则会把所有计划都当成账号已删除。
    """
    accounts = config.get("accounts") or []
    # 没有任何账号带 stuid（凭证文件缺失或都未登录）时没有可比对的标识，保持原样
    if not any(str(account.get("stuid") or "").strip() for account in accounts):
        return
    plans = (config.get("shop_exchange") or {}).get("plans") or []
    for plan in plans:
        stuid = str(plan.get("account_stuid") or "").strip()
        if not stuid:
            index = plan.get("account_index", 0)
            if isinstance(index, int) and 0 <= index < len(accounts):
                plan["account_stuid"] = str(accounts[index].get("stuid") or "").strip()
            continue
        index = find_account_index_by_stuid(accounts, stuid)
        if index is not None:
            plan["account_index"] = index
        elif plan.get("enable", True):
            plan["enable"] = False
            plan["last_result"] = "所属账号已删除或更换，计划已停用"


def find_account(config: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    accounts = config.get("accounts") or []
    if not accounts:
        raise ValueError("配置中没有账号")
    if name is None:
        return accounts[0]
    for account in accounts:
        if account.get("name") == name:
            return account
    raise ValueError(f"未找到账号: {name}")


def upsert_account(config: dict[str, Any], name: str, data: dict[str, Any]) -> dict[str, Any]:
    accounts = config.setdefault("accounts", [])
    new_uid = str(data.get("stuid") or "").strip()
    if new_uid:
        for account in accounts:
            if account.get("name") != name and str(account.get("stuid") or "").strip() == new_uid:
                raise ValueError(f"UID {new_uid} 已存在，不能重复添加同一账号")
    for account in accounts:
        if account.get("name") == name:
            account.update(data)
            return account
    account = {"name": name, **data}
    accounts.append(account)
    return account


def load_credentials(config_path: pathlib.Path, config: dict[str, Any]) -> dict[str, Any]:
    path = credentials_path(config_path, config)
    if not path.exists():
        return {"accounts": []}
    with path.open("r", encoding="utf-8") as file:
        loaded = yaml.safe_load(file) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"凭证文件格式错误: {path}")
    loaded.setdefault("accounts", [])
    return loaded


def save_credentials(path: pathlib.Path, config: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    credentials = {
        "accounts": [
            {
                "name": str(account.get("name") or ""),
                **{field: str(account.get(field) or "") for field in SENSITIVE_ACCOUNT_FIELDS},
                "cloud_games": {
                    "tokens": normalize_cloud_game_tokens(
                        (account.get("cloud_games") or {}).get("tokens", {})
                        if isinstance(account.get("cloud_games"), dict)
                        else {}
                    )
                },
            }
            for index, account in enumerate(config.get("accounts", []), start=1)
        ]
    }
    with path.open("w", encoding="utf-8", newline="\n") as file:
        yaml.safe_dump(credentials, file, allow_unicode=True, sort_keys=False)


def merge_credentials(
    config: dict[str, Any],
    credentials: dict[str, Any],
    legacy_missing_cloud_enabled: set[int] | None = None,
) -> None:
    if not config.get("accounts") and credentials.get("accounts"):
        config["accounts"] = [
            {"name": str(account.get("name") or "")}
            for account in credentials.get("accounts", [])
            if isinstance(account, dict)
        ]
        legacy_missing_cloud_enabled = set(range(len(config["accounts"])))
    credential_list = [
        account
        for account in credentials.get("accounts", [])
        if isinstance(account, dict)
    ]
    credential_accounts = {
        str(account.get("name")): account
        for account in credential_list
        if account.get("name")
    }
    for index, account in enumerate(config.get("accounts", [])):
        saved = credential_accounts.get(str(account.get("name")))
        if saved is None and index < len(credential_list):
            saved = credential_list[index]
        for field in SENSITIVE_ACCOUNT_FIELDS:
            if saved and not account.get(field):
                account[field] = str(saved.get(field) or "")
            else:
                account.setdefault(field, "")
        migrate_enabled = bool(legacy_missing_cloud_enabled and index in legacy_missing_cloud_enabled)
        merge_account_cloud_game_credentials(account, saved, migrate_enabled=migrate_enabled)


def strip_credentials(config: dict[str, Any]) -> dict[str, Any]:
    public_config = copy.deepcopy(config)
    for account in public_config.get("accounts", []):
        for field in SENSITIVE_ACCOUNT_FIELDS:
            account.pop(field, None)
        raw_cloud = account.get("cloud_games")
        raw_enabled = raw_cloud.get("enabled") if isinstance(raw_cloud, dict) else []
        account["cloud_games"] = {
            "enabled": normalize_cloud_game_enabled(raw_enabled) if isinstance(raw_enabled, (list, str)) else []
        }
    return public_config


def merge_account_cloud_game_credentials(
    account: dict[str, Any],
    saved: dict[str, Any] | None,
    *,
    migrate_enabled: bool = False,
) -> None:
    if saved and isinstance(saved.get("cloud_games"), dict):
        saved_tokens = normalize_cloud_game_tokens((saved.get("cloud_games") or {}).get("tokens", {}))
    else:
        saved_tokens = normalize_cloud_game_tokens({})
    cloud_games = account.setdefault("cloud_games", {})
    if not isinstance(cloud_games, dict):
        cloud_games = {}
        account["cloud_games"] = cloud_games
    cloud_games["tokens"] = saved_tokens
    if migrate_enabled and not cloud_games.get("enabled"):
        cloud_games["enabled"] = [key for key in SUPPORTED_CLOUD_GAME_KEYS if saved_tokens.get(key, "").strip()]


def preserve_account_cloud_tokens(old_config: dict[str, Any], new_config: dict[str, Any]) -> None:
    """云游戏 token 完全由服务端通过米游社 stoken 自动换取并缓存；
    页面保存配置时只提交勾选项，服务端按 stuid 保留已有缓存，避免被覆盖清空。"""
    old_accounts = old_config.get("accounts") or []
    for account in new_config.get("accounts") or []:
        if not isinstance(account, dict):
            continue
        cloud_games = account.setdefault("cloud_games", {})
        if not isinstance(cloud_games, dict):
            cloud_games = {}
            account["cloud_games"] = cloud_games
        uid = str(account.get("stuid") or "").strip()
        old_index = find_account_index_by_stuid(old_accounts, uid) if uid else None
        if old_index is None:
            cloud_games["tokens"] = normalize_cloud_game_tokens({})
            continue
        old_cloud = old_accounts[old_index].get("cloud_games")
        old_tokens = old_cloud.get("tokens") if isinstance(old_cloud, dict) else {}
        cloud_games["tokens"] = normalize_cloud_game_tokens(old_tokens)


def credentials_path(config_path: str | pathlib.Path, config: dict[str, Any]) -> pathlib.Path:
    storage = config.get("storage", {})
    data_dir = resolve_storage_path(config_path, str(storage.get("data_dir") or "data"))
    return data_dir / str(storage.get("credentials_file") or "credentials.yaml")


def log_path(config_path: str | pathlib.Path, config: dict[str, Any]) -> pathlib.Path:
    storage = config.get("storage", {})
    log_dir = resolve_storage_path(config_path, str(storage.get("log_dir") or "logs"))
    return log_dir / str(storage.get("log_file") or "momolauncher.log")


def resolve_storage_path(config_path: str | pathlib.Path, value: str) -> pathlib.Path:
    path = pathlib.Path(value)
    if path.is_absolute():
        return path
    return pathlib.Path(config_path).parent / path
