# -*- coding: utf-8 -*-
"""GitHub Releases 更新检查测试（全离线：mock httpx / 后台线程不联网）。

覆盖：
* 常量（新仓库 MoMo-chan-987/MoMoL-r）、版本解析与比较；
* Release payload → check 结构（has_update / latest / 下载地址 / notes 截断 / published）；
* fetch_latest_release 的请求头、短超时与各类失败（404、限流、HTTP 错误、超时、坏 JSON）；
* WebApp update_status / check_update / update_apply 状态机与缓存；
* HTTP 路由 /api/update/status、/api/update/check、/api/update/apply；
* 后台检查线程（check_on_start 开关、只记日志/状态）；
* CLI `update [--check]` 精简后的输出与退出码。
"""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import httpx

from momolauncher import __version__
from momolauncher import cli as cli_mod
from momolauncher.core import updater
from momolauncher.core.config import load_config, save_config
from momolauncher.core.updater import UpdateError
from momolauncher.service import web as web_mod
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
RELEASE_TAG = "v12242"
HTML_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases/tag/v12242"
SETUP_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12242/MoMoLauncher-Setup-12242.exe"
CHECKSUM_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12242/SHA256SUMS.txt"


def release_payload(**overrides) -> dict:
    payload = {
        "tag_name": RELEASE_TAG,
        "name": "MoMoLauncher v12242",
        "body": "## 更新内容\n- 修复若干问题\n- 新增桌面设置面板",
        "published_at": "2026-12-23T08:00:00Z",
        "html_url": HTML_URL,
        "draft": False,
        "prerelease": False,
        "assets": [
            {"name": "MoMoLauncher-Source-12242.zip", "browser_download_url": "https://example.invalid/source.zip"},
            {"name": "MoMoLauncher-Setup-12242.exe", "browser_download_url": SETUP_URL},
            {"name": "MoMoLauncher-portable-12242.exe", "browser_download_url": "https://example.invalid/portable.exe"},
            {"name": "SHA256SUMS.txt", "browser_download_url": CHECKSUM_URL},
        ],
    }
    payload.update(overrides)
    return payload


def http_response(status: int = 200, payload=None, headers: dict | None = None, content: bytes | None = None) -> httpx.Response:
    request = httpx.Request("GET", updater.LATEST_RELEASE_API)
    if content is not None:
        return httpx.Response(status, content=content, headers=headers or {}, request=request)
    return httpx.Response(status, json=payload, headers=headers or {}, request=request)


def check_payload(**overrides) -> dict:
    data = updater.parse_release(release_payload(), current_version="12241")
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# 常量与版本
# ---------------------------------------------------------------------------
class ConstantsAndVersionTests(unittest.TestCase):
    def test_release_constants(self):
        self.assertEqual(updater.GITHUB_OWNER, "MoMo-chan-987")
        self.assertEqual(updater.GITHUB_REPO_NAME, "MoMoL-r")
        self.assertEqual(updater.GITHUB_REPO, "MoMo-chan-987/MoMoL-r")
        self.assertEqual(updater.GITHUB_BRANCH, "main")
        self.assertEqual(updater.RELEASE_URL, "https://github.com/MoMo-chan-987/MoMoL-r/releases")
        self.assertEqual(
            updater.LATEST_RELEASE_API,
            "https://api.github.com/repos/MoMo-chan-987/MoMoL-r/releases/latest",
        )
        # 旧的 git / GHCR / Docker 更新常量与函数已删除
        for name in (
            "GHCR_DEFAULT_IMAGE", "DEFAULT_GHCR_MIRROR", "GITHUB_ATOM_URL", "GITHUB_API_COMMIT_URL",
            "DOCKER_SOCKET_PATH", "apply_update", "apply_git_update", "apply_docker_update",
            "apply_archive_update", "normalize_github_mirror", "normalize_ghcr_mirror", "fetch_remote_commits",
        ):
            self.assertFalse(hasattr(updater, name), name)

    def test_current_version_comes_from_package(self):
        self.assertEqual(updater.get_current_version(), __version__)
        self.assertEqual(updater.get_current_version(), "12241")

    def test_parse_version_and_semver_compare(self):
        self.assertEqual(updater.parse_version("v12242"), (12242, 0, 0))
        self.assertEqual(updater.parse_version("1.10.3"), (1, 10, 3))
        self.assertGreater(updater.parse_version("v1.10.0"), updater.parse_version("1.9.9"))
        self.assertLess(updater.parse_version("v0.1.9"), updater.parse_version("12242"))
        self.assertEqual(updater.parse_version("v12242"), updater.parse_version("12242"))
        self.assertEqual(updater.parse_version("v12242-beta.1"), (12242, 0, 0))
        for bad in ("", None, "latest", "v0.2", "12242.1", "abc"):
            with self.subTest(bad=bad), self.assertRaises(UpdateError):
                updater.parse_version(bad)

    def test_normalize_version(self):
        self.assertEqual(updater.normalize_version("v12242"), "12242")
        self.assertEqual(updater.normalize_version(" 12242 "), "12242")
        self.assertEqual(updater.normalize_version("v12242-rc1"), "12242")
        self.assertEqual(updater.normalize_version(""), "")

    def test_local_version_info_modes(self):
        with patch.dict("os.environ", {}, clear=False):
            import os

            env = {k: v for k, v in os.environ.items() if k != "MOMOLAUNCHER_DESKTOP"}
            with patch.dict(os.environ, env, clear=True):
                info = updater.local_version_info()
                self.assertEqual(info, {"version": "12241", "mode": "browser", "repo": "MoMo-chan-987/MoMoL-r"})
        with patch.dict("os.environ", {"MOMOLAUNCHER_DESKTOP": "1"}):
            self.assertEqual(updater.local_version_info()["mode"], "desktop")


# ---------------------------------------------------------------------------
# parse_release
# ---------------------------------------------------------------------------
class ParseReleaseTests(unittest.TestCase):
    def test_has_update_true_and_full_shape(self):
        check = updater.parse_release(release_payload(), current_version="12241")
        self.assertEqual(
            set(check),
            {
                "has_update", "current", "latest", "release_name", "published_at", "html_url",
                "release_url", "download_url", "checksum_url", "notes", "published",
            },
        )
        self.assertIs(check["has_update"], True)
        self.assertEqual(check["current"], "12241")
        self.assertEqual(check["latest"], "12242")
        self.assertEqual(check["release_name"], "MoMoLauncher v12242")
        self.assertEqual(check["published_at"], "2026-12-23T08:00:00Z")
        self.assertEqual(check["html_url"], HTML_URL)
        self.assertEqual(check["release_url"], HTML_URL)
        self.assertEqual(check["download_url"], SETUP_URL)
        self.assertEqual(check["checksum_url"], CHECKSUM_URL)
        self.assertEqual(check["notes"], "## 更新内容\n- 修复若干问题\n- 新增桌面设置面板")
        self.assertIs(check["published"], True)

    def test_no_update_when_latest_equals_or_older(self):
        self.assertFalse(updater.parse_release(release_payload(tag_name="v12241"), current_version="12241")["has_update"])
        self.assertFalse(updater.parse_release(release_payload(tag_name="v0.0.9"), current_version="12241")["has_update"])
        self.assertTrue(updater.parse_release(release_payload(tag_name="v1.0.0"), current_version="0.99.99")["has_update"])
        self.assertEqual(updater.parse_release(release_payload(tag_name="v12241"), current_version="12241")["latest"], "12241")

    def test_default_current_version_used(self):
        check = updater.parse_release(release_payload())
        self.assertEqual(check["current"], "12241")
        self.assertIs(check["has_update"], True)

    def test_assets_prefer_setup_then_any_exe_then_html(self):
        portable_only = release_payload(assets=[
            {"name": "MoMoLauncher-Source.zip", "browser_download_url": "https://example.invalid/src.zip"},
            {"name": "MoMoLauncher-portable-12242.exe", "browser_download_url": "https://example.invalid/portable.exe"},
            {"name": "MoMoLauncher-Setup-12242.exe", "browser_download_url": SETUP_URL},
        ])
        self.assertEqual(updater.parse_release(portable_only)["download_url"], SETUP_URL)
        any_exe = release_payload(assets=[
            {"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"},
            {"name": "MoMoLauncher-12242.exe", "browser_download_url": "https://example.invalid/any.exe"},
        ])
        self.assertEqual(updater.parse_release(any_exe)["download_url"], "https://example.invalid/any.exe")
        no_exe = release_payload(assets=[
            {"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"},
            {"name": "build.zip", "browser_download_url": "https://example.invalid/build.zip"},
        ])
        self.assertEqual(updater.parse_release(no_exe)["download_url"], HTML_URL)
        self.assertEqual(updater.parse_release(no_exe)["checksum_url"], "")
        self.assertEqual(updater.parse_release(release_payload(assets=[]))["download_url"], HTML_URL)
        self.assertEqual(updater.parse_release(release_payload(assets=None))["download_url"], HTML_URL)
        self.assertEqual(updater.parse_release(release_payload(assets=None))["checksum_url"], "")
        # 校验文件缺失/命名不同：checksum_url 为空（一键更新会拒绝，转手动下载）
        no_checksum = release_payload(assets=[
            {"name": "MoMoLauncher-Setup-12242.exe", "browser_download_url": SETUP_URL},
            {"name": "not-a-sum.txt", "browser_download_url": "https://example.invalid/x.txt"},
        ])
        self.assertEqual(updater.parse_release(no_checksum)["checksum_url"], "")
        for checksum in (
            {"name": "sha256sums.txt", "browser_download_url": "https://example.invalid/sums"},
            {"name": "SHA256SUMS", "browser_download_url": "https://example.invalid/sums2"},
            {"name": "SHA256SUMS.txt", "url": "https://example.invalid/api-asset"},
        ):
            with self.subTest(checksum=checksum):
                payload = release_payload(assets=[checksum])
                self.assertEqual(updater.parse_release(payload)["checksum_url"], checksum.get("browser_download_url") or checksum["url"])
        installer = release_payload(assets=[
            {"name": "MoMoLauncher-12242.exe", "browser_download_url": "https://example.invalid/first.exe"},
            {"name": "MoMoLauncher-Installer-12242.exe", "browser_download_url": "https://example.invalid/installer.exe"},
        ])
        self.assertEqual(updater.parse_release(installer)["download_url"], "https://example.invalid/installer.exe")

    def test_notes_are_plain_and_truncated(self):
        long_body = "第一行\n" + ("很长的更新说明" * 500)
        check = updater.parse_release(release_payload(body=long_body, notes="ignored"))
        self.assertEqual(len(check["notes"]), updater.RELEASE_NOTES_MAX_CHARS)
        self.assertTrue(check["notes"].endswith("…"))
        self.assertTrue(check["notes"].startswith("第一行\n"))
        short = updater.parse_release(release_payload(body="  hello\r\nworld  "))["notes"]
        self.assertEqual(short, "hello\nworld")
        self.assertEqual(updater.parse_release(release_payload(body=None))["notes"], "")
        self.assertEqual(updater.parse_release(release_payload(body=123))["notes"], "123")

    def test_published_flag_and_fallbacks(self):
        self.assertFalse(updater.parse_release(release_payload(draft=True))["published"])
        self.assertFalse(updater.parse_release(release_payload(prerelease=True))["published"])
        # html_url 缺失时用 tag 拼出 Release 页面
        fallback = updater.parse_release(release_payload(html_url=""))
        self.assertEqual(fallback["html_url"], HTML_URL)
        self.assertEqual(fallback["release_url"], HTML_URL)
        # tag 没带 v 也可以；name 缺失时用默认标题
        bare = updater.parse_release(release_payload(tag_name="12242", name="", html_url=""))
        self.assertEqual((bare["latest"], bare["has_update"]), ("12242", True))
        self.assertEqual(bare["release_name"], "MoMoL-r v12242")
        self.assertEqual(bare["html_url"], "https://github.com/MoMo-chan-987/MoMoL-r/releases/tag/12242")
        # tag 不是版本号时从 name 里提取
        named = updater.parse_release(release_payload(tag_name="release-2026", name="MoMoLauncher v12242"))
        self.assertEqual((named["latest"], named["has_update"]), ("12242", True))
        self.assertEqual(named["published_at"], "2026-12-23T08:00:00Z")
        # published_at 缺失回退 created_at
        created = updater.parse_release(release_payload(published_at="", created_at="2026-12-22T00:00:00Z"))
        self.assertEqual(created["published_at"], "2026-12-22T00:00:00Z")

    def test_invalid_payload_raises_friendly_error(self):
        for payload in (
            {},
            {"tag_name": "", "name": ""},
            {"tag_name": "nightly", "name": "nightly build"},
            {"tag_name": "v0.2", "name": "MoMoLauncher"},
        ):
            with self.subTest(payload=payload), self.assertRaises(UpdateError):
                updater.parse_release(payload, current_version="12241")
        with self.assertRaises(UpdateError):
            updater.parse_release(None)  # type: ignore[arg-type]
        with self.assertRaises(UpdateError):
            updater.parse_release(["not", "a", "dict"])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# fetch_latest_release（mock httpx.get）
# ---------------------------------------------------------------------------
class FetchLatestReleaseTests(unittest.TestCase):
    def _patch_get(self, **kwargs):
        fake = MagicMock(**kwargs)
        patcher = patch.object(updater.httpx, "get", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_request_headers_user_agent_and_short_timeout(self):
        fake = self._patch_get(return_value=http_response(200, release_payload()))
        payload = updater.fetch_latest_release()
        self.assertEqual(payload["tag_name"], RELEASE_TAG)
        fake.assert_called_once()
        args, kwargs = fake.call_args
        self.assertEqual(args[0], updater.LATEST_RELEASE_API)
        self.assertEqual(kwargs["headers"]["User-Agent"], "MoMoLauncher-Updater")
        self.assertEqual(kwargs["headers"]["Accept"], "application/vnd.github+json")
        self.assertIs(kwargs["follow_redirects"], True)
        timeout = kwargs["timeout"]
        self.assertIsInstance(timeout, httpx.Timeout)
        self.assertEqual(timeout.read, updater.RELEASE_REQUEST_TIMEOUT)
        self.assertEqual(timeout.connect, updater.RELEASE_CONNECT_TIMEOUT)
        self.assertLessEqual(updater.RELEASE_REQUEST_TIMEOUT, 15.0)
        self.assertLessEqual(updater.RELEASE_CONNECT_TIMEOUT, 10.0)

    def test_check_for_updates_composes_fetch_and_parse(self):
        self._patch_get(return_value=http_response(200, release_payload()))
        check = updater.check_for_updates()
        self.assertIs(check["has_update"], True)
        self.assertEqual((check["current"], check["latest"]), ("12241", "12242"))

    def test_404_means_no_release_yet(self):
        self._patch_get(return_value=http_response(404, {"message": "Not Found"}))
        with self.assertRaises(UpdateError) as ctx:
            updater.fetch_latest_release()
        self.assertIn("Release", str(ctx.exception))

    def test_rate_limit_falls_back_to_public_releases_atom(self):
        atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
            "<title>MoMoL-r v12242</title>"
            "<updated>2026-12-23T08:00:00Z</updated>"
            f'<link rel="alternate" type="text/html" href="{HTML_URL}"/>'
            '<content type="html">&lt;p&gt;修复若干问题&lt;/p&gt;</content>'
            "</entry></feed>"
        )
        fake = self._patch_get(
            side_effect=[
                http_response(403, {"message": "API rate limit exceeded"}, headers={"x-ratelimit-remaining": "0"}),
                http_response(200, content=atom.encode("utf-8")),
            ]
        )
        payload = updater.fetch_latest_release()
        self.assertEqual(payload["tag_name"], "v12242")
        self.assertEqual(payload["html_url"], HTML_URL)
        self.assertIn("修复若干问题", payload["body"])
        self.assertEqual(
            [a["name"] for a in payload["assets"]],
            ["MoMoLauncher-Setup-12242.exe", "SHA256SUMS.txt"],
        )
        self.assertEqual(fake.call_count, 2)
        self.assertEqual(fake.call_args_list[1].args[0], updater.RELEASES_ATOM_URL)
        self.assertEqual(fake.call_args_list[1].kwargs["headers"]["Accept"], "application/atom+xml")
        check = updater.parse_release(payload, current_version="12241")
        self.assertTrue(check["has_update"])
        self.assertEqual(check["latest"], "12242")
        self.assertEqual(check["download_url"], SETUP_URL)
        self.assertEqual(check["checksum_url"], CHECKSUM_URL)

    def test_rate_limit_and_generic_http_errors(self):
        self._patch_get(return_value=http_response(
            403, {"message": "API rate limit exceeded"}, headers={"x-ratelimit-remaining": "0"}
        ))
        with self.assertRaisesRegex(UpdateError, "频率受限|稍后再试"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(403, {"message": "Forbidden"}))
        with self.assertRaisesRegex(UpdateError, "HTTP 403"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(500, {"message": "boom"}))
        with self.assertRaisesRegex(UpdateError, "HTTP 500"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(429, {"message": "slow down"}))
        with self.assertRaisesRegex(UpdateError, "频繁|稍后"):
            updater.fetch_latest_release()

    def test_network_timeout_and_bad_json(self):
        request = httpx.Request("GET", updater.LATEST_RELEASE_API)
        self._patch_get(side_effect=httpx.ReadTimeout("timed out", request=request))
        with self.assertRaisesRegex(UpdateError, "超时"):
            updater.fetch_latest_release()
        self._patch_get(side_effect=httpx.ConnectError("connection refused", request=request))
        with self.assertRaisesRegex(UpdateError, "无法连接 GitHub"):
            updater.fetch_latest_release()
        self._patch_get(side_effect=OSError("socket down"))
        with self.assertRaisesRegex(UpdateError, "无法连接 GitHub"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(200, content=b"<html>not json</html>"))
        with self.assertRaisesRegex(UpdateError, "不是 JSON"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(200, content=b'["a", "b"]'))
        with self.assertRaisesRegex(UpdateError, "格式异常"):
            updater.fetch_latest_release()
        self._patch_get(return_value=http_response(200, content=b"null"))
        with self.assertRaisesRegex(UpdateError, "格式异常"):
            updater.fetch_latest_release()


class MessageAndGuideTests(unittest.TestCase):
    def test_format_check_message(self):
        self.assertEqual(updater.format_check_message({"has_update": True, "latest": "12242"}), "发现新版本 v12242")
        self.assertEqual(updater.format_check_message({"has_update": False, "latest": "12241"}), "当前已是最新版本")

    def test_manual_guide(self):
        guide = updater.build_manual_update_guide(check_payload())
        self.assertEqual(guide["manual"], True)
        self.assertEqual(guide["release_url"], HTML_URL)
        self.assertEqual(guide["download_url"], SETUP_URL)
        self.assertEqual(guide["message"], "请前往 GitHub Release 下载新版本")
        empty = updater.build_manual_update_guide(None)
        self.assertEqual(empty["release_url"], updater.RELEASE_URL)
        self.assertEqual(empty["download_url"], updater.RELEASE_URL)
        self.assertEqual(empty["message"], "请前往 GitHub Release 下载新版本")
        # 只有 release_url 时 download_url 跟随它
        only_release = updater.build_manual_update_guide({"release_url": HTML_URL})
        self.assertEqual(only_release["download_url"], HTML_URL)


# ---------------------------------------------------------------------------
# WebApp 更新状态机
# ---------------------------------------------------------------------------
class _UpdateAppCase(unittest.TestCase):
    check_on_start = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, {
            "accounts": [],
            "web": {"host": "127.0.0.1", "port": 0, "password": ""},
            "update": {"check_on_start": self.check_on_start, "check_interval_hours": 6},
            "schedule": {"enable": False, "run_on_start": False},
            "shop_exchange": {"enable": False},
        })
        self._p1 = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._p2 = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p1.stop)
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)


class UpdateStateTests(_UpdateAppCase):
    def test_fresh_status_shape(self):
        status = self.app.update_status()
        self.assertEqual(
            set(status),
            {
                "local", "checking", "status", "message", "last_error", "next_check_at", "config", "check",
                "install_supported", "install",
            },
        )
        self.assertEqual(status["local"], {"version": "12241", "mode": "browser", "repo": "MoMo-chan-987/MoMoL-r"})
        self.assertIs(status["checking"], False)
        self.assertEqual(status["status"], "idle")
        self.assertEqual(status["message"], "")
        self.assertEqual(status["last_error"], "")
        self.assertEqual(status["next_check_at"], "")
        self.assertEqual(status["config"], {"check_on_start": False, "check_interval_hours": 6})
        self.assertIs(status["install_supported"], False)
        self.assertEqual(status["install"]["status"], "idle")
        self.assertIsNone(status["check"])
        # 旧字段不再出现
        for old in ("running", "result", "notified_commit", "push_ready", "manual_command"):
            self.assertNotIn(old, status)

    def test_status_config_only_two_keys_and_desktop_mode(self):
        cfg = load_config(self.config_path)
        cfg["update"] = {"check_on_start": True, "check_interval_hours": 12, "notify_on_update": True, "github_mirror": "x"}
        save_config(self.config_path, cfg)
        app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.assertEqual(app.update_status()["config"], {"check_on_start": True, "check_interval_hours": 12})
        with patch.dict("os.environ", {"MOMOLAUNCHER_DESKTOP": "1"}):
            self.assertEqual(app.update_status()["local"]["mode"], "desktop")

    def test_check_success_updates_state_and_logs(self):
        check = check_payload()
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check) as mocked:
            result = self.app.check_update()
        self.assertEqual(result, check)
        mocked.assert_called_once_with()
        status = self.app.update_status()
        self.assertEqual(status["status"], "checked")
        self.assertEqual(status["message"], "发现新版本 v12242")
        self.assertEqual(status["last_error"], "")
        self.assertIs(status["checking"], False)
        self.assertEqual(status["check"], check)
        self.assertGreater(self.app._last_update_check_monotonic, 0)
        self.assertTrue(any("发现新版本 v12242" in line for line in self.app.logs))

    def test_check_no_update_message(self):
        no_update = check_payload(has_update=False, latest="12241")
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=no_update):
            self.app.check_update()
        status = self.app.update_status()
        self.assertEqual((status["status"], status["message"]), ("checked", "当前已是最新版本"))

    def test_check_failure_sets_error_state_and_reraises(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=UpdateError("检查更新失败：无法连接 GitHub")):
            with self.assertRaises(UpdateError):
                self.app.check_update()
        status = self.app.update_status()
        self.assertEqual(status["status"], "error")
        self.assertEqual(status["message"], "检查更新失败：无法连接 GitHub")
        self.assertEqual(status["last_error"], "检查更新失败：无法连接 GitHub")
        self.assertIs(status["checking"], False)
        self.assertIsNone(status["check"])
        # 下一次成功检查清除错误
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check_payload()):
            self.app.check_update()
        status = self.app.update_status()
        self.assertEqual((status["status"], status["last_error"]), ("checked", ""))
        self.assertIsNotNone(status["check"])

    def test_failure_keeps_previous_check_but_marks_error(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check_payload()):
            self.app.check_update()
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=UpdateError("暂时失败")):
            with self.assertRaises(UpdateError):
                self.app.check_update()
        status = self.app.update_status()
        self.assertEqual((status["status"], status["last_error"]), ("error", "暂时失败"))
        self.assertIsNotNone(status["check"])

    def test_auto_check_uses_cache_within_cooldown_but_manual_does_not(self):
        check = check_payload()
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check) as mocked:
            first = self.app.check_update({"auto": True}, silent=True, auto=True, allow_cached=True)
            second = self.app.check_update({"auto": True}, silent=True, auto=True, allow_cached=True)
            self.assertEqual((first, second), (check, check))
            self.assertEqual(mocked.call_count, 1)
            # 手动检查不受缓存影响
            self.app.check_update()
            self.assertEqual(mocked.call_count, 2)
            # 缓存过期后 auto 会重新检查
            self.app._last_update_check_monotonic = time.monotonic() - web_mod.UPDATE_PAGE_CHECK_COOLDOWN_SECONDS - 1
            self.app.check_update({"auto": True}, silent=True, auto=True, allow_cached=True)
            self.assertEqual(mocked.call_count, 3)

    def test_update_apply_returns_manual_guide_without_network(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=AssertionError("apply 不应联网")):
            guide = self.app.update_apply({})
        self.assertEqual(guide, {
            "manual": True,
            "release_url": updater.RELEASE_URL,
            "download_url": updater.RELEASE_URL,
            "message": "请前往 GitHub Release 下载新版本",
        })
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check_payload()):
            self.app.check_update()
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=AssertionError("apply 不应联网")):
            guide = self.app.update_apply({})
        self.assertEqual(guide["manual"], True)
        self.assertEqual(guide["release_url"], HTML_URL)
        self.assertEqual(guide["download_url"], SETUP_URL)
        self.assertEqual(guide["message"], "请前往 GitHub Release 下载新版本")

    def test_old_self_update_entrypoints_removed(self):
        for name in (
            "start_update", "update_apply_legacy", "_update_worker", "_maybe_notify_update",
            "load_notified_commit", "_load_notified_commit", "_save_notified_commit",
            "_update_mirrors", "test_push_channels",
        ):
            self.assertFalse(hasattr(self.app, name), name)
        self.assertFalse(hasattr(web_mod, "send_update_push"))


class UpdateBackgroundThreadTests(_UpdateAppCase):
    check_on_start = True

    def test_background_check_runs_once_and_sets_next_check_at(self):
        check = check_payload()
        fake = MagicMock(return_value=check)
        with patch.object(web_mod.updaterlib, "check_for_updates", fake), patch.object(
            web_mod, "UPDATE_STARTUP_DELAY_SECONDS", 0.01
        ):
            self.app.start()
            self.addCleanup(self.app.stop)
            deadline = time.time() + 5
            while time.time() < deadline and not self.app.update_status()["next_check_at"]:
                time.sleep(0.02)
            status = self.app.update_status()
        self.assertEqual(fake.call_count, 1)
        self.assertEqual(status["status"], "checked")
        self.assertEqual(status["message"], "发现新版本 v12242")
        self.assertEqual(status["check"], check)
        self.assertIsNotNone(status["check"])
        self.assertRegex(status["next_check_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertIs(status["checking"], False)
        self.assertTrue(any("检测到新版本 v12242" in line for line in self.app.logs))

    def test_background_check_disabled_by_config(self):
        cfg = load_config(self.config_path)
        cfg["update"]["check_on_start"] = False
        save_config(self.config_path, cfg)
        self.app.config = load_config(self.config_path)
        fake = MagicMock(return_value=check_payload())
        with patch.object(web_mod.updaterlib, "check_for_updates", fake), patch.object(
            web_mod, "UPDATE_STARTUP_DELAY_SECONDS", 0.01
        ):
            self.app.start()
            self.addCleanup(self.app.stop)
            time.sleep(0.25)
        fake.assert_not_called()
        self.assertEqual(self.app.update_status()["next_check_at"], "")

    def test_background_failure_is_logged_not_raised(self):
        fake = MagicMock(side_effect=UpdateError("检查更新失败：无法连接 GitHub"))
        with patch.object(web_mod.updaterlib, "check_for_updates", fake), patch.object(
            web_mod, "UPDATE_STARTUP_DELAY_SECONDS", 0.01
        ):
            self.app.start()
            self.addCleanup(self.app.stop)
            deadline = time.time() + 5
            while time.time() < deadline and self.app.update_status()["status"] != "error":
                time.sleep(0.02)
            status = self.app.update_status()
        self.assertEqual(fake.call_count, 1)
        self.assertEqual((status["status"], status["last_error"]), ("error", "检查更新失败：无法连接 GitHub"))
        self.assertTrue(any("检查更新失败" in line for line in self.app.logs))

    def test_stop_is_idempotent_and_joins_update_thread(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check_payload()), patch.object(
            web_mod, "UPDATE_STARTUP_DELAY_SECONDS", 0.01
        ):
            self.app.start()
            self.app.stop()
            self.app.stop()
        self.assertFalse(self.app._update_thread is not None and self.app._update_thread.is_alive())


# ---------------------------------------------------------------------------
# HTTP 路由
# ---------------------------------------------------------------------------
class UpdateHttpTests(_UpdateAppCase):
    def setUp(self):
        super().setUp()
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

    def test_get_status_route_does_not_trigger_network(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=AssertionError("GET 不应联网")):
            status, body = self.request("/api/update/status")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "idle")
        self.assertIsNone(body["check"])
        self.assertEqual(body["config"], {"check_on_start": False, "check_interval_hours": 6})
        self.assertEqual(body["local"]["repo"], "MoMo-chan-987/MoMoL-r")

    def test_post_check_success_route(self):
        check = check_payload()
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check) as mocked:
            status, body = self.request("/api/update/check", {})
        self.assertEqual(status, 200)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["status"], "checked")
        self.assertEqual(body["message"], "发现新版本 v12242")
        self.assertEqual(body["last_error"], "")
        self.assertEqual(body["check"], check)
        self.assertEqual(body["config"], {"check_on_start": False, "check_interval_hours": 6})
        self.assertNotIn("running", body)
        self.assertNotIn("push_ready", body)
        mocked.assert_called_once_with()

    def test_post_check_auto_route_uses_cache(self):
        check = check_payload()
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check) as mocked:
            s1, b1 = self.request("/api/update/check", {"auto": True})
            s2, b2 = self.request("/api/update/check", {"auto": True})
        self.assertEqual((s1, s2), (200, 200))
        self.assertEqual((b1["ok"], b2["ok"], b2["check"]), (True, True, check))
        self.assertEqual(mocked.call_count, 1)

    def test_post_check_failure_route_returns_error_and_status(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=UpdateError("检查更新失败：无法连接 GitHub")):
            status, body = self.request("/api/update/check", {})
        self.assertEqual(status, 400)
        self.assertEqual(body, {"ok": False, "error": "检查更新失败：无法连接 GitHub"})
        status, state = self.request("/api/update/status")
        self.assertEqual(status, 200)
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["last_error"], "检查更新失败：无法连接 GitHub")
        self.assertIs(state["checking"], False)
        self.assertIsNone(state["check"])

    def test_post_apply_route(self):
        with patch.object(web_mod.updaterlib, "check_for_updates", side_effect=AssertionError("apply 不应联网")):
            status, body = self.request("/api/update/apply", {})
        self.assertEqual(status, 200)
        self.assertEqual(body, {
            "ok": True,
            "manual": True,
            "release_url": updater.RELEASE_URL,
            "download_url": updater.RELEASE_URL,
            "message": "请前往 GitHub Release 下载新版本",
        })
        with patch.object(web_mod.updaterlib, "check_for_updates", return_value=check_payload()):
            self.request("/api/update/check", {})
        status, body = self.request("/api/update/apply", {})
        self.assertEqual((status, body["release_url"], body["download_url"]), (200, HTML_URL, SETUP_URL))
        self.assertIs(body["manual"], True)
        self.assertNotIn("restarting", json.dumps(body))


# ---------------------------------------------------------------------------
# CLI update
# ---------------------------------------------------------------------------
class CliUpdateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"

    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_mod.main(["-c", str(self.config_path), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_parser_update_only_has_check(self):
        parser = cli_mod.build_parser()
        args = parser.parse_args(["update", "--check"])
        self.assertTrue(args.check)
        self.assertFalse(parser.parse_args(["update"]).check)
        for flag in ("--force", "--mirror", "--ghcr-mirror"):
            with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(["update", flag, "x"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["push"])

    def test_update_check_reports_new_version_and_does_not_touch_config(self):
        fake = MagicMock(return_value=check_payload())
        with patch("momolauncher.core.updater.check_for_updates", fake):
            code, out, err = self._run(["update", "--check"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("当前版本: v12241", out)
        self.assertIn("最新 Release 版本: v12242", out)
        self.assertIn("发现新版本 v12242", out)
        self.assertIn(HTML_URL, out)
        self.assertIn(SETUP_URL, out)
        self.assertIn("仅检查更新", out)
        self.assertNotIn("Traceback", out)
        self.assertFalse(self.config_path.exists(), "update 检查不应读取/创建配置文件")
        fake.assert_called_once_with()

    def test_update_without_check_prints_manual_download_hint(self):
        with patch("momolauncher.core.updater.check_for_updates", return_value=check_payload()):
            code, out, _err = self._run(["update"])
        self.assertEqual(code, 0)
        self.assertIn("发现新版本 v12242", out)
        self.assertIn("不再自动安装更新", out)
        self.assertIn("GitHub Release", out)

    def test_update_latest_prints_up_to_date(self):
        latest = check_payload(has_update=False, latest="12241", release_name="MoMoLauncher v12241")
        with patch("momolauncher.core.updater.check_for_updates", return_value=latest):
            code, out, err = self._run(["update", "--check"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("当前已是最新版本", out)
        self.assertIn(updater.RELEASE_URL, out)
        self.assertNotIn("发现新版本", out)

    def test_update_network_failure_is_clean_exit_1(self):
        with patch("momolauncher.core.updater.check_for_updates", side_effect=UpdateError("检查更新超时：无法连接 GitHub")):
            code, out, err = self._run(["update", "--check"])
        self.assertEqual(code, 1)
        self.assertIn("检查更新超时", err)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("Traceback", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
