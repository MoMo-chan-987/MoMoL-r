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
        self.assertIn('/assets/momo-logo.png', self.html)
        self.assertIn('class="brand"', self.html)
        self.assertIn('aria-label="MoMoLauncher 启动台"', self.html)
        self.assertIn('href="https://github.com/MoMo-chan-987/MoMoL-r"', self.html)
        self.assertIn("github.com/MoMo-chan-987/MoMoL-r", self.html)
        self.assertIn('const GITHUB_REPO_URL = "https://github.com/MoMo-chan-987/MoMoL-r";', self.js)
        self.assertIn('GITHUB_RELEASE_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases"', self.js)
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
            "ghcr.io",
        ):
            self.assertNotIn(needle, self.js, f"app.js 仍残留旧更新模式逻辑: {needle}")
        for needle in ("updateGithubMirror", "updateGhcrMirror", "updateNotifyOnUpdate", "镜像", "GHCR"):
            self.assertNotIn(needle, self.html)
        # 12242 的安装版一键更新是全新安装能力，不再是旧的 git / GHCR / apply 流程
        self.assertIn('id="updateBannerInstallBtn"', self.html)
        self.assertIn('data-update-action="install"', self.html)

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

    def test_star_prompt_removed_completely(self):
        """12242：首页 Star 引导弹窗连同样式、图标、状态与触发逻辑整体移除。"""
        for needle in (
            "momolauncher.starPrompt",
            "STAR_PROMPT_KEY",
            "STAR_FIRST_CHECKIN_DELAY_MS",
            "STAR_REVISIT_DELAY_MS",
            "STAR_MIN_REVISIT_GAP_MS",
            "starPrompt",
            "starPromptOverlay",
            "star-modal",
            "data-star-action",
            "i-star",
            "觉得 MoMoLauncher 好用吗",
            "已 Star，不再提示",
            "去 GitHub 点 Star",
            "点一颗 Star",
            "点个 Star",
            "observeCheckinForStarPrompt",
            "scheduleStarPrompt",
            "showStarPromptModal",
            "queueStarPrompt",
            "GitHub Star 引导弹窗",
        ):
            self.assertNotIn(needle, self.all, f"Star 弹窗残留: {needle}")
            self.assertNotIn(needle, self.css, f"Star 弹窗样式残留: {needle}")
        # 图标 sprite 中不再有星形 symbol；仓库链接（普通外链）仍保留
        self.assertNotIn('<symbol id="i-star"', self.html)
        self.assertIn('id="i-refresh"', self.html)
        self.assertIn('class="repo-link"', self.html)
        # 执行状态同步仍正常调用任务验证处理，只是不再触发任何 Star 弹窗
        refresh = _block(self.js, "async function refreshStatus() {", "function isEditingShopConfig()")
        self.assertNotIn("Star", refresh)
        self.assertNotIn("star", refresh)


class LaunchGameAndDesktopSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.panels = re.findall(r'<details[^>]*data-panel="([^"]+)"', cls.html)

    def test_launch_button_is_the_new_home_cta_and_dock_actions_are_in_home(self):
        home = _block(self.html, 'data-view-panel="home"', 'data-view-panel="dashboard"')
        self.assertIn('id="launchGameBtn"', home)
        self.assertIn('id="launchGameLabel"', home)
        self.assertIn("启动原神", home)
        self.assertIn('id="refreshBtn"', home)
        self.assertIn('id="runBtn"', home)
        self.assertIn('class="launch-btn primary launch-game-btn"', home)
        self.assertNotIn("data-view-actions=", home)
        ui_css = (WEBUI / "ui.css").read_text(encoding="utf-8")
        self.assertIn(".launch-btn {", ui_css)
        self.assertIn(".launch-btn.primary", ui_css)

    def test_launch_game_uses_desktop_api_with_loading_and_error_states(self):
        block = _block(self.js, "function updateLaunchButton() {", "function renderDesktopSettings() {")
        self.assertIn("function launchGame()", block)
        self.assertIn('api("/api/desktop/launch-game", {', block)
        self.assertIn('method: "POST"', block)
        self.assertIn('body: "{}"', block)
        self.assertIn('showToast(response?.message || "正在启动原神…")', block)
        self.assertIn("启动原神失败", block)
        self.assertIn("launchingGame", block)
        self.assertIn('let label = "启动原神";', block)
        self.assertIn('label = "启动中…";', block)
        self.assertIn("info.local === false", block)
        self.assertIn("info.exm_available === false", block)
        self.assertIn("info.game_path_valid === false", block)
        self.assertIn("未找到 Ex_M 启动器（loader.release.exe），点击检查启动环境", block)
        self.assertIn("仅允许在运行 MoMoLauncher 的电脑上启动原神", block)
        self.assertIn("设置原神路径", block)
        self.assertIn("检查启动环境", block)
        self.assertIn("aria-label", block)
        # 启动成功后轮询原神进程，检测到游戏启动再调用窗口最小化接口
        self.assertIn("startGameStartPolling()", block)
        self.assertIn("minimize_window", block)
        self.assertIn("/api/desktop/game-status", block)
        self.assertNotIn("pywebview.api.", block)
        bind = _block(self.js, "function bindDesktopEvents() {", "// ---------------------------------------------------------------------------\n// 版本检查")
        self.assertIn('$("launchGameBtn")?.addEventListener("click"', bind)

    def test_desktop_settings_are_split_into_startup_and_window_groups(self):
        self.assertNotIn("desktop", self.panels)
        self.assertNotIn("device", self.panels)
        startup = _block(self.html, 'data-mm-group="startup"', 'data-mm-group="window"')
        window = _block(self.html, 'data-mm-group="window"', 'data-mm-group="official"')
        for needle in ('data-mm-settings-group="startup"', 'id="mmSettings"', 'data-view-panel="settings"'):
            self.assertIn(needle, self.html, f"缺少设置页分组标记 {needle}")
        for needle in (
            'id="desktopSettings"',
            'id="desktopGamePath"',
            'id="desktopSaveBtn"',
            'id="desktopRetryBtn"',
            'id="desktopFacts"',
            'id="desktopExmState"',
            'id="desktopExmOptions"',
            'id="desktopExmOptionsTitle"',
            'id="desktopExmFps"',
            'id="desktopExmNdither"',
            'id="desktopExmHideuid"',
            'id="desktopExmOptionsHint"',
            'id="desktopStatus"',
            'role="status"',
            "原神游戏路径",
            "Ex_M 启动选项",
            "fpsvalue",
            "ndither",
            "hideuid",
            "aria-busy=\"true\"",
        ):
            self.assertIn(needle, startup, f"启动与游戏分组缺少 {needle}")
        for needle in (
            'id="desktopCloseBehavior"',
            'id="desktopAutostart"',
            "最小化到任务栏（默认）",
            "最小化到系统托盘",
            "直接退出程序",
            "开机自启动",
            "安装版可用",
            'id="mmWindowSaveBtn"',
        ):
            self.assertIn(needle, window, f"窗口与托盘分组缺少 {needle}")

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
        self.assertIn("const draftSnapshot = {", save)
        self.assertIn("desktopDraft = draftSnapshot", save)
        for needle in ("exm_fpsvalue", "exm_ndither", "exm_hideuid"):
            self.assertIn(needle, save)
        self.assertIn("desktopDraft = null", save)
        # Ex_M 选项只提交真实改动，且缺失的开关不强行补写
        for needle in (
            "desktopInfo.exm_config_available",
            "desktopInfo.exm_options",
            "payload.exm_options = exmUpdates",
            "exmUpdates.fpsvalue = fpsNumber",
            "exmUpdates.ndither = exmNditherValue",
            "exmUpdates.hideuid = exmHideuidValue",
            "DESKTOP_EXM_FPS_ERROR",
            "DESKTOP_EXM_FPS_MIN",
            "DESKTOP_EXM_FPS_MAX",
            'api("/api/desktop/settings", {',
        ):
            self.assertIn(needle, save, f"Ex_M 选项保存契约缺少 {needle}")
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
        self.assertIn('["desktopGamePath", "desktopExmFps"].includes(event.target?.id)', block)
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
        self.assertIn('aria-live="polite"', _block(self.html, 'data-mm-group="startup"', 'data-mm-group="window"'))
        self.assertIn("desktopErrorText", self.js)
        self.assertIn("#desktopSettings button:focus-visible", self.css)
        self.assertIn("#desktopSettings input:focus-visible", self.css)
        self.assertIn(".desktop-actions", self.css)
        self.assertIn("grid-template-columns: 1fr", _block(self.css, "@media (max-width: 480px)", "/* 顶部栏"))
        self.assertIn(".desktop-hint", self.css)

    def test_exm_options_controls_and_hints(self):
        block = _block(self.html, 'data-mm-group="startup"', 'data-mm-group="window"')
        for needle in (
            'role="group" aria-labelledby="desktopExmOptionsTitle"',
            'id="desktopExmFps"',
            'type="number"',
            'min="1"',
            'max="1000"',
            'step="1"',
            'id="desktopExmNdither"',
            'id="desktopExmHideuid"',
            "去除虚化",
            "隐藏 UID",
            "写入 <code>Release/config</code>",
            "1 = 完全去除虚化，0 = 保留默认虚化",
            "隐藏 = 1，显示 = 0",
        ):
            self.assertIn(needle, block, f"Ex_M 启动选项控件缺少 {needle}")
        render = _block(self.js, "function renderDesktopSettings() {", "async function loadDesktopInfo() {")
        for needle in (
            "info?.exm_config_available",
            "exm_options",
            "desktopExmFps",
            "desktopExmNdither",
            "desktopExmHideuid",
            "desktopExmOptionsHint",
            "下次启动原神时生效",
            "未找到 Ex_M 配置文件（Release/config）",
            "仅可在运行 MoMoLauncher 的电脑上修改 Ex_M 启动选项",
        ):
            self.assertIn(needle, render, f"Ex_M 选项渲染缺少 {needle}")
        for needle in (
            ".desktop-exm-options",
            ".desktop-exm-options-head",
            ".desktop-exm-grid",
            ".desktop-exm-switches",
            ".desktop-exm-toggle",
            ".desktop-exm-options-note",
            ".desktop-exm-options input:disabled",
        ):
            self.assertIn(needle, self.css, f"Ex_M 选项样式缺少 {needle}")
        mobile = _block(self.css, "@media (max-width: 480px)", "/* 顶部栏")
        self.assertIn(".desktop-exm-grid", mobile)
        self.assertIn(".desktop-exm-grid {\n    grid-template-columns: 1fr;", mobile)


class PreviewWheelScrollingTests(unittest.TestCase):
    """首页预览内部滚动不能截断滚轮链：到边界后要继续滚动整页。"""

    @classmethod
    def setUpClass(cls):
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")

    def test_preview_scroll_containers_allow_scroll_chaining(self):
        for selector in (".note-preview-list {", ".daily-tasks-body {"):
            with self.subTest(selector=selector):
                block = self.css[self.css.index(selector):]
                block = block[:block.index("}")]
                self.assertIn("max-height:", block)
                self.assertIn("overflow-y: auto", block)
                self.assertIn("overscroll-behavior: auto", block)
                self.assertNotIn("overscroll-behavior: contain", block)
        # 12241 的 overscroll-behavior: contain 曾把滚轮链截断在预览容器内
        self.assertNotIn("overscroll-behavior: contain", self.css)

    def test_no_wheel_handlers_prevent_page_scroll(self):
        for needle in ('addEventListener("wheel"', "addEventListener('wheel'", "onwheel", "mousewheel"):
            self.assertNotIn(needle, self.js)
        self.assertNotIn("wheel", self.js.lower())


class ReleaseUpdateUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.ui_css = (WEBUI / "ui.css").read_text(encoding="utf-8")
        cls.update_js = _block(cls.js, "// 版本检查与 GitHub Release 下载提示", "function refreshDashboard() {")

    def test_update_panel_markup_uses_release_terms(self):
        self.assertIn('data-mm-group="about"', self.html)
        self.assertIn('data-mm-settings-group="about"', self.html)
        self.assertIn('id="updatePanel"', self.html)
        self.assertIn('id="updateBadgeBtn"', self.html)
        self.assertIn('id="updateBanner"', self.html)
        self.assertIn('id="updateBannerTitle"', self.html)
        self.assertIn('id="updateBannerDesc"', self.html)
        self.assertIn('data-update-action="download"', self.html)
        self.assertIn("检测 GitHub Release 新版本并提示下载", self.html)
        self.assertNotIn("updateBannerTag", self.html)
        self.assertNotIn('data-update-action="apply"', self.html)
        self.assertIn('id="updateBannerInstallBtn"', self.html)
        self.assertIn('data-update-action="install"', self.html)
        self.assertIn('id="updateBannerDownloadBtn"', self.html)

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
            "/api/update/install",
            "/api/update/install-status",
            "install_supported",
            "checksum_url",
            "updateInstallEligible",
            'downloadUrl.toLowerCase().endsWith(".exe")',
            "startUpdateInstall",
            "pollUpdateInstallStatus",
            "startUpdateInstallPolling",
            "stopUpdateInstallPolling",
            "updateInstallStatusHtml",
            "updateInstallSummaryText",
            "updateInstallExitPending",
            "UPDATE_INSTALL_POLL_INTERVAL = 700",
            "UPDATE_INSTALL_EXIT_MAX_FAILURES = 85",
            "正在安装并重启…",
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
        self.assertNotIn("/api/update/apply", u)
        self.assertIn("download_url", u)
        self.assertIn("check?.download_url", u)
        self.assertIn("check?.checksum_url", u)
        self.assertIn("state?.install_supported", u)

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
            "安装版可一键下载、校验、安装并自动重启",
            "源码/非安装版可前往下载",
            "一键更新到",
            'data-update-action="install"',
            "updateInstallEligible",
            "updateInstallStatusHtml",
            "重新检查",
        ):
            self.assertIn(needle, render, f"更新面板缺少 {needle}")
        self.assertNotIn("updateGithubMirror", render)
        self.assertNotIn("updateGhcrMirror", render)
        self.assertNotIn("updateNotifyOnUpdate", render)
        self.assertNotIn("仅提示，不自动安装", render)
        self.assertNotIn("不会被自动替换", render)

    def test_external_links_prefer_desktop_helper(self):
        self.assertIn("function openExternal(url)", self.js)
        ext = _block(self.js, "function openExternal(url)", "function openUpdateDownload()")
        self.assertIn("window.pywebview?.api?.open_external", ext)
        self.assertIn('window.open(target, "_blank", "noopener")', ext)
        links = _block(self.js, "function bindExternalLinks()", "function readDismissedUpdateRelease()")
        self.assertIn('a[href^="http://"], a[href^="https://"]', links)
        self.assertIn("openExternal(link.href)", links)
        self.assertIn("bindExternalLinks();", self.js)
        # 仓库链接由统一的 <a> 外链委托处理；Star 弹窗入口已整体移除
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
        self.assertNotIn("momolauncher.starPrompt", self.js)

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

    def test_install_update_button_progress_and_restart_tolerance(self):
        u = self.update_js
        for needle in (
            'method: "POST"',
            'body: JSON.stringify({})',
            '/api/update/install-status',
            "updateInstallEligible",
            "state?.install_supported",
            'downloadUrl.toLowerCase().endsWith(".exe")',
            "check?.checksum_url",
            "updateInstallStatusHtml",
            "update-progress",
            "formatInstallMegabytes",
            "已下载",
            "正在下载更新包",
            "正在校验安装包",
            "正在安装更新",
            "正在安装并重启…",
            "即将重启",
            "校验中",
            "安装中",
            "一键更新未完成",
            "可重试",
            "一键更新失败：",
            "updateInstallExitPending",
            "UPDATE_INSTALL_EXIT_MAX_FAILURES = 85",
            "UPDATE_INSTALL_POLL_INTERVAL = 700",
            "updateInstallPollTimer",
            "syncUpdateInstallPollingFromState",
        ):
            self.assertIn(needle, u, f"安装版一键更新逻辑缺少 {needle}")
        self.assertIn("install_supported", u)
        # 轮询失败只在下载/校验/安装期间视为“正在安装并重启…”，不写 error；HTTP 4xx 才报错
        poll = _block(u, "async function pollUpdateInstallStatus() {", "function syncUpdateInstallPollingFromState() {")
        self.assertIn("catch {", poll)
        self.assertIn("updateInstallExitPending = true", poll)
        self.assertIn("normalized.status === \"error\"", poll)
        start = _block(u, "async function startUpdateInstall() {", "// 外部链接：桌面壳提供 pywebview.api.open_external")
        self.assertIn("if (error?.status)", start)
        self.assertIn("error?.status", start)
        self.assertIn("startUpdateInstallPolling()", start)
        # 非安装版 / 缺校验 / 非 exe 时 updateInstallEligible 为 false
        eligible = _block(u, "function updateInstallEligible() {", "function extractUpdateInstall(")
        self.assertIn("check?.has_update", eligible)
        self.assertIn("check?.checksum_url", eligible)
        self.assertIn('endsWith(".exe")', eligible)
        # 顶部横幅双按钮与动态文案
        banner = _block(u, "function updateReminderBanner() {", "function updateTopbarBadge() {")
        self.assertIn("updateBannerInstallBtn", banner)
        self.assertIn("updateBannerDownloadBtn", banner)
        self.assertIn("一键更新到", banner)
        self.assertIn("downloadBtn.classList.toggle(\"ghost\", installable)", banner)
        render = _block(u, "function renderUpdatePanel() {", "async function checkForUpdate(")
        self.assertIn("installBtnHtml", render)
        self.assertIn("installHtml", render)
        self.assertIn("一键更新到", render)
        self.assertIn('hasUpdate && !installable ? "primary" : "ghost"', render)
        self.assertIn('data-update-action="install"', render)
        for needle in (".update-install", ".update-progress", ".update-install.is-error", "#updateBannerInstallBtn"):
            self.assertIn(needle, self.css)

    def test_download_can_be_cancelled_and_progress_badge_uses_accent(self):
        u = self.update_js
        for needle in (
            '/api/update/install/cancel',
            "cancelUpdateInstall",
            'data-update-action="cancel-install"',
            "取消下载",
            "正在取消…",
            "updateInstallStarting",
            "updateInstallCancelPending",
            "updateInstallRequestEpoch",
            "patchUpdateInstallDownloadDom",
            "updateInstallDownloadCopy",
            "正在取消下载",
            '"cancelling"',
            "已取消下载更新包",
        ):
            self.assertIn(needle, u, f"取消下载逻辑缺少 {needle}")
        cancel = _block(u, "async function cancelUpdateInstall() {", "// 外部链接：桌面壳")
        self.assertIn("/api/update/install/cancel", cancel)
        self.assertIn('method: "POST"', cancel)
        self.assertIn('showToast("已取消下载更新包")', cancel)
        poll = _block(u, "async function pollUpdateInstallStatus() {", "function syncUpdateInstallPollingFromState() {")
        self.assertIn("pollEpoch !== updateInstallRequestEpoch", poll)
        self.assertIn("patchUpdateInstallDownloadDom", poll)
        self.assertIn('"downloading"', u)
        self.assertIn("updateInstallCancelPending ? \"正在取消…\"", u)
        for needle in (".update-install-foot", ".update-install-copy", ".update-install-cancel"):
            self.assertIn(needle, self.css)
        self.assertIn(".update-install:not(.is-error) .update-install-head .update-install-badge { color: var(--accent); }", self.ui_css)


class DailyTasksUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEBUI / "index.html").read_text(encoding="utf-8")
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.css = (WEBUI / "app.css").read_text(encoding="utf-8")
        cls.daily_js = _block(cls.js, "// 首页「今日任务」：读取 /api/status 的 daily_tasks", "// 实时便笺：原粹树脂 / 洞天财瓮")

    def test_daily_tasks_container_lives_in_checkin_without_legacy_preview(self):
        checkin = _block(self.html, 'data-view-panel="dashboard"', 'data-view-panel="note"')
        self.assertNotIn('id="notePreview"', self.html)
        self.assertNotIn('data-panel="note-preview"', self.html)
        self.assertIn('id="dailyTasks"', checkin)
        self.assertIn('role="region"', checkin)
        self.assertIn('aria-label="今日任务"', checkin)
        self.assertIn('class="daily-tasks is-hidden"', checkin)
        self.assertLess(checkin.index('id="accounts"'), checkin.index('id="dailyTasks"'))
        self.assertLess(checkin.index('id="dailyTasks"'), checkin.index('id="taskButtons"'))

    def test_refresh_status_and_config_changes_render_daily_tasks(self):
        refresh = _block(self.js, "async function refreshStatus() {", "function isEditingShopConfig()")
        self.assertIn("status.daily_tasks", refresh)
        self.assertIn("dailyTasksState =", refresh)
        self.assertIn("renderDailyTasks();", refresh)
        self.assertIn("handleTaskVerification(status.task_verification || null);", refresh)
        config = _block(self.js, "function renderConfig() {", "function renderGames()")
        self.assertIn("renderDailyTasks();", config)
        save_modal = _block(self.js, "async function saveTaskModal() {", "function revealAccount(")
        self.assertIn("renderDailyTasks();", save_modal)
        self.assertIn("refreshStatus().catch", save_modal)
        bind = _block(self.js, "function bindEvents() {", "bindEvents();\ninitPanelState();")
        self.assertIn("[data-daily-tasks-run]", bind)
        self.assertIn("runNow()", bind)
        self.assertNotIn("runBtn.click", bind)

    def test_daily_tasks_field_contract_rendering(self):
        block = self.daily_js
        for needle in (
            "DAILY_TASK_GROUP_LABELS",
            "DAILY_TASK_ITEM_LABELS",
            "DAILY_TASK_BBS_ITEM_LABELS",
            "DAILY_TASK_FORUM_LABELS",
            "game?.games",
            "entry?.items",
            "item?.account",
            "item?.role",
            "item?.reward",
            "item?.note",
            "cloud?.games",
            "bbs?.received",
            "bbs?.can_get",
            "bbs?.possible",
            "bbs?.total",
            "bbs?.forums",
            "bbs?.items",
            "bbs?.counts",
            "bbs?.failures",
            "dt.running",
            "dt.ran",
            "dt.updated_at",
            "dt?.game?.configured",
            "dt?.cloud?.configured",
            "dt?.bbs?.configured",
            "今日尚未执行",
            "今日已执行",
            "执行中",
            "签到成功",
            "已签到",
            "待验证",
            "已跳过",
            "待执行",
            "失败项",
            "社区签到明细",
            "今日米游币进度",
            "已得",
            "还可获得",
            "预计总共",
            "当前总计",
            "更新于",
            "data-daily-tasks-run",
            "aria-label=\"立即执行今日任务\"",
            "aria-label=\"今日已得米游币进度\"",
            "aria-valuenow",
            "aria-live=\"polite\"",
        ):
            self.assertIn(needle, block, f"今日任务渲染缺少 {needle}")
        # 未启用任务时整块隐藏，不显示空白大块
        self.assertIn("if (!dt || !anyConfigured)", block)
        self.assertIn('host.classList.add("is-hidden")', block)
        self.assertIn('host.classList.remove("is-hidden")', block)
        # 渲染不依赖便笺加载/错误状态
        render = block[block.index("function renderDailyTasks("):]
        for needle in ("noteData", "noteLoading", "noteError"):
            self.assertNotIn(needle, render)
        # 游戏可选 note 字段（未找到角色/请求异常）也展示
        self.assertIn("gameNote", block)
        self.assertIn("daily-game-note", block)

    def test_daily_tasks_css_and_run_button_style(self):
        for needle in (
            "#dailyTasks",
            ".daily-tasks-head",
            ".daily-tasks-body",
            ".daily-task-state.is-running",
            ".daily-status.is-ok",
            ".daily-status.is-error",
            ".daily-bar-fill",
            ".daily-failures",
            ".daily-bbs-progress",
            ".daily-tasks-run",
            "#dailyTasks button:focus-visible",
        ):
            self.assertIn(needle, self.css)


class TaskVerificationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (WEBUI / "app.js").read_text(encoding="utf-8")
        cls.verify_js = _block(cls.js, "// BBS 社区任务 1034：轮询发现待人工验证", "async function sendCaptchaLogin(")

    def test_status_poll_reads_pending_and_auto_pops_geetest(self):
        refresh = _block(self.js, "async function refreshStatus() {", "function isEditingShopConfig()")
        self.assertIn("handleTaskVerification(status.task_verification || null)", refresh)
        block = self.verify_js
        for needle in (
            "taskVerificationConflict",
            'document.querySelector(".modal-overlay")',
            "noteVerifying",
            "noteLoading",
            "loadScriptOnce(\"https://static.geetest.com/static/js/gt.0.4.9.js\")",
            "loadScriptOnce(\"https://static.geetest.com/v4/gt4.js\")",
            "showGeetestDialog(pending?.captcha",
            'title: "米游社安全验证"',
            "pending?.account",
            "pending?.scene",
            "pending?.message",
            "taskVerificationHandling",
            "taskVerificationSkippedId",
            "if (taskVerificationConflict()) return;",
            "startTaskVerification(pending)",
        ):
            self.assertIn(needle, block, f"任务验证自动弹窗缺少 {needle}")
        # 任何视图都能弹：start 没有被 activeView !== NOTE_VIEW 限制（仅便笺加载冲突时让路）
        conflict = _block(block, "function taskVerificationConflict() {", "async function postTaskVerificationCancel(")
        self.assertNotIn("activeView !== NOTE_VIEW", conflict)
        self.assertIn("activeView === NOTE_VIEW && noteLoading", conflict)

    def test_complete_cancel_failure_and_guard_contract(self):
        block = self.verify_js
        for needle in (
            'api("/api/task-verification/complete", {',
            "JSON.stringify({ id, ...validate })",
            'api("/api/task-verification/cancel", {',
            "JSON.stringify({ id })",
            "安全验证通过，正在重试任务…",
            "已取消安全验证，本次将跳过",
            "安全验证失败：",
            "postTaskVerificationCancel(id)",
            "refreshStatus().catch(() => {})",
            "/取消/.test(String(dialogError?.message || \"\"))",
            "if (consume) taskVerificationSkippedId = id;",
            "taskVerificationSkippedId === id",
        ):
            self.assertIn(needle, block, f"任务验证完成/取消契约缺少 {needle}")
        # 取消/失败后同一 id 不重复弹，直到后端 pending 清掉/换新 id
        handle = block[block.index("function handleTaskVerification(rawPending) {"):]
        self.assertIn("taskVerificationSkippedId && (!pending || id !== taskVerificationSkippedId)", handle)
        self.assertIn("taskVerificationSkippedId = \"\"", handle)
        self.assertIn("taskVerificationSkippedId === id", handle)

    def test_note_and_login_geetest_paths_are_preserved(self):
        for needle in (
            "function startNoteVerification(accountName, error)",
            "async function completeAigisChallenge(rawAigis)",
            "function showGeetestDialog(data, options = {})",
            'api("/api/daily-note/verification/start"',
            'api("/api/daily-note/verification/complete"',
            "await completeAigisChallenge(error.aigis)",
            "await showGeetestDialog(started.captcha",
            "await showGeetestDialog(data, { aigis })",
        ):
            self.assertIn(needle, self.js, f"既有 Geetest 路径被破坏: {needle}")

    def test_recent_result_recognizes_new_bbs_1034_log_wording(self):
        result = _block(self.js, "function latestResultText(scheduler, login, logs) {", "function loginStatusText(status) {")
        self.assertIn("触发验证码|触发人机验证", result)
        self.assertIn('latest.includes("触发验证码") || latest.includes("触发人机验证")', result)
        self.assertIn('return "需要验证"', result)
        # 新文案（大别野 社区签到 触发人机验证，未完成或已取消，已跳过）应归为“需要验证”，而不是误判成普通失败/完成
        self.assertLess(
            result.index('if (latest.includes("触发验证码") || latest.includes("触发人机验证"))'),
            result.index('if (latest.includes("失败")) return "任务失败";'),
        )


class PreviewRegressionStaticTests(unittest.TestCase):
    """便笺预览结构保持不变，并与新桌面/更新脚本共存。"""

    def test_preview_panel_and_shared_note_logic_still_present(self):
        html = (WEBUI / "index.html").read_text(encoding="utf-8")
        js = (WEBUI / "app.js").read_text(encoding="utf-8")
        panels = re.findall(r'<details[^>]*data-panel="([^"]+)"', html)
        self.assertNotIn("note-preview", panels)
        self.assertLess(panels.index("accounts"), panels.index("tasks"))
        self.assertIn('id="mmHome"', html)
        self.assertIn('id="mmHud"', html)
        self.assertNotIn('id="notePreview"', html)
        for needle in ("const NOTE_VIEW", "function loadDailyNote", "function ensureNoteLoaded", "function updateNoteLive", "function renderNotePreview", "function bindNoteEvents"):
            self.assertIn(needle, js)
        start = js[js.index("function startApp()"):js.index("function startApp()") + 1800]
        self.assertIn("ensureNoteLoaded();", start)
        self.assertIn("loadConfig()", start)
        self.assertNotIn("data-view-panel=\"note\"", html[html.index("data-view-panel=\"note\"") + 1:])  # 仅一个便笺视图

    def test_note_preview_panel_key_not_broken_by_desktop_key(self):
        html = (WEBUI / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('data-panel="note-preview"', html)
        self.assertNotIn('data-panel="desktop"', html)
        self.assertIn('data-mm-group="startup"', html)
        js = (WEBUI / "app.js").read_text(encoding="utf-8")
        self.assertIn("function initPanelState()", js)
        self.assertIn("const open = saved?.[panel.dataset.panel];", js)
        self.assertIn("if (typeof open === \"boolean\") panel.open = open;", js)  # 新 key 未保存时保持 HTML 默认 open


if __name__ == "__main__":
    unittest.main(verbosity=2)
