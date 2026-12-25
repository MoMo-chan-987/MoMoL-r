# -*- coding: utf-8 -*-
"""功能裁剪回归测试：国际服 / 多余游戏与论坛 / 推送体系 / 独立浏览器 Web UI 已彻底移除且不回归。

覆盖：
* 模块与常量：删除 overseas / onebot / qq_bot / notifier / region；GAMES、BBS_FORUMS 只保留约定项；
* 配置默认值与旧配置清洗：push、旧 update 字段、旧游戏、旧论坛、region、shop_exchange.push；
* 全包 AST 扫描：无残留导入 / 路由 / 方法；
* HTTP 路由：/api/push/*、/api/qqbot/*、/api/login/cookie 均为 404；
* Web UI：无 web 配置、无 /api/auth/*、无 serve/--open-browser/run.bat，只保留桌面回环本地 API；
* CLI：无 push 子命令、update 选项精简、show 不再出现国际服；
* config.example.yaml 与后端默认值一致。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import yaml

from momolauncher import __version__
from momolauncher import cli as cli_mod
from momolauncher import constants as c
from momolauncher.core import config as config_mod
from momolauncher.core.config import (
    DEFAULT_CONFIG,
    find_account_index_by_stuid,
    load_config,
    normalize_config,
    save_config,
    upsert_account,
    validate_unique_account_uids,
)
from momolauncher.service import web as web_mod
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "momolauncher"


def walk_python_files() -> list[pathlib.Path]:
    return sorted(
        path
        for path in PACKAGE.rglob("*.py")
        if "webui" not in path.parts and "__pycache__" not in path.parts
    )


# ---------------------------------------------------------------------------
# 模块 / 常量 / 导入
# ---------------------------------------------------------------------------
class RemovedModulesTests(unittest.TestCase):
    def test_removed_modules_are_gone(self):
        for name in (
            "momolauncher.overseas",
            "momolauncher.overseas.checkin",
            "momolauncher.overseas.cookie",
            "momolauncher.core.onebot",
            "momolauncher.core.qq_bot",
            "momolauncher.core.region",
            "momolauncher.service.notifier",
        ):
            with self.subTest(name=name):
                try:
                    spec = importlib.util.find_spec(name)
                except ModuleNotFoundError:
                    spec = None
                self.assertIsNone(spec, f"{name} 仍可导入")
        for rel in (
            "overseas",
            "core/onebot.py",
            "core/qq_bot.py",
            "core/region.py",
            "service/notifier.py",
        ):
            self.assertFalse((PACKAGE / rel).exists(), rel)

    def test_no_removed_imports_anywhere_in_package(self):
        banned_top = {"overseas", "notifier", "onebot", "qq_bot", "region"}
        offenders: list[str] = []
        for path in walk_python_files():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[-1] in banned_top:
                            offenders.append(f"{path.name}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    module = (node.module or "").split(".")[-1] if node.module else ""
                    if module in banned_top:
                        offenders.append(f"{path.name}: from ...{node.module} import ...")
                    for alias in node.names:
                        if alias.name in banned_top and module in ("", "overseas", "core", "service"):
                            offenders.append(f"{path.name}: from ... import {alias.name}")
        self.assertEqual(offenders, [], "仍有已删除模块的导入")

    def test_no_removed_feature_identifiers_left(self):
        banned = (
            "REGION_OS", "REGION_CN", "account_region", "normalize_region",
            "PUSH_CHANNEL_FIELDS", "PUSH_CHANNEL_DEFAULTS", "normalize_push_channels",
            "send_task_push", "send_exchange_push", "send_update_push", "push_channels",
            "bind_qq_openid", "generate_verify_code", "QQ_BIND_TIMEOUT",
            "normalize_github_mirror", "normalize_ghcr_mirror", "GHCR_DEFAULT_IMAGE",
            "apply_git_update", "apply_docker_update", "apply_archive_update", "DockerSocketClient",
            "update_notify_state_path", "notify_on_update", "github_mirror", "ghcr_mirror",
        )
        found: list[str] = []
        for path in walk_python_files():
            text = path.read_text(encoding="utf-8")
            for token in banned:
                if token in text:
                    found.append(f"{path.name}: {token}")
        self.assertEqual(found, [], "仍有已删除功能的标识符残留（注释/字符串也应清理）")

    def test_deleted_attributes_not_exported(self):
        for obj, names in (
            (web_mod, (
                "ensure_push_channel", "preserve_push_channel_secrets", "ensure_login_region",
                "serve", "open_browser_when_ready", "web_console_url", "hash_password",
                "is_hashed_password", "check_password", "is_external_host", "AUTH_COOKIE",
            )),
            (config_mod, ("PUSH_CHANNEL_FIELDS", "PUSH_CHANNEL_DEFAULTS", "normalize_push_channels",
                          "should_keep_push_channel", "update_notify_state_path")),
            (c, ("OS_HK4E_API", "OS_GAMES", "OS_USER_INFO_URL", "OS_USER_AGENT", "CLOUD_GAME_DISABLED_REASONS")),
        ):
            for name in names:
                with self.subTest(name=name):
                    self.assertFalse(hasattr(obj, name), name)


class ConstantsTests(unittest.TestCase):
    def test_games_keep_only_genshin_zzz_planet(self):
        self.assertEqual(list(c.GAMES), ["genshin", "zzz", "planet"])
        self.assertEqual(set(c.GAMES["genshin"]), {
            "name", "role", "game_biz", "act_id", "home_url", "info_url", "sign_url", "extra_headers",
        })
        self.assertEqual(c.GAMES["genshin"]["name"], "原神")
        self.assertEqual(c.GAMES["zzz"]["name"], "绝区零")
        self.assertEqual(c.GAMES["planet"]["name"], "星布谷地")
        self.assertEqual(c.GAMES["planet"]["game_biz"], "hyg_cn")
        for gone in ("starrail", "honkai3rd", "tears", "honkai2"):
            self.assertNotIn(gone, c.GAMES)

    def test_cloud_games_keep_only_genshin_zzz(self):
        self.assertEqual(list(c.CLOUD_GAMES), ["genshin", "zzz"])

    def test_bbs_forums_keep_only_2_5_8_9_10(self):
        self.assertEqual(list(c.BBS_FORUMS), [2, 5, 8, 9, 10])
        self.assertEqual(
            {key: value["name"] for key, value in c.BBS_FORUMS.items()},
            {2: "原神", 5: "大别野", 8: "绝区零", 9: "崩坏：因缘精灵", 10: "星布谷地"},
        )
        self.assertEqual(c.PLANET_BBS_GID, 10)
        self.assertEqual(c.BBS_FORUMS[2]["forum_id"], "26")
        self.assertEqual(c.BBS_FORUMS[5]["forum_id"], "34")
        self.assertEqual(c.BBS_FORUMS[8]["forum_id"], "57")
        self.assertEqual(c.BBS_FORUMS[9]["forum_id"], "948")
        self.assertEqual(c.BBS_FORUMS[10]["forum_id"], "950")
        self.assertEqual(tuple(c.SUPPORTED_GAME_KEYS), ("genshin", "zzz", "planet"))
        self.assertEqual(tuple(c.SUPPORTED_BBS_FORUM_IDS), (2, 5, 8, 9, 10))


# ---------------------------------------------------------------------------
# 配置默认值与清洗
# ---------------------------------------------------------------------------
class ConfigDefaultsTests(unittest.TestCase):
    def test_default_config_has_contract_shape(self):
        self.assertEqual(DEFAULT_CONFIG["games"]["enabled"], ["genshin", "zzz", "planet"])
        self.assertEqual(set(DEFAULT_CONFIG["games"]["black_list"]), {"genshin", "zzz", "planet"})
        self.assertEqual(DEFAULT_CONFIG["cloud_games"]["enabled"], ["genshin", "zzz"])
        self.assertEqual(DEFAULT_CONFIG["bbs"]["forums"], [5, 2])
        self.assertEqual(
            DEFAULT_CONFIG["desktop"],
            {"close_behavior": "minimize_to_taskbar", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "", "launch_backend": "exh", "gfu_fps": 120},
        )
        self.assertEqual(DEFAULT_CONFIG["official"], {"enabled": True, "background": "auto"})
        self.assertEqual(DEFAULT_CONFIG["update"], {"check_on_start": True, "check_interval_hours": 6})
        self.assertNotIn("push", DEFAULT_CONFIG)

    def test_fresh_load_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(pathlib.Path(tmp) / "missing.yaml")
        self.assertNotIn("push", cfg)
        self.assertEqual(cfg["desktop"], {"close_behavior": "minimize_to_taskbar", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "", "launch_backend": "exh", "gfu_fps": 120})
        self.assertEqual(cfg["official"], {"enabled": True, "background": "auto"})
        self.assertEqual(cfg["update"], {"check_on_start": True, "check_interval_hours": 6})
        self.assertEqual(cfg["games"]["enabled"], ["genshin", "zzz", "planet"])
        for account in cfg["accounts"]:
            self.assertNotIn("region", account)

    def test_normalize_drops_push_old_update_and_old_region(self):
        legacy = {
            "accounts": [
                {"name": "旧账号", "region": "os", "cookie": "ltoken_v2=x", "stuid": "123", "cloud_games": {"enabled": ["genshin"], "tokens": {"genshin": "t"}}},
            ],
            "push": {"enable": True, "error_only": True, "channels": [{"provider": "pushplus", "enable": True, "token": "secret"}]},
            "update": {
                "check_on_start": "false",
                "check_interval_hours": "48",
                "notify_on_update": True,
                "github_mirror": "https://mirror.invalid/",
                "ghcr_mirror": "ghcr.nju.edu.cn",
            },
            "games": {
                "enabled": ["genshin", "starrail", "honkai3rd", "tears", "honkai2", "zzz", "unknown", "genshin"],
                "black_list": {"genshin": ["10001"], "starrail": ["10002"], "zzz": [], "honkai2": ["x"]},
            },
            "bbs": {"smart_mode": True, "forums": [1, 2, 3, 4, 5, 6, 8, 9, 10, 99, "2", "bad"]},
            "shop_exchange": {"enable": True, "push": True, "plans": []},
        }
        normalize_config(legacy)
        self.assertNotIn("push", legacy)
        self.assertNotIn("push", legacy["shop_exchange"])
        self.assertEqual(legacy["update"], {"check_on_start": False, "check_interval_hours": 48})
        self.assertEqual(legacy["accounts"][0]["name"], "旧账号")
        self.assertNotIn("region", legacy["accounts"][0])
        self.assertEqual(legacy["accounts"][0]["cloud_games"]["enabled"], ["genshin"])
        self.assertEqual(legacy["games"]["enabled"], ["genshin", "zzz"])
        self.assertEqual(legacy["games"]["black_list"], {"genshin": ["10001"], "zzz": [], "planet": []})
        self.assertEqual(legacy["bbs"]["forums"], [2, 5, 8, 9, 10])

    def test_normalize_black_list_only_supported_keys(self):
        cfg = {"games": {"enabled": ["zzz"], "black_list": {"zzz": ["1"], "genshin": ["2"], "starrail": ["3"]}}}
        normalize_config(cfg)
        self.assertEqual(cfg["games"]["enabled"], ["zzz"])
        self.assertEqual(cfg["games"]["black_list"], {"genshin": ["2"], "zzz": ["1"], "planet": []})

    def test_normalize_desktop_invalid_values_fall_back(self):
        cfg = {"desktop": {"close_behavior": "explode", "autostart": "false", "game_path": "  E:\\a.exe  ", "unknown": 1}}
        normalize_config(cfg)
        self.assertEqual(cfg["desktop"], {"close_behavior": "minimize_to_taskbar", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "E:\\a.exe", "launch_backend": "exh", "gfu_fps": 120})
        for valid in ("minimize_to_taskbar", "minimize_to_tray", "exit"):
            cfg = {"desktop": {"close_behavior": valid, "autostart": True, "game_path": ""}}
            normalize_config(cfg)
            self.assertEqual(cfg["desktop"]["close_behavior"], valid)
            self.assertIs(cfg["desktop"]["autostart"], True)

    def test_normalize_update_interval_bounds_and_invalid(self):
        for raw, expected in ((0, 6), (-5, 6), ("abc", 6), (1, 1), (168, 168), (999, 168), ("12", 12)):
            cfg = {"update": {"check_on_start": True, "check_interval_hours": raw}}
            normalize_config(cfg)
            self.assertEqual(cfg["update"]["check_interval_hours"], expected, raw)

    def test_load_legacy_yaml_file_is_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            config_path = root / "config.yaml"
            config_path.write_text(
                yaml.safe_dump({
                    "accounts": [{"name": "老账号", "region": "os"}],
                    "web": {"host": "0.0.0.0", "port": 5890, "password": "legacy-password-hash"},
                    "push": {"enable": True, "channels": [{"provider": "qqbot", "enable": True, "app_id": "x"}]},
                    "update": {"check_on_start": False, "github_mirror": "x", "notify_on_update": False},
                    "games": {"enabled": ["starrail", "genshin"], "black_list": {"starrail": ["1"]}},
                    "bbs": {"forums": [1, 3, 5]},
                    "shop_exchange": {"enable": False, "push": True},
                }, allow_unicode=True),
                encoding="utf-8",
            )
            loaded = load_config(config_path)
            self.assertNotIn("web", loaded)
            self.assertNotIn("push", loaded)
            self.assertNotIn("push", loaded["shop_exchange"])
            self.assertEqual(loaded["update"], {"check_on_start": False, "check_interval_hours": 6})
            self.assertEqual(loaded["games"]["enabled"], ["genshin"])
            self.assertEqual(loaded["games"]["black_list"], {"genshin": [], "zzz": [], "planet": []})
            self.assertEqual(loaded["bbs"]["forums"], [5])
            self.assertEqual(loaded["accounts"][0]["name"], "老账号")
            self.assertNotIn("region", loaded["accounts"][0])
            self.assertEqual(loaded["desktop"], {"close_behavior": "minimize_to_taskbar", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "", "launch_backend": "exh", "gfu_fps": 120})
            # 保存后文件里也不再有旧字段
            save_config(config_path, loaded)
            saved = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            self.assertNotIn("web", saved)
            self.assertNotIn("push", saved)
            self.assertEqual(set(saved["update"]), {"check_on_start", "check_interval_hours"})
            self.assertEqual(saved["games"]["enabled"], ["genshin"])
            self.assertEqual(saved["bbs"]["forums"], [5])

    def test_account_uid_helpers_no_longer_depend_on_region(self):
        accounts = [
            {"name": "A", "stuid": "10001", "region": "os"},
            {"name": "B", "stuid": "10002"},
        ]
        self.assertEqual(find_account_index_by_stuid(accounts, "10001"), 0)
        self.assertEqual(find_account_index_by_stuid(accounts, "10002"), 1)
        self.assertIsNone(find_account_index_by_stuid(accounts, ""))
        with self.assertRaisesRegex(ValueError, "UID 10001 已存在"):
            validate_unique_account_uids({"accounts": [
                {"name": "A", "stuid": "10001"},
                {"name": "B", "stuid": "10001", "region": "os"},
            ]})
        cfg = {"accounts": [{"name": "A", "stuid": "10001"}]}
        with self.assertRaisesRegex(ValueError, "UID 10001 已存在"):
            upsert_account(cfg, "B", {"stuid": "10001", "region": "os"})
        updated = upsert_account(cfg, "A", {"cookie": "new-cookie"})
        self.assertEqual(updated["cookie"], "new-cookie")


class ConfigExampleTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
        self.data = yaml.safe_load(self.text)

    def test_example_matches_backend_defaults(self):
        self.assertEqual(self.data["desktop"], DEFAULT_CONFIG["desktop"])
        self.assertEqual(self.data["official"], DEFAULT_CONFIG["official"])
        self.assertEqual(self.data["update"], DEFAULT_CONFIG["update"])
        self.assertEqual(self.data["games"]["enabled"], ["genshin", "zzz", "planet"])
        self.assertEqual(set(self.data["games"]["black_list"]), {"genshin", "zzz", "planet"})
        self.assertEqual(self.data["cloud_games"]["enabled"], ["genshin", "zzz"])
        self.assertEqual(self.data["bbs"]["forums"], [5, 2])
        self.assertNotIn("push", self.data)
        self.assertNotIn("push", self.data["shop_exchange"])
        self.assertNotIn("web", self.data)
        self.assertNotIn("web", DEFAULT_CONFIG)
        self.assertNotIn("region", self.data["accounts"] if isinstance(self.data["accounts"], dict) else {})

    def test_example_has_no_removed_features(self):
        for needle in (
            "starrail", "honkai3rd", "honkai2", "tears", "pushplus", "serverchan", "qqbot", "onebot",
            "ghcr", "github_mirror", "notify_on_update", "open-browser", "run.bat", "web:",
        ):
            self.assertNotIn(needle, self.text, needle)
        self.assertIn("MoMoLauncher", self.text)
        self.assertIn("desktop:", self.text)
        self.assertIn("close_behavior:", self.text)
        self.assertIn("autostart:", self.text)
        self.assertIn("game_path:", self.text)
        self.assertIn("MoMo-chan-987/MoMoL-r", self.text)

    def test_example_loads_as_valid_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "config.yaml"
            path.write_text(self.text, encoding="utf-8")
            loaded = load_config(path)
        self.assertEqual(loaded["desktop"], DEFAULT_CONFIG["desktop"])
        self.assertEqual(loaded["official"], DEFAULT_CONFIG["official"])
        self.assertEqual(loaded["update"], DEFAULT_CONFIG["update"])
        self.assertEqual(loaded["games"]["enabled"], ["genshin", "zzz", "planet"])
        self.assertNotIn("push", loaded)
        self.assertEqual(loaded["accounts"], [])


# ---------------------------------------------------------------------------
# WebApp / 路由
# ---------------------------------------------------------------------------
class PrunedRouteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, {
            "accounts": [],
            "update": {"check_on_start": False},
        })
        self._p1 = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._p2 = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p1.stop)
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.server, _ = web_mod.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self._previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = self.app
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        self.addCleanup(self._close)

    def _close(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        if self._previous is None:
            try:
                del web_mod.Handler.app
            except AttributeError:
                pass
        else:
            web_mod.Handler.app = self._previous

    def request(self, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method="GET" if body is None else "POST"
        )
        try:
            with urllib.request.build_opener().open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_push_qqbot_and_overseas_login_routes_are_gone(self):
        for path, body in (
            ("/api/push/test", {"channel": {"provider": "pushplus", "token": "x"}}),
            ("/api/qqbot/bind", {"target": "user", "app_id": "x", "client_secret": "y"}),
            ("/api/qqbot/bind/cancel", {}),
            ("/api/login/cookie", {"account_index": 0, "cookie": "ltoken_v2=x"}),
        ):
            with self.subTest(path=path):
                status, payload = self.request(path, body)
                self.assertEqual(status, 404)
                self.assertEqual(payload, {"ok": False, "error": "接口不存在"})
        for path in ("/api/qqbot/bind/status", "/api/push/test"):
            with self.subTest(path=path):
                status, payload = self.request(path)
                self.assertEqual(status, 404)
                self.assertIs(payload["ok"], False)

    def test_browser_webui_auth_routes_are_gone(self):
        for path in ("/api/auth/status", "/api/auth/setup", "/api/auth/login"):
            with self.subTest(path=path):
                status, payload = self.request(path, {} if path != "/api/auth/status" else None)
                self.assertEqual(status, 404)
                self.assertIs(payload["ok"], False)
        for name in ("need_auth", "password_is_set", "auth_status", "auth_setup", "auth_login", "_sessions"):
            self.assertFalse(hasattr(self.app, name), name)

    def test_non_loopback_clients_are_forbidden_everywhere(self):
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            for path, body in (
                ("/api/config", None),
                ("/api/status", None),
                ("/api/update/status", None),
                ("/api/desktop/info", None),
                ("/api/config", {"accounts": []}),
                ("/api/desktop/settings", {"close_behavior": "exit"}),
                ("/api/update/install", {}),
            ):
                with self.subTest(path=path, body=body):
                    status, payload = self.request(path, body)
                    self.assertEqual(status, 403)
                    self.assertEqual(payload, {"ok": False, "error": "仅允许本机访问"})

    def test_surviving_routes_still_exist(self):
        for path in ("/api/config", "/api/status", "/api/update/status", "/api/desktop/info", "/api/device"):
            with self.subTest(path=path):
                status, payload = self.request(path)
                self.assertEqual(status, 200)
                self.assertIsInstance(payload, dict)

    def test_push_and_qq_app_methods_removed(self):
        for name in (
            "test_push_channels", "start_qq_bind", "_qq_bind_worker", "qq_bind_status", "cancel_qq_bind",
            "complete_login_cookie", "_send_exchange_push", "start_update", "_update_worker",
        ):
            self.assertFalse(hasattr(self.app, name), name)
        self.assertFalse(hasattr(self.app, "qq_bind_state"))
        self.assertFalse(hasattr(self.app, "_qq_bind_cancel"))
        self.assertNotIn("push_ready", json.dumps(self.app.status(), ensure_ascii=False))


class SetConfigDesktopPreservationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, {
            "accounts": [{"name": "账号", "cookie": "ltoken_v2=x", "stuid": "10001", "stoken": "s"}],
            "update": {"check_on_start": False},
            "desktop": {"close_behavior": "minimize_to_tray", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "E:\\Games\\YuanShen.exe", "launch_backend": "exh", "gfu_fps": 120},
            "push": {"enable": True, "channels": [{"provider": "pushplus", "enable": True, "token": "x"}]},
        })
        self._p1 = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._p2 = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p1.stop)
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)

    def test_get_config_has_desktop_and_no_push(self):
        payload = self.app.get_config()
        self.assertEqual(payload["desktop"], {
            "close_behavior": "minimize_to_tray", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "E:\\Games\\YuanShen.exe",
            "launch_backend": "exh", "gfu_fps": 120,
        })
        self.assertNotIn("push", payload)
        self.assertEqual(set(payload["update"]), {"check_on_start", "check_interval_hours"})
        self.assertEqual(payload["update"], {"check_on_start": False, "check_interval_hours": 6})
        self.assertEqual(payload["official"], {"enabled": True, "background": "auto"})
        for account in payload["accounts"]:
            self.assertNotIn("region", account)

    def test_save_config_preserves_server_desktop_and_strips_legacy(self):
        before = self.app.get_config()
        payload = json.loads(json.dumps(before))
        # 页面拿旧快照/旧字段来保存：desktop 被篡改、夹带 push / starrail / mirrors / region
        payload["desktop"] = {"close_behavior": "exit", "post_launch_behavior": "minimize_to_taskbar", "autostart": True, "game_path": "C:\\evil.exe"}
        payload["official"] = {"enabled": False, "background": "hacked"}
        payload["push"] = {"enable": True, "channels": [{"provider": "qqbot", "enable": True, "app_id": "x"}]}
        payload["update"] = {"check_on_start": True, "check_interval_hours": 12, "github_mirror": "https://mirror.invalid", "notify_on_update": True}
        payload["games"] = {"enabled": ["genshin", "starrail", "zzz"], "black_list": {"genshin": [], "starrail": ["1"]}}
        payload["bbs"] = {**payload["bbs"], "forums": [1, 2, 3, 4, 5, 6, 8, 9, 10]}
        payload["accounts"][0]["region"] = "os"
        payload["shop_exchange"] = {**payload.get("shop_exchange", {}), "push": True}
        self.app.set_config(payload)
        saved = self.app.get_config()
        self.assertEqual(saved["desktop"], {
            "close_behavior": "minimize_to_tray", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "E:\\Games\\YuanShen.exe",
            "launch_backend": "exh", "gfu_fps": 120,
        })
        self.assertEqual(saved["official"], {"enabled": True, "background": "auto"})
        self.assertNotIn("push", saved)
        self.assertNotIn("push", saved["shop_exchange"])
        self.assertEqual(saved["update"], {"check_on_start": True, "check_interval_hours": 12})
        self.assertEqual(saved["games"]["enabled"], ["genshin", "zzz"])
        self.assertEqual(saved["games"]["black_list"], {"genshin": [], "zzz": [], "planet": []})
        self.assertEqual(saved["bbs"]["forums"], [2, 5, 8, 9, 10])
        self.assertNotIn("region", saved["accounts"][0])
        # 落盘文件同样干净
        on_disk = load_config(self.config_path)
        self.assertNotIn("push", on_disk)
        self.assertEqual(on_disk["desktop"], saved["desktop"])
        self.assertEqual(on_disk["official"], {"enabled": True, "background": "auto"})
        self.assertEqual(on_disk["update"], {"check_on_start": True, "check_interval_hours": 12})
        self.assertEqual(on_disk["games"]["enabled"], ["genshin", "zzz"])
        self.assertNotIn("region", on_disk["accounts"][0])


# ---------------------------------------------------------------------------
# CLI / runner 残留
# ---------------------------------------------------------------------------
class CliPruningTests(unittest.TestCase):
    def test_no_push_command_and_run_games_only_options(self):
        import contextlib
        import io

        parser = cli_mod.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["push"])
        args = parser.parse_args(["run", "--game", "genshin"])
        self.assertEqual(args.game, ["genshin"])

    def test_show_has_no_os_label_and_reports_desktop(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            config_path = root / "config.yaml"
            save_config(config_path, {
                "accounts": [{"name": "主账号", "stuid": "10001"}],
                "games": {"enabled": ["genshin", "zzz", "planet"]},
                "desktop": {"close_behavior": "exit", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "E:\\Games\\YuanShen.exe"},
            })
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli_mod.main(["-c", str(config_path), "show"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("主账号", text)
        self.assertIn("genshin, zzz, planet", text)
        self.assertIn("桌面设置", text)
        self.assertIn("exit", text)
        self.assertNotIn("国际服", text)

    def test_runner_source_has_no_overseas_branch(self):
        source = (PACKAGE / "service" / "runner.py").read_text(encoding="utf-8")
        self.assertNotIn("overseas", source)
        self.assertNotIn("Hoyolab", source)
        self.assertNotIn("REGION_OS", source)
        self.assertNotIn("国际服", source)
        self.assertIn("run_tasks", source)

    def test_daily_note_service_has_no_os_branch(self):
        source = (PACKAGE / "service" / "daily_note.py").read_text(encoding="utf-8")
        for token in ("REGION_OS", "account_region", "HoYoLAB", "hoyolab", "国际服账号"):
            self.assertNotIn(token, source, token)
        # 响应仍保留 region / region_label 兼容字段（固定 cn / 国服）
        self.assertIn('"region": "cn"', source)
        self.assertIn('"region_label": "国服"', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
