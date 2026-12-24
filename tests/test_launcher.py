# -*- coding: utf-8 -*-
"""桌面本地回环入口回归：独立浏览器 Web UI 已移除，桌面内嵌界面仍使用本地 URL。"""

from __future__ import annotations

import contextlib
import io
import pathlib
import unittest

from momolauncher import cli
from momolauncher.service import web

ROOT = pathlib.Path(__file__).resolve().parents[1]


class LocalAppUrlTests(unittest.TestCase):
    def test_loopback_hosts_are_formatted_as_local_urls(self):
        self.assertEqual(web.local_app_url("127.0.0.1", 5890), "http://127.0.0.1:5890")
        self.assertEqual(web.local_app_url("localhost", 5891), "http://localhost:5891")
        self.assertEqual(web.local_app_url(" 127.0.0.1 ", 5892), "http://127.0.0.1:5892")

    def test_ipv6_loopback_host_is_bracketed(self):
        self.assertEqual(web.local_app_url("::1", 5890), "http://[::1]:5890")
        self.assertEqual(web.local_app_url("[::1]", 5890), "http://[::1]:5890")


class RemovedWebConsoleSymbolsTests(unittest.TestCase):
    def test_browser_and_password_helpers_are_gone_from_module(self):
        for name in (
            "serve",
            "open_browser_when_ready",
            "web_console_url",
            "hash_password",
            "is_hashed_password",
            "check_password",
            "is_external_host",
            "AUTH_COOKIE",
            "WebConsoleHTTPServer",
            "webbrowser",
        ):
            with self.subTest(name=name):
                self.assertFalse(hasattr(web, name), f"web.{name} 应已随独立 Web 控制台移除")

    def test_webapp_password_auth_methods_are_gone(self):
        for name in (
            "need_auth",
            "password_is_set",
            "auth_status",
            "auth_setup",
            "auth_login",
            "_ensure_password_hashed",
            "_create_session",
            "_check_session",
            "_revoke_session",
        ):
            with self.subTest(name=name):
                self.assertFalse(hasattr(web.WebApp, name), f"WebApp.{name} 应已移除")

    def test_handler_has_no_password_cookie_auth_helpers(self):
        for name in ("_is_authenticated", "_get_cookie"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(web.Handler, name), f"Handler.{name} 应已移除")

    def test_local_http_server_symbols_remain(self):
        self.assertTrue(hasattr(web, "LocalHTTPServer"))
        self.assertTrue(hasattr(web, "create_server"))
        self.assertTrue(hasattr(web, "local_app_url"))


class RemovedServeCliTests(unittest.TestCase):
    def test_serve_subcommand_and_browser_flags_are_rejected(self):
        parser = cli.build_parser()
        for argv in (
            ["serve"],
            ["serve", "--open-browser"],
            ["serve", "--open"],
            ["serve", "--host", "0.0.0.0", "--port", "5891"],
            ["note", "--open"],
        ):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    parser.parse_args(argv)
                self.assertEqual(caught.exception.code, 2)

    def test_command_serve_is_not_exported(self):
        self.assertFalse(hasattr(cli, "command_serve"))

    def test_retained_cli_commands_still_parse(self):
        parser = cli.build_parser()
        note_args = parser.parse_args(["note", "--json"])
        self.assertEqual(note_args.command, "note")
        self.assertTrue(note_args.json)
        update_args = parser.parse_args(["update", "--check"])
        self.assertEqual(update_args.command, "update")
        self.assertTrue(update_args.check)


class RunBatchRemovalTests(unittest.TestCase):
    def test_run_bat_is_removed(self):
        self.assertFalse((ROOT / "run.bat").exists(), "源码模式的浏览器启动脚本 run.bat 应已移除")


if __name__ == "__main__":
    unittest.main()
