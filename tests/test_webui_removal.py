# -*- coding: utf-8 -*-
"""12242：独立浏览器 Web UI 已移除，桌面内嵌界面与本地回环 API 保留。

用户的边界是「移除 Web UI 不能影响桌面端」。桌面端本身就是 WebView2 加载本地
``momolauncher/webui/`` 与 ``service/web.py``，因此完整删除这些会让桌面端白屏；
本文件锁定真正安全移除的部分：serve/--open-browser/run.bat、外网监听、密码认证、
旧 web 配置与前端登录遮罩，同时确保桌面内嵌 UI 仍被保留和打包。
"""

from __future__ import annotations

import pathlib
import unittest
from unittest.mock import patch

import yaml

from momolauncher import cli
from momolauncher.core.config import DEFAULT_CONFIG, normalize_config
from momolauncher.service import web as web_mod
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBUI = ROOT / "momolauncher" / "webui"


class BrowserWebUiRemovedTests(unittest.TestCase):
    def test_run_bat_and_serve_entry_are_gone(self):
        self.assertFalse((ROOT / "run.bat").exists())
        parser = cli.build_parser()
        sub = next(action for action in parser._actions if getattr(action, "choices", None))
        self.assertNotIn("serve", sub.choices)
        for command in ("init", "login", "run", "show", "note", "daily-note", "update"):
            self.assertIn(command, sub.choices)
        for argv in (["serve"], ["serve", "--open-browser"], ["--open"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), patch("sys.stderr"):
                parser.parse_args(argv)

    def test_web_module_has_no_browser_launcher_or_password_auth(self):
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
        ):
            self.assertFalse(hasattr(web_mod, name), name)
        self.assertTrue(hasattr(web_mod, "local_app_url"))
        self.assertTrue(hasattr(web_mod, "LocalHTTPServer"))
        source = (ROOT / "momolauncher" / "service" / "web.py").read_text(encoding="utf-8")
        for needle in (
            "import webbrowser",
            "/api/auth/status",
            "/api/auth/setup",
            "/api/auth/login",
            "def auth_login",
            "def auth_setup",
            "_is_authenticated",
            "AUTH_COOKIE",
            "Set-Cookie",
            "def serve(",
            "open_browser_when_ready",
            "def web_console_url",
        ):
            self.assertNotIn(needle, source, f"web.py 仍残留浏览器 Web UI 组件: {needle}")
        self.assertIn("仅允许本机访问", source)
        self.assertIn("def _require_local", source)
        self.assertIn("def local_app_url", source)

    def test_local_server_and_app_only_accept_loopback(self):
        self.assertEqual(web_mod.local_app_url("127.0.0.1", 1234), "http://127.0.0.1:1234")
        for host in ("0.0.0.0", "::", "", "192.168.1.20", "example.com"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
                web_mod.create_server(host, 0)
            with self.subTest(app_host=host), self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
                WebApp(ROOT / "config.yaml", host=host, port=0)

    def test_frontend_has_no_auth_ui_and_starts_directly(self):
        js = (WEBUI / "app.js").read_text(encoding="utf-8")
        css = (WEBUI / "app.css").read_text(encoding="utf-8")
        html = (WEBUI / "index.html").read_text(encoding="utf-8")
        for needle in (
            "authOverlay",
            "auth-overlay",
            "auth-card",
            "showAuthPage",
            "checkAuthAndInit",
            "isAuthError",
            "/api/auth/",
            "need_auth",
            "password_set",
            "showAuthPage",
            "浏览器版",
            "浏览器模式",
            "浏览器控制台",
            "Web 控制台",
        ):
            self.assertNotIn(needle, js + css + html, f"前端仍残留浏览器 Web UI/认证: {needle}")
        self.assertIn("\nstartApp();\n", js)
        self.assertNotIn("checkAuthAndInit();", js)

    def test_old_web_config_is_dropped_and_example_has_none(self):
        self.assertNotIn("web", DEFAULT_CONFIG)
        cfg = {
            "accounts": [],
            "web": {"host": "0.0.0.0", "port": 5890, "password": "legacy-hash"},
            "desktop": {"close_behavior": "exit"},
        }
        normalize_config(cfg)
        self.assertNotIn("web", cfg)
        example = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("web", example)

    def test_desktop_embedded_ui_is_kept_and_packaged(self):
        for rel in ("index.html", "app.js", "app.css", "shop.js"):
            self.assertTrue((WEBUI / rel).is_file(), rel)
        desktop = (ROOT / "momolauncher" / "desktop" / "app.py").read_text(encoding="utf-8")
        self.assertIn("web_module.WebApp(self.config_path, \"127.0.0.1\", port)", desktop)
        self.assertIn("web_module.create_server(\"127.0.0.1\", port)", desktop)
        self.assertIn("web_module.local_app_url(\"127.0.0.1\", actual_port)", desktop)
        self.assertIn("web_app.quit_callback = self._quit_for_update", desktop)
        self.assertIn("webview.create_window(", desktop)
        build = (ROOT / "packaging" / "build_windows.py").read_text(encoding="utf-8")
        self.assertIn("momolauncher/webui", build)

    def test_desktop_local_http_still_serves_ui(self):
        # 仅做静态检查，真实 HTTP/浏览器行为由 Playwright QA 覆盖。
        source = (ROOT / "momolauncher" / "service" / "web.py").read_text(encoding="utf-8")
        self.assertIn("WEB_ROOT = pathlib.Path(__file__).resolve().parents[1] / \"webui\"", source)
        self.assertIn("def serve_static(self, path: str)", source)
        self.assertIn("path == \"/api/config\"", source)
        self.assertIn("path == \"/api/status\"", source)
        self.assertIn("path == \"/api/desktop/settings\"", source)
        self.assertIn("path == \"/api/update/install\"", source)


if __name__ == "__main__":
    unittest.main()
