# -*- coding: utf-8 -*-
"""真实 Ex_M loader 需要管理员权限（WinError 740）时的 UAC 回退测试。"""

from __future__ import annotations

import os
import pathlib
import unittest
from unittest.mock import patch

from momolauncher.core.config import save_config
from tests.test_desktop_backend import _AppCase, web_mod


@unittest.skipUnless(os.name == "nt", "ShellExecuteW / UAC 仅在 Windows 上")
class LaunchElevationTests(_AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.release = self.make_exm("fpsvalue=120\ngamepath=E:\\From\\Exm\\YuanShen.exe\n")
        self.exe = self.make_exe()
        env = patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.release)})
        env.start()
        self.addCleanup(env.stop)
        with self.app.lock:
            self.app.config["desktop"]["game_path"] = str(self.exe)
            save_config(self.config_path, self.app.config)

    def test_winerror_740_falls_back_to_shell_execute_runas(self):
        err = OSError(740, "请求的操作需要提升")
        setattr(err, "winerror", 740)
        shell = None
        with (
            patch.object(web_mod.subprocess, "Popen", side_effect=err) as popen,
            patch.object(web_mod.ctypes.windll.shell32, "ShellExecuteW", return_value=42) as shell,
        ):
            result = self.app.launch_game(local=True)
        popen.assert_called_once()
        shell.assert_called_once()
        args = shell.call_args.args
        self.assertEqual(args[0], None)
        self.assertEqual(args[1], "runas")
        cmd_exe = os.environ.get("ComSpec") or str(
            pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
        )
        self.assertEqual(os.path.normcase(args[2]), os.path.normcase(cmd_exe))
        self.assertIsInstance(args[3], str)
        self.assertIn(str(self.release.resolve() / "loader.release.exe"), args[3])
        self.assertIn("launch.log", args[3])
        self.assertIn(">", args[3])
        self.assertIn("2>&1", args[3])
        self.assertEqual(args[4], str(self.release.resolve()))
        self.assertEqual(args[5], 0)
        self.assertEqual(result["started"], True)
        self.assertIn("管理员", result["message"])
        self.assertTrue(any("管理员权限" in line for line in self.app.logs))
        self.assertTrue(any("隐藏控制台并捕获输出" in line for line in self.app.logs))
        self.assertEqual(self.app.launch_info_status()["launch"]["state"], "running")

    def test_uac_cancelled_returns_clear_error(self):
        err = OSError(740, "请求的操作需要提升")
        setattr(err, "winerror", 740)
        with (
            patch.object(web_mod.subprocess, "Popen", side_effect=err),
            patch.object(web_mod.ctypes.windll.shell32, "ShellExecuteW", return_value=5),
        ):
            with self.assertRaisesRegex(ValueError, "管理员授权"):
                self.app.launch_game(local=True)
        self.assertTrue(any("ShellExecuteW 返回 5" in line for line in self.app.logs))

    def test_non_elevation_popen_errors_are_not_treated_as_uac(self):
        err = OSError(2, "文件不存在")
        with (
            patch.object(web_mod.subprocess, "Popen", side_effect=err),
            patch.object(web_mod.ctypes.windll.shell32, "ShellExecuteW") as shell,
        ):
            with self.assertRaisesRegex(ValueError, "启动原神失败"):
                self.app.launch_game(local=True)
        shell.assert_not_called()


if __name__ == "__main__":
    unittest.main()
