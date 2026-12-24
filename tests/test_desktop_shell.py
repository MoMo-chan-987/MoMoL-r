# -*- coding: utf-8 -*-
"""桌面壳纯逻辑测试：窗口几何、单实例 IPC、外链 API、入口分发。"""

from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main as entry
from momolauncher.desktop import app as desktop_app
from momolauncher.desktop.app import DesktopJsApi, data_root, resolve_geometry, resource_root
from momolauncher.desktop.single_instance import SingleInstance


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)

    def test_default_geometry_centered_in_work_area(self):
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1920, 1040)):
            geometry = resolve_geometry(self.dir)
        # 首次启动外框与官方启动器实测一致（1295×727）；客户区约 1280×690（保留原生标题栏）。
        self.assertEqual(geometry["width"], 1295)
        self.assertEqual(geometry["height"], 727)
        self.assertEqual(geometry["x"], 312)
        self.assertEqual(geometry["y"], 156)

    def test_saved_geometry_restored_and_clamped(self):
        (self.dir / "desktop-state.json").write_text(
            json.dumps({"width": 1500, "height": 900, "x": 100, "y": 60}), encoding="utf-8"
        )
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1920, 1040)):
            geometry = resolve_geometry(self.dir)
        self.assertEqual(geometry, {"width": 1500, "height": 900, "x": 100, "y": 60})

    def test_offscreen_position_is_recentered(self):
        (self.dir / "desktop-state.json").write_text(
            json.dumps({"width": 1280, "height": 820, "x": 9000, "y": 9000}), encoding="utf-8"
        )
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1920, 1040)):
            geometry = resolve_geometry(self.dir)
        self.assertEqual(geometry["x"], 320)
        self.assertEqual(geometry["y"], 110)

    def test_oversized_and_bad_values_are_bounded(self):
        (self.dir / "desktop-state.json").write_text(
            json.dumps({"width": 99999, "height": 10, "x": "bad", "y": None}), encoding="utf-8"
        )
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1920, 1040)):
            geometry = resolve_geometry(self.dir)
        self.assertEqual(geometry["width"], 1920)
        self.assertEqual(geometry["height"], desktop_app.MIN_HEIGHT)
        self.assertEqual(geometry["x"], 0)

    def test_small_screen_defaults_fit_work_area(self):
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1024, 720)):
            geometry = resolve_geometry(self.dir)
        self.assertLessEqual(geometry["width"], 1024)
        self.assertLessEqual(geometry["height"], 720)
        self.assertGreaterEqual(geometry["width"], desktop_app.MIN_WIDTH)
        self.assertGreaterEqual(geometry["height"], desktop_app.MIN_HEIGHT)

    def test_corrupt_state_file_is_ignored(self):
        (self.dir / "desktop-state.json").write_text("{not json", encoding="utf-8")
        with patch.object(desktop_app, "_work_area", return_value=(0, 0, 1920, 1040)):
            geometry = resolve_geometry(self.dir)
        self.assertEqual((geometry["width"], geometry["height"]), (1295, 727))


class DataRootTests(unittest.TestCase):
    def test_frozen_data_root_is_exe_directory(self):
        with (
            patch.object(desktop_app.sys, "frozen", True, create=True),
            patch.object(desktop_app.sys, "executable", r"D:\Apps\MoMoLauncher\MoMoLauncher.exe"),
        ):
            self.assertEqual(data_root(), pathlib.Path(r"D:\Apps\MoMoLauncher"))

    def test_source_data_root_is_project_root(self):
        with patch.object(desktop_app.sys, "frozen", False, create=True):
            self.assertEqual(data_root(), resource_root())
            self.assertTrue((data_root() / "main.py").is_file())


class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self.primary = SingleInstance(self.dir)
        self.called = threading.Event()

    def tearDown(self):
        try:
            self.primary.close()
        except Exception:
            pass

    def test_control_server_writes_ipc_and_accepts_show(self):
        self.primary.start_control_server(self.called.set)
        self.assertTrue(self.primary.ipc_path.exists())
        payload = json.loads(self.primary.ipc_path.read_text(encoding="utf-8"))
        self.assertGreater(payload["port"], 0)
        self.assertTrue(payload["token"])
        secondary = SingleInstance(self.dir)
        self.assertTrue(secondary.notify_primary(timeout=2.0))
        self.assertTrue(self.called.wait(2.0))
        self.primary.close()
        self.assertFalse(self.primary.ipc_path.exists())
        with patch("momolauncher.desktop.single_instance.activate_window_by_handle", return_value=False):
            self.assertFalse(secondary.notify_primary(timeout=0.4))

    def test_invalid_token_is_rejected_without_callback(self):
        self.primary.start_control_server(self.called.set)
        payload = json.loads(self.primary.ipc_path.read_text(encoding="utf-8"))
        import socket

        with socket.create_connection(("127.0.0.1", payload["port"]), timeout=2) as conn:
            conn.sendall(b'{"token":"wrong","action":"show"}\n')
            reply = conn.recv(512)
        self.assertIn(b'"ok": false', reply)
        self.assertFalse(self.called.wait(0.3))


class JsApiTests(unittest.TestCase):
    def setUp(self):
        self.shell = SimpleNamespace(logs=[], _log=lambda *a, **k: self.shell.logs.append(a))
        self.api = DesktopJsApi(self.shell)

    def test_external_https_opens_system_browser(self):
        with patch.object(desktop_app.webbrowser, "open", return_value=True) as opener:
            result = self.api.open_external("https://github.com/MoMo-chan-987/MoMoL-r")
        self.assertTrue(result)
        opener.assert_called_once()
        self.assertIn("github.com", opener.call_args.args[0])

    def test_non_http_scheme_rejected(self):
        for url in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "", "ftp://example.com/a"):
            with self.subTest(url=url), patch.object(desktop_app.webbrowser, "open") as opener:
                self.assertFalse(self.api.open_external(url))
                opener.assert_not_called()

    def test_browser_exception_returns_false(self):
        with patch.object(desktop_app.webbrowser, "open", side_effect=RuntimeError("no browser")):
            self.assertFalse(self.api.open_external("https://example.com/"))
        self.assertTrue(self.shell.logs)


class EntrypointTests(unittest.TestCase):
    def test_no_args_dispatches_to_desktop(self):
        with patch("momolauncher.desktop.app.run_desktop", return_value=0) as desktop:
            code = entry.main([])
        self.assertEqual(code, 0)
        desktop.assert_called_once_with(autostart=False)

    def test_autostart_flag_dispatches_to_desktop(self):
        with patch("momolauncher.desktop.app.run_desktop", return_value=0) as desktop:
            code = entry.main(["--autostart"])
        self.assertEqual(code, 0)
        desktop.assert_called_once_with(autostart=True)

    def test_desktop_subcommand_dispatches_to_desktop(self):
        with patch("momolauncher.desktop.app.run_desktop", return_value=0) as desktop:
            code = entry.main(["desktop"])
        self.assertEqual(code, 0)
        desktop.assert_called_once_with(autostart=False)

    def test_cli_commands_dispatch_to_cli(self):
        with patch("momolauncher.cli.main", return_value=0) as cli_main:
            code = entry.main(["note", "--json"])
        self.assertEqual(code, 0)
        cli_main.assert_called_once_with(["note", "--json"])

    def test_frozen_cli_gets_exe_dir_config(self):
        with (
            patch.object(entry, "_is_frozen", return_value=True),
            patch.object(entry, "_app_dir", return_value=pathlib.Path(r"D:\Fake\MoMoLauncher")),
            patch.object(entry.os, "chdir"),
            patch.object(entry, "_attach_parent_console"),
            patch.object(entry, "_ensure_std_streams"),
            patch("momolauncher.cli.main", return_value=0) as cli_main,
        ):
            entry.main(["note", "--json"])
        args = cli_main.call_args.args[0]
        self.assertEqual(args[:2], ["-c", r"D:\Fake\MoMoLauncher\config.yaml"])
        self.assertEqual(args[2:], ["note", "--json"])

    def test_frozen_cli_respects_explicit_config(self):
        with (
            patch.object(entry, "_is_frozen", return_value=True),
            patch.object(entry, "_app_dir", return_value=pathlib.Path(r"D:\Fake\MoMoLauncher")),
            patch.object(entry.os, "chdir"),
            patch.object(entry, "_attach_parent_console"),
            patch.object(entry, "_ensure_std_streams"),
            patch("momolauncher.cli.main", return_value=0) as cli_main,
        ):
            entry.main(["-c", "custom.yaml", "note"])
        self.assertEqual(cli_main.call_args.args[0], ["-c", "custom.yaml", "note"])


if __name__ == "__main__":
    unittest.main()
