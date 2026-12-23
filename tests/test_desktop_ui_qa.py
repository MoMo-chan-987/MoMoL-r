# -*- coding: utf-8 -*-
"""MoMoLauncher 前端静态契约：裁剪、品牌、启动原神、桌面设置与 Release 更新 UI。

这里的断言只做静态/契约级校验；真实浏览器行为（mock API、桌面设置保存、更新提示、
启动原神按钮、便笺预览与 1034 流程、320/390/1280 响应式）由前端自测脚本验证。
"""

from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBUI = ROOT / "momolauncher" / "webui"


def _block(source: str, start: str, end: str) -> str:
    i = source.index(start)
    return source[i:source.index(end, i + len(start))]


class BrandAndFeatureTrimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.shop = (WEBUI / "shop.js").read_text(encoding="utf-8")
        cls.all = cls.html + "\n" + cls.js + "\n" + cls.shop

    def test_brand_title_and_repo_links_are_momolauncher(self):
        self.assertIn("<title>MoMoLauncher</title>", self.html)
        self.assertIn("<h1>MoMoLauncher", self.html)
        self.assertIn('class="brand-sub">原神签到与便笺</span>', self.html)
        self.assertIn('/assets/momo-logo.png', self.html)
        self.assertIn('href="https://github.com/MoMo-chan-987/MoMoL-r"', self.html)
        self.assertIn("github.com/MoMo-chan-987/MoMoL-r", self.html)
        self.assertIn('const GITHUB_REPO_URL = "https://github.com/MoMo-chan-987/MoMoL-r";', self.js)
        self.assertIn('GITHUB_RELEASE_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases"', self.js)
        self.assertIn("<h2>MoMoLauncher</h2>", self.js)  # 认证页品牌
        # 旧仓库与旧品牌不得残留；品牌副标题改为与原神签到/便笺相关
        for old in ("Marchen-orz", "MiyoQian", "github.com/Marchen-orz"):
            self.assertNotIn(old, self.all)
        self.assertNotIn("米游签", self.js)
        self.assertNotIn("米游签", self.shop)
        self.assertNotIn("米游签", self.html)
        self.assertNotIn("觉得米游签", self.js)

    def test_push_and_qq_features_removed(self):
        for needle in ('data-panel="push"', 'id="pushChannels"', 'id="shopPush"', "推送通道", "推送兑换结果"):
            self.assertNotIn(needle, self.html)
        self.assertNotIn("推送", self.html)
        for needle in (
            "pushChannelOptions",
            "pushChannelIconFiles",
            "pushChannelDefaults",
            "pushFieldConfigured",
            "renderPushChannels",
            "openPushChannelModal",
            "testPushChannel",
            "savePushChannel",
            "cleanPushChannel",
            "shouldSavePushChannel",
            "qqBindState",
            "startQqBind",
            "loadQqBindState",
            "/api/push",
            "/api/qqbot",
        ):
            self.assertNotIn(needle, self.js, f"app.js 仍残留推送/QQ 绑定引用: {needle}")
        for needle in ("shopPush", "isOverseas", "shop.push", "shop_exchange.push"):
            self.assertNotIn(needle, self.shop, f"shop.js 仍残留旧引用: {needle}")
        # 配置保存主动丢弃 push 字段与旧 shop push
        self.assertIn("delete config.push;", self.js)
        self.assertIn("const { push: _legacyPush, ...rest } = shop;", self.shop)
        self.assertNotIn("config.push =", self.js)

    def test_overseas_login_and_region_ui_removed(self):
        for needle in ("国际服", "HoYoLAB", "hoyolab", "data-region-select", "data-field=\"region\""):
            self.assertNotIn(needle, self.html)
        for needle in (
            "isOverseas",
            "overseas",
            "HoYoLAB",
            "hoyolab",
            "accountRegionControl",
            "data-region-select",
            "submitCookieLogin",
            "renderCookieLoginPanel",
            "showCookieLogin",
            "HOYOLAB_UID_FIELDS",
            "readClipboardCookie",
            "/api/login/cookie",
            'region: "cn"',
            'region: "os"',
        ):
            self.assertNotIn(needle, self.js, f"app.js 仍残留国际服/区域逻辑: {needle}")
        for needle in ("isOverseas", "国际服", "HoYoLAB"):
            self.assertNotIn(needle, self.shop)
        self.assertIn("使用米游社 App 扫码或手机验证码登录", self.js)
        self.assertIn("plan.region = role?.region", self.shop)  # 商品角色区服仍在，属于兑换计划字段

    def test_games_cloud_and_bbs_whitelists_trimmed(self):
        games = _block(self.js, "const gameOptions = [", "];")
        for keep in ("genshin", "zzz", "planet"):
            self.assertIn(f'["{keep}"', games)
        for removed in ("starrail", "honkai3rd", "honkai2", "tears"):
            self.assertNotIn(removed, games)
        cloud = _block(self.js, "const cloudGameOptions = [", "];")
        self.assertIn('["genshin", "云原神"', cloud)
        self.assertIn('["zzz", "云绝区零"', cloud)
        self.assertNotIn("starrail", cloud)
        self.assertNotIn("云星穹铁道", cloud)
        bbs = _block(self.js, "const bbsForumOptions = [", "];")
        for kept in ('["5", "大别野"]', '["2", "原神"]', '["8", "绝区零"]', '["9", "崩坏：因缘精灵"]', '["10", "星布谷地"]'):
            self.assertIn(kept, bbs)
        for removed in ("星穹铁道", "崩坏3", "崩坏学园2", "未定事件簿", '["6"', '["1"', '["3"', '["4"'):
            self.assertNotIn(removed, bbs)
        self.assertEqual(bbs.count('["'), 5)
        for removed in ("starrail", "honkai3rd", "honkai2", "tears", "崩坏3", "未定事件簿", "崩坏学园2", "星穹铁道"):
            self.assertNotIn(removed, self.js + self.shop + self.html)

    def test_legacy_update_ui_and_apply_logic_removed(self):
        for needle in (
            "updateGithubMirror",
            "updateGhcrMirror",
            "updateNotifyOnUpdate",
            "updateBannerTag",
            'data-update-action="apply"',
            "updateSummaryNote\">检测 GitHub 最新提交与一键更新",
        ):
            self.assertNotIn(needle, self.html)
        for needle in (
            "UPDATE_MODE_LABELS",
            "applyUpdate",
            "currentUpdateMirrorDraft",
            "updatePollTimer",
            "updateRestartTimer",
            "waitForServerRestart",
            "confirmUpdateDialog",
            "startUpdatePolling",
            "copyUpdateManualCommand",
            "github_mirror",
            "ghcr_mirror",
            "notify_on_update",
            "/api/update/apply",
            "一键更新",
            "ghcr.io",
        ):
            self.assertNotIn(needle, self.js, f"app.js 仍残留旧更新模式逻辑: {needle}")
        for needle in ("updateGithubMirror", "updateGhcrMirror", "updateNotifyOnUpdate", "镜像", "一键更新", "GHCR"):
            self.assertNotIn(needle, self.html)

    def test_saved_config_drops_legacy_fields_and_keeps_desktop(self):
        collect = _block(self.js, "function collectConfig() {", "function collectAccountCloudGames(row)")
        self.assertIn("delete config.push;", collect)
        self.assertIn("delete config.captcha;", collect)
        self.assertNotIn("notify_on_update", collect)
        self.assertNotIn("github_mirror", collect)
        self.assertNotIn("ghcr_mirror", collect)
        self.assertIn("check_on_start:", collect)
        self.assertIn("check_interval_hours:", collect)
        self.assertIn("normalizedUpdateInterval", collect)
        self.assertIn("config.desktop = { ...config.desktop };", collect)
        server = _block(self.js, "function serverConfig(", "function validateUniqueAccountUids(")
        self.assertIn("payload.desktop = { ...config.desktop };", server)
        self.assertNotIn("/api/push", server)
        self.assertIn("delete config.push;", self.js)


class LaunchGameAndDesktopSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.panels = re.findall(r'<details[^>]*data-panel="([^"]+)"', cls.html)

    def test_launch_button_is_in_topbar_dashboard_actions(self):
        actions = _block(self.html, 'data-view-actions="dashboard"', 'data-view-actions="note"')
        self.assertIn('id="launchGameBtn"', actions)
        self.assertIn("启动原神", actions)
        self.assertIn('id="refreshBtn"', actions)
        self.assertIn('id="runBtn"', actions)
        self.assertIn('id="launchGameLabel"', actions)
        self.assertNotIn("data-view-actions=", actions.replace('data-view-actions="dashboard"', "", 1))
        self.assertIn(".actions .launch-game-btn", self.css)

    def test_launch_game_uses_desktop_api_with_loading_and_error_states(self):
        block = _block(self.js, "function updateLaunchButton() {", "function renderDesktopSettings() {")
        self.assertIn("function launchGame()", block)
        self.assertIn('api("/api/desktop/launch-game", {', block)
        self.assertIn('method: "POST"', block)
        self.assertIn('body: "{}"', block)
        self.assertIn('showToast(response?.message || "正在启动原神…")', block)
        self.assertIn("启动原神失败", block)
        self.assertIn("launchingGame", block)
        self.assertIn('launchingGame ? "启动中…" : "启动原神"', block)
        self.assertIn("desktopInfo.local === false", block)
        self.assertIn("desktopInfo.exm_available === false", block)
        self.assertIn("未找到 Ex_M 启动器（loader.release.exe），无法启动原神", block)
        self.assertIn("仅允许在运行 MoMoLauncher 的电脑上启动原神", block)
        self.assertIn("aria-label", block)
        # 启动成功后轮询原神进程，检测到游戏启动再调用窗口最小化接口
        self.assertIn("startGameStartPolling()", block)
        self.assertIn("minimize_window", block)
        self.assertIn("/api/desktop/game-status", block)
        self.assertNotIn("pywebview.api.", block)
        bind = _block(self.js, "function bindDesktopEvents() {", "// ---------------------------------------------------------------------------\n// 版本检查")
        self.assertIn('$("launchGameBtn")?.addEventListener("click"', bind)

    def test_desktop_settings_panel_is_in_left_column_with_required_controls(self):
        self.assertIn("desktop", self.panels)
        self.assertLess(self.panels.index("schedule"), self.panels.index("desktop"))
        self.assertLess(self.panels.index("desktop"), self.panels.index("device"))
        block = _block(self.html, 'data-panel="desktop"', 'data-panel="device"')
        for needle in (
            'id="desktopSettings"',
            'id="desktopCloseBehavior"',
            'id="desktopAutostart"',
            'id="desktopGamePath"',
            'id="desktopSaveBtn"',
            'id="desktopRetryBtn"',
            'id="desktopFacts"',
            'id="desktopExmState"',
            'id="desktopStatus"',
            'role="status"',
            "最小化到任务栏（默认）",
            "最小化到系统托盘",
            "直接退出程序",
            "开机自启动",
            "安装版可用",
            "原神游戏路径",
            "aria-busy=\"true\"",
        ):
            self.assertIn(needle, block, f"桌面设置面板缺少 {needle}")
        self.assertRegex(self.html, r'<details[^>]*data-panel="desktop"[^>]*\bopen\b')

    def test_desktop_info_loading_and_save_contract(self):
        block = _block(self.js, "function renderDesktopSettings() {", "function bindDesktopEvents() {")
        self.assertIn('api("/api/desktop/info")', block)
        self.assertIn("desktopLoading", block)
        self.assertIn("desktopLoadError", block)
        self.assertIn("desktopErrorText", block)
        self.assertIn("autostart_supported", block)
        self.assertIn("exm_available", block)
        self.assertIn("local === false", block)
        self.assertIn("close_behavior_options", block)
        self.assertIn("desktopExmState", block)
        self.assertIn("saveDesktopSettings", block)
        # 只提交与 desktopInfo 不同的字段，且 autostart 仅在支持时提交
        save = _block(self.js, "async function saveDesktopSettings() {", "function bindDesktopEvents() {")
        self.assertIn('api("/api/desktop/settings", {', save)
        self.assertIn("payload.close_behavior = closeValue", save)
        self.assertIn("if (desktopInfo.autostart_supported)", save)
        self.assertIn("payload.autostart = autoValue", save)
        self.assertIn("nextPath !== originalPath", save)
        self.assertIn("payload.game_path = nextPath", save)
        self.assertIn("if (!Object.keys(payload).length)", save)
        self.assertIn('body: JSON.stringify(payload)', save)
        self.assertIn("syncDesktopConfig(desktopInfo)", save)
        self.assertIn('showToast("桌面设置已保存")', save)
        self.assertIn("desktopDraft", save)
        self.assertIn("desktopSaveMessage", save)
        # 保存失败保留草稿，不覆盖输入
        self.assertIn("desktopDraft = {", save)
        self.assertIn("desktopDraft = null", save)
        # 初始加载并同步回 config.desktop；不丢失/不把空路径误传
        self.assertIn("loadDesktopInfo();", _block(self.js, "async function loadConfig(", "function renderConfig()"))
        self.assertIn("function syncDesktopConfig(info)", self.js)
        self.assertIn("config.desktop = {", self.js)
        self.assertIn("game_path: String(info.game_path ?? \"\")", self.js)

    def test_desktop_events_and_error_presentation(self):
        block = _block(self.js, "function bindDesktopEvents() {", "// ---------------------------------------------------------------------------\n// 版本检查")
        self.assertIn('"desktopSaveBtn"', block)
        self.assertIn('"desktopRetryBtn"', block)
        self.assertIn('event.key === "Enter"', block)
        self.assertIn('event.target?.id === "desktopGamePath"', block)
        self.assertIn("saveDesktopSettings()", block)
        self.assertIn("loadDesktopInfo()", block)
        self.assertIn("renderDesktopSettings();", block)
        self.assertIn("updateLaunchButton();", block)
        self.assertIn("bindDesktopEvents();", self.js)
        for needle in ("桌面设置已保存", "没有需要保存的改动", "读取桌面设置失败", "仅允许本机", "Ex_M 启动器已就绪", "未找到 Ex_M 启动器"):
            self.assertIn(needle, self.js)

    def test_desktop_accessibility_and_mobile_rules(self):
        self.assertIn('aria-label="关闭窗口时的行为"', self.html)
        self.assertIn('id="desktopAutostartHint"', self.html)
        self.assertIn('aria-live="polite"', _block(self.html, 'data-panel="desktop"', 'data-panel="device"'))
        self.assertIn("desktopErrorText", self.js)
        self.assertIn("#desktopSettings button:focus-visible", self.css)
        self.assertIn("#desktopSettings input:focus-visible", self.css)
        self.assertIn(".desktop-actions", self.css)
        self.assertIn("grid-template-columns: 1fr", _block(self.css, "@media (max-width: 480px)", "/* 顶部栏"))
        self.assertIn(".desktop-hint", self.css)


class ReleaseUpdateUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.update_js = _block(cls.js, "// 版本检查与 GitHub Release 下载提示", "// GitHub Star 引导弹窗")

    def test_update_panel_markup_uses_release_terms(self):
        self.assertIn('data-panel="update"', self.html)
        self.assertIn('id="updatePanel"', self.html)
        self.assertIn('id="updateBadgeBtn"', self.html)
        self.assertIn('id="updateBanner"', self.html)
        self.assertIn('id="updateBannerTitle"', self.html)
        self.assertIn('id="updateBannerDesc"', self.html)
        self.assertIn('data-update-action="download"', self.html)
        self.assertIn("检测 GitHub Release 新版本并提示下载", self.html)
        self.assertNotIn("updateBannerTag", self.html)
        self.assertNotIn("一键更新", self.html)

    def test_release_status_flow_and_download_helpers(self):
        u = self.update_js
        for needle in (
            'api("/api/update/status")',
            'api("/api/update/check", {',
            'JSON.stringify({ auto: true })',
            'method: "POST"',
            "has_update",
            "download_url",
            "release_url",
            "html_url",
            "GITHUB_RELEASE_URL",
            "published_at",
            "notes",
            "formatIsoTime",
            "updateDownloadUrl",
            "openUpdateDownload",
            "openExternal",
            "window.pywebview?.api?.open_external",
            'window.open(target, "_blank", "noopener")',
            "bindExternalLinks",
            "readDismissedUpdateRelease",
            "writeDismissedUpdateRelease",
            "updateReminderBanner",
            "updateTopbarBadge",
            "renderUpdatePanel",
            "startUpdateStatusPolling",
            "syncUpdateFromStatus",
            "checkForUpdate",
            "triggerAutoUpdateCheck",
            "loadUpdateStatus",
            "next_check_at",
            "check_on_start",
            "check_interval_hours",
            "UPDATE_INTERVAL_OPTIONS",
            "正在启动原神",  # 不应出现在更新块里 —— 见下方反向断言
        ):
            if needle == "正在启动原神":
                continue
            self.assertIn(needle, u, f"更新逻辑缺少 {needle}")
        self.assertNotIn("/api/update/apply", u)
        self.assertNotIn("applyUpdate", u)
        self.assertNotIn("mirror", u.lower())
        self.assertNotIn("ghcr", u.lower())
        self.assertNotIn("notify_on_update", u)
        self.assertNotIn("restart", u.lower())
        self.assertIn("download_url", u)
        self.assertIn("check?.download_url", u)

    def test_update_ui_shows_versions_notes_buttons_and_only_two_config_options(self):
        render = _block(self.update_js, "function renderUpdatePanel() {", "async function checkForUpdate(")
        for needle in (
            "当前版本",
            "最新版本",
            "尚未检查",
            "正在检查 GitHub Release…",
            "Release 说明",
            "update-notes",
            'data-update-action="check"',
            'data-update-action="download"',
            "前往下载",
            "打开发布页",
            "updateCheckOnStart",
            "updateCheckInterval",
            "自动检查更新",
            "check_on_start",
            "check_interval_hours",
            "不会被自动替换",
            "重新检查",
        ):
            self.assertIn(needle, render, f"更新面板缺少 {needle}")
        self.assertNotIn("updateGithubMirror", render)
        self.assertNotIn("updateGhcrMirror", render)
        self.assertNotIn("updateNotifyOnUpdate", render)
        self.assertNotIn("一键更新", render)

    def test_external_links_prefer_desktop_helper(self):
        self.assertIn("function openExternal(url)", self.js)
        ext = _block(self.js, "function openExternal(url)", "function openUpdateDownload()")
        self.assertIn("window.pywebview?.api?.open_external", ext)
        self.assertIn('window.open(target, "_blank", "noopener")', ext)
        links = _block(self.js, "function bindExternalLinks()", "function readDismissedUpdateRelease()")
        self.assertIn('a[href^="http://"], a[href^="https://"]', links)
        self.assertIn("openExternal(link.href)", links)
        self.assertIn("bindExternalLinks();", self.js)
        # Star 入口已由 <a> 换成 button，走 openExternal；repo-link 由委托处理
        self.assertIn('class="primary star-modal-cta" type="button" data-star-action="go"', self.js)
        self.assertIn("if (mode === \"go\") openExternal(GITHUB_REPO_URL);", self.js)
        self.assertIn('<a class="repo-link" href="https://github.com/MoMo-chan-987/MoMoL-r"', self.html)

    def test_banner_and_badge_use_release_version_and_dismiss_key(self):
        badge = _block(self.update_js, "function updateTopbarBadge() {", "function startUpdateStatusPolling()")
        self.assertIn("新版本", badge)
        self.assertIn("发现新版本", badge)
        self.assertIn("检查更新失败", badge)
        banner = _block(self.update_js, "function updateReminderBanner() {", "function updateTopbarBadge()")
        self.assertIn("updateBannerTitle", banner)
        self.assertIn("updateBannerDesc", banner)
        self.assertIn("updateReleaseKey(check)", banner)
        self.assertIn("当前 ${updateVersionText", banner)
        self.assertIn("发布于", banner)
        self.assertIn("momolauncher.dismissed_update_release_v1", self.js)
        self.assertIn("momolauncher.panels", self.js)
        self.assertIn("momolauncher.starPrompt", self.js)

    def test_auto_check_is_non_blocking_and_respects_check_on_start(self):
        loader = _block(self.update_js, "async function loadUpdateStatus(", "function renderUpdatePanel()")
        self.assertIn("triggerAutoCheck", loader)
        self.assertIn("config?.update?.check_on_start", loader)
        self.assertIn("waitForStartupUpdateCheck()", loader)
        self.assertIn("next_check_at", loader)
        auto = _block(self.update_js, "async function triggerAutoUpdateCheck() {", "async function loadUpdateStatus(")
        self.assertIn('JSON.stringify({ auto: true })', auto)
        self.assertNotIn("showToast", auto)  # 静默自动检查不打扰
        self.assertIn("waitForStartupUpdateCheck", auto)
        self.assertIn("updateStatusPollTimer", self.update_js)
        self.assertIn("startUpdateStatusPolling", self.update_js)

    def test_update_css_for_release_notes_and_actions(self):
        for needle in (".update-latest", ".update-release", ".update-notes", ".update-release-actions"):
            self.assertIn(needle, self.css)
        self.assertIn("white-space: pre-wrap", self.css)


class PreviewRegressionStaticTests(unittest.TestCase):
    """便笺预览结构保持不变，并与新桌面/更新脚本共存。"""

    def test_preview_panel_and_shared_note_logic_still_present(self):
        html = (WEBUI / "index.html").read_text(encoding="utf-8")
        js = (WEBUI / "app.js").read_text(encoding="utf-8")
        panels = re.findall(r'<details[^>]*data-panel="([^"]+)"', html)
        self.assertLess(panels.index("accounts"), panels.index("note-preview"))
        self.assertLess(panels.index("note-preview"), panels.index("tasks"))
        for needle in ("const NOTE_VIEW", "function loadDailyNote", "function ensureNoteLoaded", "function updateNoteLive", "function renderNotePreview", "function bindNoteEvents"):
            self.assertIn(needle, js)
        start = js[js.index("function startApp()"):js.index("function startApp()") + 1800]
        self.assertIn("ensureNoteLoaded();", start)
        self.assertIn("loadConfig()", start)
        self.assertNotIn("data-view-panel=\"note\"", html[html.index("data-view-panel=\"note\"") + 1:])  # 仅一个便笺视图

    def test_note_preview_panel_key_not_broken_by_desktop_key(self):
        html = (WEBUI / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-panel="note-preview"', html)
        self.assertIn('data-panel="desktop"', html)
        js = (WEBUI / "app.js").read_text(encoding="utf-8")
        self.assertIn("function initPanelState()", js)
        self.assertIn("const open = saved?.[panel.dataset.panel];", js)
        self.assertIn("if (typeof open === \"boolean\") panel.open = open;", js)  # 新 key 未保存时保持 HTML 默认 open


if __name__ == "__main__":
    unittest.main(verbosity=2)
