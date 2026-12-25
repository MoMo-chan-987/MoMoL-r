# -*- coding: utf-8 -*-
"""Ex_M 隐藏控制台后的原生启动信息弹窗：前端静态契约。"""

from __future__ import annotations

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBUI = ROOT / "momolauncher" / "webui"


def _block(source: str, start: str, end: str) -> str:
    i = source.index(start)
    return source[i : source.index(end, i + len(start))]


class LaunchFeedbackUiStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "ui.css").read_text(encoding="utf-8")
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")

    def test_launch_feedback_dialog_and_polling_exist(self):
        for needle in (
            "ensureLaunchFeedbackDialog",
            "launchFeedbackRowsHtml",
            "renderLaunchFeedback",
            "openLaunchFeedback",
            "closeLaunchFeedback",
            "finishLaunchFeedbackFromGameStart",
            "startLaunchFeedbackPolling",
            "stopLaunchFeedbackPolling",
            'layer.id = "launchFeedbackLayer"',
            'id="launchFeedbackTitle"',
            'id="launchFeedbackAck"',
            "Ex_M 启动信息",
            "知道了",
            "Ex_M 的控制台输出已转换为应用内提醒。",
            "/api/desktop/launch-info",
            "LAUNCH_FEEDBACK_POLL_INTERVAL",
            "LAUNCH_FEEDBACK_POLL_TIMEOUT",
            "launchFeedbackGameStarted",
            "正在等待 Ex_M 启动信息…",
            '"Ex_M 已加载完成。"',
        ):
            self.assertIn(needle, self.js, f"启动信息弹窗逻辑缺少 {needle}")
        for needle in (
            ".launch-feedback-layer",
            ".launch-feedback-dialog",
            ".launch-feedback-body",
            ".launch-feedback-row",
            ".launch-feedback-row.is-message.is-done",
            ".launch-feedback-row.is-message.is-error",
        ):
            self.assertIn(needle, self.css, f"启动信息弹窗样式缺少 {needle}")

    def test_launch_game_opens_feedback_only_for_exm_success(self):
        block = _block(self.js, "async function launchGame() {", "function renderDesktopSettings()")
        self.assertIn("startGameStartPolling()", block)
        self.assertIn("stopGameStartPolling()", block)
        self.assertIn('response?.backend === "exh"', block)
        self.assertIn("response?.started !== false", block)
        self.assertIn("openLaunchFeedback()", block)
        self.assertIn("startLaunchFeedbackPolling()", block)
        self.assertLess(block.index("await api(\"/api/desktop/launch-game\""), block.index("openLaunchFeedback()"))

    def test_feedback_lines_are_escaped_and_rendered_as_native_rows(self):
        block = _block(self.js, "function launchFeedbackRowsHtml(lines) {", "function renderLaunchFeedback(info) {")
        self.assertIn("escapeHtml(label)", block)
        self.assertIn("escapeHtml(value || \"—\")", block)
        self.assertIn("escapeHtml(line)", block)
        self.assertIn('line.indexOf("：")', block)
        self.assertIn("launch-feedback-row is-message", block)
        self.assertNotIn("innerHTML = lines", block)
        self.assertNotIn("console.log", block)

    def test_polling_is_bounded_and_closable(self):
        block = _block(self.js, "function startLaunchFeedbackPolling() {", "function stopGameStartPolling() {")
        self.assertIn("LAUNCH_FEEDBACK_POLL_TIMEOUT", block)
        self.assertIn("info?.state === \"ready\"", block)
        self.assertIn("seq !== launchFeedbackSeq", block)
        self.assertIn("setTimeout(poll, LAUNCH_FEEDBACK_POLL_INTERVAL)", block)
        close = _block(self.js, "function closeLaunchFeedback() {", "function startLaunchFeedbackPolling() {")
        self.assertIn("stopLaunchFeedbackPolling()", close)
        self.assertIn("layer.hidden = true", close)

    def test_game_start_marks_native_notice_complete(self):
        block = _block(self.js, "function startGameStartPolling() {", "async function launchGame() {")
        self.assertIn("finishLaunchFeedbackFromGameStart()", block)
        finish = _block(self.js, "function finishLaunchFeedbackFromGameStart() {", "function stopGameStartPolling() {")
        self.assertIn("launchFeedbackGameStarted = true", finish)
        self.assertIn("stopLaunchFeedbackPolling()", finish)
        render = _block(self.js, "function renderLaunchFeedback(info) {", "function openLaunchFeedback() {")
        self.assertIn('lines.push("加载完成")', render)


if __name__ == "__main__":
    unittest.main()
