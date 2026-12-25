# -*- coding: utf-8 -*-
"""Ex_M 隐藏控制台输出：解码/清理、快照状态机、启动信息 HTTP 接口与 cmd 重定向。"""

from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from momolauncher.service.launch_feedback import (
    LaunchCapture,
    build_exm_launch_lines,
    build_exm_redirect_parameters,
    clean_launch_lines,
    decode_launch_output,
)
from momolauncher.service import web as web_mod
from tests.test_desktop_backend import _AppCase


class LaunchOutputDecodeTests(unittest.TestCase):
    def test_decodes_utf8_gbk_utf16_and_truncated_utf8_tail(self):
        text = "游戏目录：E:\\游戏\n加载中...\n加载完成\n"
        self.assertEqual(decode_launch_output(text.encode("utf-8")), text)
        self.assertEqual(decode_launch_output(text.encode("gbk")), text)
        self.assertEqual(decode_launch_output(text.encode("utf-16")), text)
        self.assertEqual(decode_launch_output("游戏".encode("utf-8")[:-1]), "游")
        self.assertEqual(decode_launch_output(b""), "")

    def test_cleans_ansi_controls_blank_lines_and_limits(self):
        raw = "\x1b[36m游戏目录：C:\\A\x1b[0m\r\n\r\n 加载中...\x00\n加载完成\t\n"
        self.assertEqual(
            clean_launch_lines(raw),
            ["游戏目录：C:\\A", "加载中...", "加载完成"],
        )
        long_line = clean_launch_lines("字" * 600)[0]
        self.assertEqual(len(long_line), 512)
        self.assertTrue(long_line.endswith("…"))
        many = clean_launch_lines("\n".join(f"行{i}" for i in range(60)))
        self.assertEqual(len(many), 24)
        self.assertEqual(many[0], "行0")
        self.assertEqual(many[-1], "行59")
        self.assertIn("已省略部分输出", many[12])


class LaunchCaptureSnapshotTests(unittest.TestCase):
    def test_waiting_running_ready_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            capture = LaunchCapture(backend="exh", work_root=root)
            try:
                self.assertEqual(
                    capture.snapshot(),
                    {"backend": "exh", "state": "waiting", "lines": []},
                )
                capture.log_path.write_bytes("游戏目录：E:\\Games\\原神\n加载中...\n".encode("gbk"))
                snap = capture.snapshot()
                self.assertEqual(snap["state"], "running")
                self.assertEqual(snap["lines"], ["游戏目录：E:\\Games\\原神", "加载中..."])
                with capture.log_path.open("ab") as handle:
                    handle.write("加载完成\n".encode("gbk"))
                snap = capture.snapshot()
                self.assertEqual(snap["state"], "ready")
                self.assertEqual(snap["lines"][-1], "加载完成")
                self.assertEqual(snap["backend"], "exh")
                self.assertTrue(capture.workdir.is_dir())
            finally:
                capture.cleanup()
            self.assertFalse(capture.workdir.exists())

    def test_snapshot_survives_missing_or_unreadable_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            capture = LaunchCapture(work_root=pathlib.Path(tmp))
            try:
                capture.log_path.unlink(missing_ok=True)
                self.assertEqual(capture.snapshot()["state"], "waiting")
                with patch.object(pathlib.Path, "open", side_effect=PermissionError("denied")):
                    self.assertEqual(capture.snapshot()["state"], "waiting")
            finally:
                capture.cleanup()

    def test_fallback_lines_show_until_real_output_arrives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fallback = build_exm_launch_lines(
                r"E:\Games\A & B\Genshin Game\YuanShen.exe",
                r"C:\App\ex_m\Release",
            )
            self.assertEqual(
                fallback,
                [
                    "游戏目录：E:\\Games\\A & B\\Genshin Game\\",
                    r"游戏路径：E:\Games\A & B\Genshin Game\YuanShen.exe",
                    r"当前目录：C:\App\ex_m\Release",
                    "加载中...",
                ],
            )
            capture = LaunchCapture(work_root=root, fallback_lines=fallback)
            try:
                snap = capture.snapshot()
                self.assertEqual(snap["state"], "running")
                self.assertEqual(snap["lines"], fallback)
                capture.log_path.write_bytes("真实输出：可读取\n加载完成\n".encode("utf-8"))
                snap = capture.snapshot()
                self.assertEqual(snap["state"], "ready")
                self.assertEqual(snap["lines"], ["真实输出：可读取", "加载完成"])
            finally:
                capture.cleanup()


class LaunchInfoHttpTests(_AppCase):
    def tearDown(self):
        if getattr(self.app, "_launch_capture", None) is not None:
            self.app._clear_launch_capture()
        super().tearDown()

    def test_launch_info_route_defaults_idle_and_reads_capture(self):
        self.start_server()
        status, body = self.request("/api/desktop/launch-info")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"launch": {"backend": "", "state": "idle", "lines": []}})
        capture = LaunchCapture(backend="exh", work_root=self.root)
        self.app._launch_capture = capture
        capture.log_path.write_bytes("游戏路径：E:\\Games\\YuanShen.exe\n加载完成\n".encode("gbk"))
        status, body = self.request("/api/desktop/launch-info")
        self.assertEqual(status, 200)
        self.assertEqual(body["launch"]["state"], "ready")
        self.assertEqual(body["launch"]["backend"], "exh")
        self.assertEqual(
            body["launch"]["lines"],
            ["游戏路径：E:\\Games\\YuanShen.exe", "加载完成"],
        )

    def test_launch_info_route_is_loopback_only(self):
        self.start_server()
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            status, body = self.request("/api/desktop/launch-info")
        self.assertEqual(status, 403)
        self.assertEqual(body, {"ok": False, "error": "仅允许本机访问"})


@unittest.skipUnless(os.name == "nt", "cmd.exe / 重定向仅在 Windows 上")
class ExmRedirectCommandTests(unittest.TestCase):
    def test_redirect_parameters_capture_output_from_paths_with_spaces_and_ampersand(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "dir & space"
            root.mkdir(parents=True)
            loader = root / "fake loader.cmd"
            loader.write_text(
                "@echo off\r\necho 游戏目录：测试路径\r\necho 加载完成\r\n",
                encoding="mbcs",
            )
            output = root / "launch out.log"
            params = build_exm_redirect_parameters(loader, output)
            cmd_exe = os.environ.get("ComSpec") or "cmd.exe"
            completed = subprocess.run(
                f'"{cmd_exe}" {params}',
                cwd=str(root),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=10,
            )
            self.assertEqual(completed.returncode, 0)
            self.assertIn("加载完成", decode_launch_output(output.read_bytes()))
            self.assertIn("游戏目录", decode_launch_output(output.read_bytes()))

    def test_redirect_parameters_reject_quotes(self):
        with self.assertRaises(ValueError):
            build_exm_redirect_parameters(pathlib.Path('bad"name.exe'), pathlib.Path("out.log"))


if __name__ == "__main__":
    unittest.main()
