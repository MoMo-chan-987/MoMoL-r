# -*- coding: utf-8 -*-
"""GFU 备用启动后端：配置适配、一键启动路由与失败不静默回退。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from momolauncher.core import gfu as gfulib
from momolauncher.core.config import load_config, save_config
from momolauncher.service import web as web_mod


class GfuConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name) / "gfu"
        self.dir.mkdir()
        (self.dir / gfulib.GFU_LOADER_NAME).write_bytes(b"MZ")

    def test_find_dir_and_prepare_config_preserves_other_fields(self):
        (self.dir / "fps_config.json").write_text(
            json.dumps({"DllList": ["x.dll"], "Fullscreen": False, "Priority": 4}), encoding="utf-8"
        )
        with patch.dict(os.environ, {"MOMOLAUNCHER_GFU_DIR": str(self.dir)}):
            self.assertEqual(gfulib.find_gfu_dir(), self.dir)
            self.assertTrue(gfulib.gfu_available())
        path = gfulib.prepare_gfu_config(self.dir, game_path="E:\\game\\YuanShen.exe", fps=144)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["GamePath"], "E:\\game\\YuanShen.exe")
        self.assertEqual(data["AutoStart"], True)
        self.assertEqual(data["FPSTarget"], 144)
        self.assertEqual(data["DllList"], ["x.dll"])
        self.assertEqual(data["Priority"], 4)
        self.assertEqual(data["Fullscreen"], False)
        self.assertGreaterEqual(data["LastVersionNotify"], gfulib.GFU_SUPPRESS_VERSION_NOTIFY_UNTIL)
        self.assertEqual((self.dir / "fps_config.json").read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))

    def test_missing_or_corrupt_config_uses_defaults(self):
        path = gfulib.prepare_gfu_config(self.dir, game_path="C:\\game.exe", fps=120)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(data["AutoStart"])
        self.assertEqual(data["FPSTarget"], 120)
        path.write_text("not json", encoding="utf-8")
        data = json.loads(gfulib.prepare_gfu_config(self.dir, game_path="C:\\game.exe", fps=90).read_text(encoding="utf-8"))
        self.assertEqual(data["FPSTarget"], 90)
        self.assertEqual(data["DllList"], [])

    def test_fps_validation(self):
        self.assertEqual(gfulib.validate_gfu_fps(120), 120)
        self.assertEqual(gfulib.validate_gfu_fps(1000), 1000)
        for bad in (0, 1001, 1.5, True, "120", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                gfulib.validate_gfu_fps(bad)


class GfuLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.gfu = self.root / "gfu"
        self.gfu.mkdir()
        (self.gfu / gfulib.GFU_LOADER_NAME).write_bytes(b"MZ")
        self.game = self.root / "YuanShen.exe"
        self.game.write_bytes(b"MZ")
        self.config_path = self.root / "config.yaml"
        cfg = load_config(self.config_path)
        cfg["desktop"]["game_path"] = str(self.game)
        cfg["desktop"]["launch_backend"] = "gfu"
        cfg["desktop"]["gfu_fps"] = 144
        save_config(self.config_path, cfg)
        self.env = patch.dict(os.environ, {"MOMOLAUNCHER_GFU_DIR": str(self.gfu), "MOMOLAUNCHER_EXM_DIR": str(self.root / "no-exm")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.log_patch = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self.append_patch = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self.log_patch.start(); self.append_patch.start()
        self.addCleanup(self.append_patch.stop); self.addCleanup(self.log_patch.stop)
        self.app = web_mod.WebApp(self.config_path)
        self.addCleanup(self.app.stop)

    def test_gfu_launch_writes_config_and_uses_loader(self):
        with patch.object(web_mod.subprocess, "Popen", return_value=MagicMock(pid=1234)) as popen:
            result = self.app.launch_game(local=True)
        self.assertEqual(result["backend"], "gfu")
        self.assertTrue(result["started"])
        args, kwargs = popen.call_args
        self.assertEqual(os.path.normcase(args[0][0]), os.path.normcase(str(self.gfu.resolve() / gfulib.GFU_LOADER_NAME)))
        self.assertEqual(os.path.normcase(kwargs["cwd"]), os.path.normcase(str(self.gfu.resolve())))
        data = json.loads((self.gfu / "fps_config.json").read_text(encoding="utf-8"))
        self.assertEqual(data["FPSTarget"], 144)
        self.assertTrue(data["AutoStart"])
        self.assertEqual(pathlib.Path(data["GamePath"]).resolve(), self.game.resolve())

    def test_missing_gfu_does_not_fall_back_to_exh(self):
        with patch.object(gfulib, "find_gfu_dir", return_value=None), patch.object(web_mod.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ValueError, "GFU"):
                self.app.launch_game(local=True)
        popen.assert_not_called()

    def test_gfu_popen_failure_is_reported(self):
        with patch.object(web_mod.subprocess, "Popen", side_effect=OSError("拒绝访问")):
            with self.assertRaisesRegex(ValueError, "启动原神失败"):
                self.app.launch_game(local=True)
        self.assertEqual(self.app.launch_policy.status()["effective_backend"], "gfu")

    def test_settings_update_launch_backend_and_gfu_fps(self):
        result = self.app.update_desktop_settings({"launch_backend": "exh", "gfu_fps": 90}, local=True)
        self.assertEqual(result["launch_backend_preference"], "exh")
        self.assertEqual(result["gfu_fps"], 90)
        persisted = load_config(self.config_path)["desktop"]
        self.assertEqual(persisted["launch_backend"], "exh")
        self.assertEqual(persisted["gfu_fps"], 90)
        with self.assertRaisesRegex(ValueError, "启动后端"):
            self.app.update_desktop_settings({"launch_backend": "bad"}, local=True)
        with self.assertRaisesRegex(ValueError, "1–1000"):
            self.app.update_desktop_settings({"gfu_fps": 0}, local=True)


if __name__ == "__main__":
    unittest.main()
