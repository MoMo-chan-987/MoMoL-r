# -*- coding: utf-8 -*-
"""启动原神后检测进程并自动最小化窗口：后端检测 / HTTP / 桌面壳 JS API / 前端静态。"""

from __future__ import annotations

import pathlib
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from momolauncher.core import desktop as desktoplib
from momolauncher.desktop.app import DesktopApp, DesktopJsApi
from momolauncher.service import web as web_mod
from tests.test_desktop_backend import _AppCase

ROOT = pathlib.Path(__file__).resolve().parents[1]


class GameProcessDetectionTests(unittest.TestCase):
    def test_detects_known_process_from_tasklist_csv(self):
        completed = SimpleNamespace(
            stdout='"YuanShen.exe","1234","Console","1","100,000 K"\r\n"explorer.exe","10","Console","1","30,000 K"\r\n'
        )
        with patch.object(desktoplib.subprocess, "run", return_value=completed) as run:
            self.assertEqual(desktoplib.detect_game_processes(), ["YuanShen.exe"])
            self.assertTrue(desktoplib.game_process_running())
        args = run.call_args.args[0]
        self.assertEqual(args, ["tasklist", "/FO", "CSV", "/NH"])
        self.assertEqual(run.call_args.kwargs["encoding"], "mbcs")
        self.assertTrue(run.call_args.kwargs["capture_output"])

    def test_detects_genshinimpact_and_empty(self):
        completed = SimpleNamespace(stdout='"GenshinImpact.exe","99","Console","1","1 K"\r\n')
        with patch.object(desktoplib.subprocess, "run", return_value=completed):
            self.assertEqual(desktoplib.detect_game_processes(), ["GenshinImpact.exe"])
        with patch.object(desktoplib.subprocess, "run", return_value=SimpleNamespace(stdout='"explorer.exe"\n')):
            self.assertEqual(desktoplib.detect_game_processes(), [])
            self.assertFalse(desktoplib.game_process_running())

    def test_tasklist_failure_is_not_fatal(self):
        with patch.object(desktoplib.subprocess, "run", side_effect=OSError("tasklist gone")):
            self.assertEqual(desktoplib.detect_game_processes(), [])
            self.assertFalse(desktoplib.game_process_running())


class GameStatusHttpTests(_AppCase):
    def test_game_status_route_reports_running_and_stopped(self):
        self.start_server()
        with patch.object(web_mod.desktoplib, "detect_game_processes", return_value=["YuanShen.exe"]):
            status, body = self.request("/api/desktop/game-status")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"running": True, "processes": ["YuanShen.exe"]})
        with patch.object(web_mod.desktoplib, "detect_game_processes", return_value=[]):
            status, body = self.request("/api/desktop/game-status")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"running": False, "processes": []})


class ShellMinimizeTests(unittest.TestCase):
    def test_js_api_minimize_delegates_to_shell(self):
        called = []
        shell = SimpleNamespace(minimize_after_game_start=lambda: called.append("minimized") or True)
        api = DesktopJsApi(shell)
        self.assertTrue(api.minimize_window())
        self.assertEqual(called, ["minimized"])

    def test_minimize_after_game_start_minimizes_and_logs(self):
        shell = DesktopApp.__new__(DesktopApp)
        shell._window = object()
        shell._log = lambda *a, **k: logs.append(a)
        logs = []
        hit = threading.Event()
        shell._minimize_to_taskbar = lambda: hit.set()
        self.assertTrue(shell.minimize_after_game_start())
        self.assertTrue(hit.wait(2.0))
        self.assertTrue(any("自动最小化" in str(item) for item in logs))


class FrontendAutoMinimizeStaticTests(unittest.TestCase):
    def setUp(self):
        self.js = (ROOT / "momolauncher" / "webui" / "app.js").read_text(encoding="utf-8")

    def test_polling_detects_game_and_calls_minimize_window(self):
        for needle in (
            "/api/desktop/game-status",
            "startGameStartPolling",
            "stopGameStartPolling",
            "minimize_window",
            "原神已启动，窗口已最小化到任务栏",
            "GAME_START_POLL_TIMEOUT",
            "window.pywebview?.api?.minimize_window",
        ):
            self.assertIn(needle, self.js, f"自动最小化逻辑缺少 {needle}")
        launch = self.js[self.js.index("async function launchGame()"):self.js.index("function renderDesktopSettings()")]
        self.assertIn("startGameStartPolling()", launch)
        self.assertIn("stopGameStartPolling()", launch)
        # 启动失败（含 UAC 取消）不开始轮询
        self.assertIn("catch (error)", launch)

    def test_polling_is_desktop_only(self):
        block = self.js[self.js.index("function startGameStartPolling()"):self.js.index("async function launchGame()")]
        self.assertIn("if (!window.pywebview?.api?.minimize_window) return;", block)
        self.assertIn("data?.running", block)


class PostLaunchBehaviorTests(_AppCase):
    def test_settings_accept_and_persist_post_launch_behavior(self):
        self.start_server()
        status, body = self.request("/api/desktop/info")
        self.assertEqual(status, 200)
        self.assertEqual(body["post_launch_behavior"], "minimize_to_taskbar")
        self.assertIn({"value": "stay_open", "label": "保持窗口显示"}, body["post_launch_behavior_options"])
        status, body = self.request("/api/desktop/settings", {"post_launch_behavior": "stay_open"})
        self.assertEqual(status, 200)
        self.assertEqual(body["post_launch_behavior"], "stay_open")
        status, body = self.request("/api/desktop/info")
        self.assertEqual(body["post_launch_behavior"], "stay_open")
        status, body = self.request("/api/desktop/settings", {"post_launch_behavior": "bad"})
        self.assertEqual(status, 400)
        status, body = self.request("/api/desktop/info")
        self.assertEqual(body["post_launch_behavior"], "stay_open")

    def test_invalid_persisted_value_falls_back_to_default(self):
        with patch.object(self.app, "desktop_info", wraps=self.app.desktop_info):
            self.app.config["desktop"]["post_launch_behavior"] = "bad"
            info = self.app.desktop_info()
            self.assertEqual(info["post_launch_behavior"], "minimize_to_taskbar")

    def _shell(self, behavior: str):
        shell = DesktopApp.__new__(DesktopApp)
        shell._window = object()
        logs = []
        shell._log = lambda *a, **k: logs.append(a)
        shell._save_geometry = lambda: None
        shell._read_post_launch_behavior = lambda: behavior
        hit = threading.Event()
        shell._minimize_to_taskbar = lambda: hit.set()
        shell._hide_to_tray = lambda: hit.set()
        return shell, logs, hit

    def test_shell_stay_open_does_not_hide_window(self):
        shell, logs, hit = self._shell("stay_open")
        self.assertTrue(shell.minimize_after_game_start())
        self.assertFalse(hit.wait(0.05))
        self.assertTrue(any("保持窗口显示" in str(item) for item in logs))

    def test_shell_minimize_to_tray_hides_window(self):
        shell, logs, hit = self._shell("minimize_to_tray")
        self.assertTrue(shell.minimize_after_game_start())
        self.assertTrue(hit.wait(2.0))
        self.assertTrue(any("系统托盘" in str(item) for item in logs))


class FrontendPostLaunchSettingStaticTests(unittest.TestCase):
    def test_setting_ui_save_and_polling_branch(self):
        root = ROOT / "momolauncher" / "webui"
        html = (root / "index.html").read_text(encoding="utf-8")
        js = (root / "app.js").read_text(encoding="utf-8")
        shell = (root / "shell.js").read_text(encoding="utf-8")
        self.assertIn('id="desktopPostLaunchBehavior"', html)
        self.assertIn("保持窗口显示", html)
        self.assertIn("最小化到系统托盘", html)
        self.assertIn("post_launch_behavior_options", js)
        self.assertIn("payload.post_launch_behavior = postLaunchValue", js)
        self.assertIn('behavior === "stay_open"', js)
        self.assertIn("原神已启动，窗口保持显示", js)
        self.assertIn("原神已启动，窗口已最小化到系统托盘", js)
        self.assertIn('updateBadge.hidden = view !== "home"', shell)
        self.assertIn('updateMini.hidden = view !== "home"', shell)


if __name__ == "__main__":
    unittest.main()
