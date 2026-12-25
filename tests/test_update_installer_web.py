# -*- coding: utf-8 -*-
"""一键更新 HTTP 契约：状态字段、未安装/未检查/忙碌/错误、安装状态查询、桌面退出回调。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from momolauncher import __version__
from momolauncher.desktop.app import DesktopApp
from momolauncher.service.update_installer import (
    UpdateInstallBusy,
    UpdateInstallError,
    UpdateInstallNotCancellable,
)
from tests.test_desktop_backend import _AppCase

CHECK = {
    "has_update": True,
    "current": "12242",
    "latest": "12243",
    "download_url": "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12243/MoMoLauncher-Setup-12243.exe",
    "checksum_url": "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12243/SHA256SUMS.txt",
}


class FakeInstaller:
    def __init__(self):
        self.supported = True
        self.start_error: Exception | None = None
        self.cancel_error: Exception | None = None
        self.cancel_calls = 0
        self.started_with = None
        self.state = {
            "status": "idle",
            "latest": "",
            "progress": 0,
            "downloaded": 0,
            "total": 0,
            "message": "",
            "error": "",
        }

    def start(self, check):
        self.started_with = dict(check)
        if self.start_error is not None:
            raise self.start_error
        self.state = {
            **self.state,
            "status": "downloading",
            "latest": str(check.get("latest") or ""),
            "message": "正在下载更新包…",
        }
        return dict(self.state)

    def status(self):
        return dict(self.state)

    def cancel(self):
        self.cancel_calls += 1
        if self.cancel_error is not None:
            raise self.cancel_error
        if self.state["status"] == "downloading":
            self.state = {**self.state, "status": "cancelling", "message": "正在取消下载…"}
        return dict(self.state)


class UpdateInstallHttpTests(_AppCase):
    def test_status_includes_install_fields_in_source_mode(self):
        self.start_server()
        status, body = self.request("/api/update/status")
        self.assertEqual(status, 200)
        self.assertIs(body["install_supported"], False)
        self.assertEqual(body["install"]["status"], "idle")
        for key in ("latest", "progress", "downloaded", "total", "message", "error"):
            self.assertIn(key, body["install"])
        self.assertEqual(body["local"]["version"], __version__)

    def test_source_mode_install_is_rejected(self):
        self.start_server()
        status, body = self.request("/api/update/install", {})
        self.assertEqual(status, 400)
        self.assertIn("只有安装版", body["error"])
        status, body = self.request("/api/update/install-status")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "idle")

    def test_install_requires_fresh_check_and_then_starts(self):
        fake = FakeInstaller()
        self.app.update_installer = fake
        self.start_server()
        status, body = self.request("/api/update/install", {})
        self.assertEqual(status, 400)
        self.assertIn("检查更新", body["error"])
        self.app.update_state["check"] = dict(CHECK)
        status, body = self.request("/api/update/install", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "downloading")
        self.assertEqual(body["latest"], "12243")
        self.assertEqual(fake.started_with["latest"], "12243")
        self.assertEqual(fake.started_with["checksum_url"], CHECK["checksum_url"])
        status, body = self.request("/api/update/install-status")
        self.assertEqual((status, body["status"], body["latest"]), (200, "downloading", "12243"))

    def test_busy_returns_409_and_errors_400(self):
        fake = FakeInstaller()
        self.app.update_installer = fake
        self.app.update_state["check"] = dict(CHECK)
        self.start_server()
        fake.start_error = UpdateInstallBusy("更新正在进行中，请稍候")
        status, body = self.request("/api/update/install", {})
        self.assertEqual(status, 409)
        self.assertIn("正在进行中", body["error"])
        fake.start_error = UpdateInstallError("更新包 SHA-256 校验失败")
        status, body = self.request("/api/update/install", {})
        self.assertEqual(status, 400)
        self.assertIn("SHA-256", body["error"])

    def test_status_reflects_install_progress_and_error_state(self):
        fake = FakeInstaller()
        self.app.update_installer = fake
        self.start_server()
        fake.state = {
            "status": "downloading",
            "latest": "12243",
            "progress": 42,
            "downloaded": 20_000_000,
            "total": 45_000_000,
            "message": "正在下载更新包… 42%",
            "error": "",
        }
        status, body = self.request("/api/update/status")
        self.assertEqual(status, 200)
        self.assertTrue(body["install_supported"])
        self.assertEqual(body["install"]["progress"], 42)
        self.assertEqual(body["install"]["downloaded"], 20_000_000)
        fake.state = {**fake.state, "status": "error", "error": "校验失败", "message": "校验失败"}
        status, body = self.request("/api/update/install-status")
        self.assertEqual((status, body["status"], body["error"]), (200, "error", "校验失败"))

    def test_cancel_download_returns_cancelling_and_status_then_cancelled(self):
        fake = FakeInstaller()
        self.app.update_installer = fake
        self.start_server()
        fake.state = {
            **fake.state,
            "status": "downloading",
            "latest": "12243",
            "progress": 42,
            "message": "正在下载更新包… 42%",
        }
        status, body = self.request("/api/update/install/cancel", {})
        self.assertEqual((status, body["ok"], body["status"]), (200, True, "cancelling"))
        self.assertEqual(body["message"], "正在取消下载…")
        self.assertEqual(fake.cancel_calls, 1)
        fake.state = {**fake.state, "status": "cancelled", "message": "已取消下载更新包"}
        status, body = self.request("/api/update/install-status")
        self.assertEqual((status, body["status"], body["message"]), (200, "cancelled", "已取消下载更新包"))

    def test_cancel_after_download_phase_returns_409(self):
        fake = FakeInstaller()
        self.app.update_installer = fake
        self.start_server()
        fake.state = {**fake.state, "status": "verifying", "latest": "12243"}
        fake.cancel_error = UpdateInstallNotCancellable("更新包已下载完成，无法取消下载")
        status, body = self.request("/api/update/install/cancel", {})
        self.assertEqual(status, 409)
        self.assertIn("无法取消", body["error"])
        self.assertEqual(fake.cancel_calls, 1)
        self.assertEqual(fake.state["status"], "verifying")


class DesktopUpdateQuitTests(unittest.TestCase):
    def test_quit_for_update_destroys_window_without_close_behavior(self):
        events = []
        shell = DesktopApp.__new__(DesktopApp)
        shell._exiting = False
        shell._window = SimpleNamespace(destroy=lambda: events.append("destroy"))
        shell._log = lambda message, component="desktop": events.append(("log", message))
        shell._save_geometry = lambda: events.append("geometry")
        shell._quit_for_update()
        self.assertTrue(shell._exiting)
        self.assertIn("geometry", events)
        self.assertIn("destroy", events)
        self.assertTrue(any(isinstance(item, tuple) and "一键更新" in item[1] for item in events))
        # 重复调用幂等
        shell._quit_for_update()
        self.assertEqual(events.count("destroy"), 1)

    def test_webapp_quit_for_update_prefers_desktop_callback(self):
        from momolauncher.service.web import WebApp

        app = WebApp.__new__(WebApp)
        calls = []
        app.quit_callback = lambda: calls.append("desktop")
        app.log = lambda *a, **k: None
        app._quit_for_update()
        self.assertEqual(calls, ["desktop"])


if __name__ == "__main__":
    unittest.main()
