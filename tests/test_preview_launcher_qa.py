# -*- coding: utf-8 -*-
"""独立 QA：首页便笺预览静态契约 + 桌面本地回环服务补充测试。

与 `tests/test_launcher.py`（独立 Web UI 已移除的回归）互补，重点补：

* 本地回环 URL 格式化；
* 端口漂移真实 bind：普通占用者、Windows SO_REUSEADDR 占用者都应触发切换；
  POSIX EADDRINUSE（无 winerror）也应重试后续端口（QA-PL-1/2 回归）；
* `create_server` 拒绝非回环 host，Handler 对非回环客户端统一返回 403；
* 首页预览的 DOM 顺序、默认展开、旧 localStorage 行为、共享 loader / 无重复请求、
  预览动作与转义/倒计时/可访问性静态契约。

所有数据均为虚构；不打开真实浏览器、不占用户 5890/5897，不访问外部网络。
"""

from __future__ import annotations

import errno
import http.server
import json
import pathlib
import re
import socket
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from momolauncher.service import web

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBUI = ROOT / "momolauncher" / "webui"


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()

    def log_message(self, fmt, *args):
        return


class PreviewStaticContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.preview_js = cls.js[cls.js.index("// ---- 首页便笺预览"):cls.js.index("function bindEvents")]
        cls.panels = re.findall(r'<details[^>]*data-panel="([^"]+)"', cls.html)

    def test_home_replaced_preview_panel_with_compact_hud_and_checkin_keeps_shared_panels(self):
        # Gate B：首页不再有独立的便笺预览大面板；账号/任务/调度拆入「签到」，便笺仍复用同一 loader。
        self.assertNotIn("note-preview", self.panels)
        self.assertNotIn('id="notePreview"', self.html)
        self.assertIn("accounts", self.panels)
        self.assertIn("tasks", self.panels)
        self.assertIn("schedule", self.panels)
        self.assertLess(self.panels.index("accounts"), self.panels.index("tasks"))
        for needle in ('id="mmHud"', 'id="mmNewsCard"', 'id="mmLaunchBtn"', 'id="mmOnboarding"'):
            # 新首页控件（启动 CTA 保留原 id，便于复用 app.js 的启动状态机）
            if needle == 'id="mmLaunchBtn"':
                self.assertIn('id="launchGameBtn"', self.html)
            else:
                self.assertIn(needle, self.html)
        self.assertIn('id="dailyTasks"', self.html)
        self.assertIn('class="daily-tasks is-hidden"', self.html)

    def test_preview_reuses_single_loader_and_never_fetches_by_itself(self):
        # Only loadDailyNote performs the fetch; the preview block must not add another fetch/api call.
        self.assertNotIn('api("/api/daily-note"', self.preview_js)
        self.assertNotIn("fetch(", self.preview_js)
        # startApp: after loadConfig resolves, ensureNoteLoaded() is called once before refreshStatus.
        idx = self.js.index("function startApp()")
        start = self.js[idx:idx + 1600]
        self.assertIn("ensureNoteLoaded();", start)
        self.assertIn("loadConfig()", start)
        # Preview verify action clears signature then starts verification on the current view (no GET);
        # open-note only switches; refresh/retry go through the shared loader.
        act = self.preview_js[self.preview_js.index('action === "refresh"'):]
        self.assertIn('action === "refresh" || action === "retry"', act)
        self.assertIn("loadDailyNote();", act)
        verify_block = act[act.index('action === "verify"'):act.index('action === "open-note"')]
        self.assertIn("noteLastVerifySignature = \"\"", verify_block)
        self.assertIn('maybeAutoVerifyNote();', verify_block)
        self.assertNotIn('switchView("note")', verify_block)
        self.assertNotIn("loadDailyNote", verify_block)
        open_block = act[act.index('action === "open-note"'):act.index("if (typeof document")]
        self.assertIn('switchView("note")', open_block)
        self.assertNotIn("loadDailyNote", open_block)

    def test_preview_dynamic_fields_are_escaped_and_no_raw_interpolation(self):
        for escaped in (
            "escapeHtml(nickname)",
            "escapeAttr(nickname)",
            "escapeHtml(metaText)",
            "escapeAttr(metaText)",
            "escapeHtml(initial)",
            "escapeHtml(detail)",
            "escapeAttr(detail)",
            "escapeHtml(title)",
            "escapeAttr(roleLabel ? `${roleLabel}的${title}` : title)",
            "escapeAttr(countdown.title)",
            "escapeHtml(countdown.text)",
            "escapeHtml(noteError ||",
            "escapeHtml(updatedText)",
        ):
            self.assertIn(escaped, self.preview_js, f"缺少预期转义: {escaped}")
        self.assertIn("便笺预览已更新", self.preview_js)
        for raw in (
            'title="${nickname}"',
            'title="${metaText}"',
            'title="${detail}"',
            'title="${countdown.title}"',
            ">${nickname}<",
            ">${metaText}<",
            ">${detail}<",
            ">${accountName}<",
            "${first.message}",
            "${noteError}",
        ):
            self.assertNotIn(raw, self.preview_js, f"发现未转义插值: {raw}")

    def test_preview_countdown_shares_data_note_until_and_live_updater(self):
        self.assertIn('data-note-until="${Math.round(state.fullAt)}"', self.preview_js)
        self.assertIn('data-note-until="0"', self.preview_js)
        self.assertIn("noteFormatRemaining(state.fullAt - noteNow())", self.preview_js)
        self.assertIn("已到回满时间", self.js)
        live = self.js[self.js.index("function updateNoteLive()"):self.js.index("function maybeAutoVerifyNote")]
        self.assertIn('document.querySelectorAll("[data-note-until]")', live)
        self.assertIn("if (activeView === NOTE_VIEW) noteRenderNextFullSummary();", live)
        # Preview items use the same countdown class as the note page, so updateNoteLive handles both.
        self.assertIn("note-countdown note-preview-countdown", self.preview_js)
        self.assertIn('class="note-countdown', self.js)

    def test_preview_accessibility_markup_and_keyboard_buttons(self):
        self.assertIn('role="progressbar"', self.preview_js)
        self.assertIn('aria-valuemin="0"', self.preview_js)
        self.assertIn('aria-valuemax="${state.max}"', self.preview_js)
        self.assertIn('aria-valuenow="${ariaNow}"', self.preview_js)
        self.assertIn("aria-valuetext=", self.preview_js)
        self.assertIn('role="list"', self.preview_js)
        self.assertIn('role="listitem"', self.preview_js)
        self.assertIn('tabindex="0"', self.preview_js)
        self.assertIn('role="alert"', self.preview_js)
        self.assertIn('role="status"', self.preview_js)
        self.assertIn("data-note-preview-action=\"verify\"", self.preview_js)
        self.assertIn("data-note-preview-action=\"refresh\"", self.preview_js)
        self.assertIn("data-note-preview-action=\"open-note\"", self.preview_js)
        self.assertIn("data-note-preview-action=\"retry\"", self.preview_js)
        self.assertIn("#notePreview button:focus-visible", self.css)

    def test_old_panel_state_without_preview_key_keeps_preview_open(self):
        # initPanelState only overrides panel.open when the saved value is boolean.
        start = self.js.index("function initPanelState()")
        init = self.js[start:self.js.index("// 日志栏：", start)]
        self.assertIn("const open = saved?.[panel.dataset.panel];", init)
        self.assertIn("if (typeof open === \"boolean\") panel.open = open;", init)
        # 旧 note-preview key 会被忽略；签到页的 accounts/tasks 默认 open。
        self.assertIn('data-panel="accounts" open', self.html)
        self.assertIn('data-panel="tasks" open', self.html)
        self.assertNotIn('data-panel="note-preview"', self.html)

    def test_preview_list_scroll_is_css_capped(self):
        block = self.css[self.css.index(".note-preview-list {"):]
        block = block[:block.index("}")]
        self.assertIn("max-height:", block)
        self.assertIn("overflow-y: auto", block)
        # 内部滚动仍保留；但不能用 contain 截断滚轮链，否则鼠标停在预览上无法滚动整页。
        self.assertIn("overscroll-behavior: auto", block)
        self.assertNotIn("overscroll-behavior: contain", block)


class LocalAppUrlTests(unittest.TestCase):
    def test_local_app_url_formats_loopback_hosts(self):
        self.assertEqual(web.local_app_url(" 127.0.0.1 ", 5890), "http://127.0.0.1:5890")
        self.assertEqual(web.local_app_url("localhost", 5891), "http://localhost:5891")
        self.assertEqual(web.local_app_url("::1", 5890), "http://[::1]:5890")
        self.assertEqual(web.local_app_url("[::1]", 5890), "http://[::1]:5890")


class PortDriftTests(unittest.TestCase):
    def setUp(self):
        self.occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.occupied.bind(("127.0.0.1", 0))
        self.occupied.listen(5)
        self.port = self.occupied.getsockname()[1]
        self.addCleanup(self.occupied.close)
        self.server = None

    def tearDown(self):
        if self.server is not None:
            try:
                self.server.server_close()
            except Exception:
                pass

    def test_create_server_shifts_when_port_held_by_plain_listener(self):
        if self.port > 65505:
            self.skipTest("ephemeral port too high for +30 fallback range")
        self.server, actual = web.create_server("127.0.0.1", self.port)
        self.assertNotEqual(actual, self.port, "占用端口应触发 create_server 切换")
        self.assertGreater(actual, self.port)
        self.assertEqual(self.server.server_address[1], actual)
        self.assertEqual(web.local_app_url("127.0.0.1", actual), f"http://127.0.0.1:{actual}")

    def test_create_server_rejects_non_loopback_host(self):
        for host in ("0.0.0.0", "192.168.1.20", "10.0.0.5", "::", ""):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
                web.create_server(host, 0)

    def test_create_server_retries_posix_eaddrinuse_without_winerror(self):
        """回归 QA-PL-2：POSIX 的 EADDRINUSE（无 winerror）也应尝试后续端口。"""
        class FakeServer:
            pass

        fake_second = FakeServer()
        err = OSError(errno.EADDRINUSE, "Address already in use")
        with patch.object(web, "LocalHTTPServer", side_effect=[err, fake_second]) as ctor:
            srv, actual = web.create_server("127.0.0.1", 5940)
        self.assertIs(srv, fake_second)
        self.assertEqual(actual, 5941, "EADDRINUSE 后应尝试下一个候选端口")
        self.assertEqual(ctor.call_count, 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows SO_REUSEADDR 语义导致；Linux 不会双绑定")
    def test_create_server_shifts_when_port_held_by_reuseaddr_listener_on_windows(self):
        """回归 QA-PL-1：Windows 上另一个 SO_REUSEADDR 监听者占用端口时也必须切换。

        修复：`LocalHTTPServer.allow_reuse_address = os.name != "nt"`，Windows 上
        不再共享监听端口，bind 抛出 10048 后由 `create_server` 顺延到后续端口。
        """
        occupant = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        self.addCleanup(occupant.server_close)
        port = occupant.server_address[1]
        if port > 65505:
            self.skipTest("ephemeral port too high for +30 fallback range")
        srv, actual = web.create_server("127.0.0.1", port)
        self.server = srv
        self.assertNotEqual(actual, port, "端口被 SO_REUSEADDR 监听者占用时应切换到后续端口")
        self.assertNotEqual(actual, 0)


class LocalOnlyHandlerTests(unittest.TestCase):
    def setUp(self):
        self.server, _ = web.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()
        self.addCleanup(self._close)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with self.opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_non_loopback_get_post_and_static_are_forbidden(self):
        cases = (
            ("GET", "/api/config", None),
            ("GET", "/", None),
            ("POST", "/api/config", {"enable": False}),
        )
        expected = {"ok": False, "error": "仅允许本机访问"}
        with patch.object(web.Handler, "_client_is_local", return_value=False):
            for method, path, body in cases:
                with self.subTest(method=method, path=path):
                    status, payload = self._request(method, path, body)
                    self.assertEqual(status, 403)
                    self.assertEqual(payload, expected)


class DocsAndReadmeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = (ROOT / "README.md").read_text(encoding="utf-8")
        cls.desktop_docs = (ROOT / "docs" / "desktop.md").read_text(encoding="utf-8")
        cls.daily_note_docs = (ROOT / "docs" / "daily-note.md").read_text(encoding="utf-8")

    def test_readme_is_license_and_disclaimer_only(self):
        for needle in ("许可", "MIT", "LICENSE", "免责声明"):
            self.assertTrue(needle in self.readme, f"README 缺少 {needle!r}")
        for needle in ("便笺预览", "run.bat", "--open-browser", "serve --open", "Web 控制台", "浏览器控制台", "浏览器模式"):
            self.assertTrue(needle not in self.readme, f"README 应只保留许可与免责声明，不应含旧 Web UI 文案 {needle!r}")

    def test_docs_describe_removed_standalone_browser_and_remaining_desktop_ui(self):
        removed = (
            "run.bat",
            "--open-browser",
            "serve --open",
            "Web 控制台",
            "浏览器控制台",
            "浏览器模式",
            "web.host",
            "web.password",
            "need_auth",
            "myq_token",
            "/api/auth",
        )
        for name, text in (("desktop.md", self.desktop_docs), ("daily-note.md", self.daily_note_docs)):
            for needle in removed:
                with self.subTest(doc=name, needle=needle):
                    self.assertTrue(needle not in text, f"{name} 仍含已移除的独立 Web UI 文案 {needle!r}")
        for needle in ("WebView2", "127.0.0.1", "LocalHTTPServer", "local_app_url", "momolauncher/webui"):
            with self.subTest(doc="desktop.md", needle=needle):
                self.assertTrue(needle in self.desktop_docs, f"desktop.md 缺少桌面内嵌界面事实 {needle!r}")
        for needle in ("WebView2", "内嵌", "桌面窗口"):
            with self.subTest(doc="daily-note.md", needle=needle):
                self.assertTrue(needle in self.daily_note_docs, f"daily-note.md 缺少桌面内嵌界面事实 {needle!r}")
        self.assertTrue((ROOT / "docs" / "preview-verify.png").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
