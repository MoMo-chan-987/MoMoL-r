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


if __name__ == "__main__":
    unittest.main()
