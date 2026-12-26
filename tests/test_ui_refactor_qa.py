# -*- coding: utf-8 -*-
"""Gate B/C UI refactor static QA: new shell, official frontend, fonts and native frame."""

from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEBUI = ROOT / "momolauncher" / "webui"


def _read(name: str) -> str:
    return (WEBUI / name).read_text(encoding="utf-8")


def _block(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


class NewShellStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _read("index.html")
        cls.js = _read("app.js")
        cls.css = _read("ui.css")
        cls.home = _read("home.js")
        cls.official = _read("official.js")
        cls.settings = _read("settings.js")
        cls.shell = _read("shell.js")

    def test_rail_has_five_icon_only_views_in_approved_order(self):
        rail = _block(self.html, '<nav class="rail-nav"', "</nav>")
        for name in ("home", "note", "dashboard", "shop", "settings"):
            self.assertEqual(rail.count(f'data-view="{name}"'), 1)
        self.assertEqual(
            [rail.index(f'data-view="{name}"') for name in ("home", "note", "dashboard", "shop", "settings")],
            sorted(rail.index(f'data-view="{name}"') for name in ("home", "note", "dashboard", "shop", "settings")),
        )
        self.assertNotIn("view-switch", self.html)
        self.assertEqual(self.html.count("data-view-panel="), 5)
        for view in ("home", "dashboard", "shop", "note", "settings"):
            self.assertEqual(self.html.count(f'data-view-panel="{view}"'), 1)
        self.assertIn('let activeView = "home";', self.js)
        self.assertIn('const VIEW_ORDER = ["home", "note", "dashboard", "shop", "settings"];', self.js)

    def test_initial_client_area_matches_official_launcher_1280x720_with_compact_layout(self):
        app = (ROOT / "momolauncher" / "desktop" / "app.py").read_text(encoding="utf-8")
        self.assertIn("1295×727", app)
        self.assertIn("@media (min-width: 1101px) and (max-height: 760px)", self.css)
        self.assertIn("--news-card-w: 360px;", self.css)
        self.assertIn("--hud-w: 214px;", self.css)
        self.assertIn(".hud { padding: 8px 10px 9px; border-radius: 16px; }", self.css)

    def test_news_banner_cover_is_clickable_link_with_controls_above(self):
        home = _read("home.js")
        self.assertIn("const coverUrl = current.link || newsUrl;", home)
        self.assertIn(
            '<a class="nc-cover-link" href="${esc(coverUrl)}" target="_blank" rel="noopener noreferrer" aria-label="打开官方活动页面">',
            home,
        )
        self.assertIn('</a><button class="banner-nav banner-prev"', home)
        self.assertIn(".nc-cover-link { position: absolute; inset: 0; display: block; color: inherit; text-decoration: none; cursor: pointer; }", self.css)
        self.assertIn(".nc-cover .banner-nav, .nc-cover .banner-dots, .nc-cover .banner-pause { z-index: 2; }", self.css)

    def test_home_is_launch_first_with_compact_hud_and_no_preview_or_topbar_actions(self):
        home = _block(self.html, 'data-view-panel="home"', 'data-view-panel="dashboard"')
        for needle in ('id="launchGameBtn"', 'id="launchGameLabel"', 'id="runBtn"', 'id="refreshBtn"', 'id="mmGearBtn"', 'id="mmHud"', 'id="mmDock"', 'id="mmNewsCard"', 'id="mmOnboarding"', 'id="mmLocalNote"'):
            self.assertIn(needle, home)
        self.assertNotIn('id="notePreview"', self.html)
        self.assertNotIn("data-panel=\"note-preview\"", self.html)
        self.assertNotIn("data-view-actions=", home)
        self.assertNotIn("Ex_M 已就绪", home)
        self.assertNotIn("启动后自动最小化", home)
        self.assertIn("mmNewsCard", self.home)
        self.assertIn("left-stack", self.html)
        self.assertIn('id="mmGalleryBtn"', self.html)
        self.assertIn('id="mmLogsBtn"', self.html)

    def test_daily_tasks_and_legacy_settings_live_in_new_views_and_all_legacy_ids_survive(self):
        checkin = _block(self.html, 'data-view-panel="dashboard"', 'data-view-panel="note"')
        self.assertIn('id="dailyTasks"', checkin)
        self.assertLess(checkin.index('id="accounts"'), checkin.index('id="dailyTasks"'))
        self.assertLess(checkin.index('id="dailyTasks"'), checkin.index('id="taskButtons"'))
        for needle in ('id="scheduleEnable"', 'id="scheduleTime"', 'id="scheduleJitter"', 'id="runOnStart"'):
            self.assertIn(needle, checkin)
        settings = _block(self.html, 'data-view-panel="settings"', 'id="mmAccountPop"')
        for needle in ('id="desktopSettings"', 'id="desktopGamePath"', 'id="desktopSaveBtn"', 'id="desktopCloseBehavior"', 'id="desktopAutostart"', 'id="mmWindowSaveBtn"', 'id="devicePanel"', 'id="logs"', 'id="updatePanel"', 'id="updateBanner"'):
            self.assertIn(needle, settings)
        self.assertIn('id="updateBadgeBtn"', self.html)
        for group in ("startup", "window", "official", "diagnostics", "about"):
            self.assertIn(f'data-mm-settings-group="{group}"', settings)
            self.assertIn(f'data-mm-group="{group}"', settings)
        self.assertIn('id="notes"'.replace("notes", "noteRefreshBtn"), self.html)
        self.assertNotIn("data-panel=\"desktop\"", self.html)
        self.assertNotIn("data-panel=\"update\"", self.html)

    def test_no_custom_window_chrome_after_frameless_fallback(self):
        for needle in ("mmMinimizeBtn", "mmMaximizeBtn", "mmCloseWindowBtn", "window-controls", "frameless=True"):
            self.assertNotIn(needle, self.html)
        app = (ROOT / "momolauncher" / "desktop" / "app.py").read_text(encoding="utf-8")
        self.assertIn("frameless=False", app)
        self.assertRegex(app, r"DEFAULT_WIDTH\s*=\s*1295")
        self.assertRegex(app, r"DEFAULT_HEIGHT\s*=\s*727")
        self.assertRegex(app, r"MIN_WIDTH\s*=\s*996")
        self.assertRegex(app, r"MIN_HEIGHT\s*=\s*700")
        self.assertIn('background_color="#100A1B"', app)

    def test_home_display_preferences_and_optional_onboarding_contract(self):
        for needle in (
            "momolauncher.displayAccount",
            "momolauncher.displayRole",
            "momolauncher.onboardingDismissed",
            "data-mm-account-toggle",
            "data-mm-select-role",
            "data-mm-note-retry",
            "data-mm-onboarding-dismiss",
            "登录米游社账号",
            "可选",
            "game_path_valid",
            "exm_available",
        ):
            self.assertIn(needle, self.home)
        # 账号只用于展示选择；启动环境/路径不由展示账号决定。
        self.assertIn("info.game_path_valid === true", self.home)
        self.assertIn("info.exm_available !== false", self.home)

    def test_official_frontend_uses_only_local_proxy_and_has_disabled_fallback(self):
        for endpoint in (
            '"/api/official/feed"',
            '"/api/official/settings"',
            '"/api/official/refresh"',
            '"/api/official/cache/clear"',
        ):
            self.assertIn(endpoint, self.official)
        self.assertNotIn("/api/official/media/", self.home + self.official)
        self.assertIn("effective_background", self.official + self.home)
        for needle in ("mmBrandStage", "mmLocalNote", "background_missing", "momo:official", "https://ys.mihoyo.com/main/news"):
            self.assertIn(needle, self.html + self.home + self.official)
        self.assertIn("role=\"switch\"", self.official)
        self.assertIn("aria-pressed", self.official)

    def test_news_card_uses_two_headlines_arrows_dots_pause_and_2x1_cover(self):
        for needle in ('slice(0, 2)', 'data-mm-banner="prev"', 'data-mm-banner="next"', 'data-mm-banner="pause"', 'data-mm-news-tab'):
            self.assertIn(needle, self.home)
        self.assertIn(".banner-nav", self.css)
        self.assertIn(".banner-dot", self.css)
        self.assertIn(".banner-pause", self.css)
        self.assertIn("aspect-ratio: 2 / 1", self.css)
        self.assertIn("}, 5500);", self.home)

    def test_activity_drawer_is_50_lines_escaped_and_accessible(self):
        self.assertIn("slice(-50)", self.shell)
        self.assertIn("preventDefault", self.shell)
        self.assertIn('event.key === "Escape"', self.shell)
        self.assertIn('event.key === "Tab"', self.shell)
        self.assertIn("focusableIn", self.shell)
        self.assertIn("replaceAll(\"&\", \"&amp;\")", self.shell)
        for needle in ('id="mmDrawerLayer"', 'id="mmDrawerClose"', 'id="mmDrawerScrim"', 'id="mmCopyDrawerLogs"', 'aria-modal="true"', 'id="mmDrawerLogs"'):
            self.assertIn(needle, self.html)
        self.assertIn("momo:view", self.shell)

    def test_font_is_harmony_default_and_licenses_are_bundled(self):
        fonts = WEBUI / "assets" / "fonts"
        names = sorted(path.name for path in fonts.iterdir() if path.is_file())
        self.assertEqual(
            names,
            [
                "HarmonyOS-Sans-LICENSE.txt",
                "HarmonyOS-Sans-SC-Bold.ttf",
                "HarmonyOS-Sans-SC-Medium.ttf",
                "HarmonyOS-Sans-SC-Regular.ttf",
                "OFL-SmileySans.txt",
                "SmileySans-Oblique.ttf",
            ],
        )
        for weight in ("Regular", "Medium", "Bold"):
            self.assertGreater((fonts / f"HarmonyOS-Sans-SC-{weight}.ttf").stat().st_size, 8_000_000)
        harmony_license = (fonts / "HarmonyOS-Sans-LICENSE.txt").read_text(encoding="utf-8", errors="replace")
        self.assertIn("HarmonyOS Sans Fonts", harmony_license)
        self.assertIn("License Notice", harmony_license)
        smiley_license = (fonts / "OFL-SmileySans.txt").read_text(encoding="utf-8", errors="replace")
        self.assertIn("SIL OPEN FONT LICENSE", smiley_license)
        for needle in (
            'font-family: "HarmonyOS Sans SC"',
            'font-family: "MoMo Display"',
            "HarmonyOS-Sans-SC-Regular.ttf",
            "HarmonyOS-Sans-SC-Medium.ttf",
            "HarmonyOS-Sans-SC-Bold.ttf",
            "SmileySans-Oblique.ttf",
            '--font: "HarmonyOS Sans SC"',
            '--font-display: "HarmonyOS Sans SC"',
            '--font-latin: "HarmonyOS Sans SC"',
            '--font-brand: "MoMo Display"',
        ):
            self.assertIn(needle, self.css)
        self.assertNotIn('--font: "MoMo Display"', self.css)
        self.assertNotIn("Bahnschrift", self.css)

    def test_readability_tokens_and_minimum_functional_font_size(self):
        for name in ("ui.css", "app.css"):
            css = _read(name)
            sizes = [float(m.group(1)) for m in re.finditer(r"font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)px", css)]
            self.assertGreater(len(sizes), 50, name)
            self.assertGreaterEqual(min(sizes), 12.0, f"{name} has functional text below 12px")
        for needle in (
            "--text-1: #FAF8FD",
            "--text-2: #EFEBF5",
            "--text-3: #DAD5E3",
            ".mm-view .note-resource-amount strong { color: var(--text-1);",
            ".mm-view .note-countdown { color: var(--text-2);",
            ".mm-view .note-account-sub-warn { color: var(--warn); }",
            ".view-settings .settings-nav-item { justify-content: flex-start; }",
        ):
            self.assertIn(needle, self.css)

    def test_account_avatars_are_shared_across_home_and_sidebar(self):
        app = _read("app.js")
        home = _read("home.js")
        for needle in (
            'momoEmit("momo:avatars"',
            "function accountAvatarUrl(account)",
            "getAccountAvatarUrl: accountAvatarUrl",
        ):
            self.assertIn(needle, app)
        for needle in (
            'document.addEventListener("momo:avatars", refreshAll)',
            "function avatarMarkup(account, className)",
            'avatarMarkup(account, "hud-avatar")',
            "L().getAccountAvatarUrl(account)",
            "img.dataset.avatarUid = String(account.stuid || \"\")",
        ):
            self.assertIn(needle, home)
        self.assertNotIn('<img class="hud-avatar" src="/assets/momo-avatar.png"', home)
        self.assertNotIn('<button class="pop-account${selected ? " is-selected" : ""}" type="button" data-mm-select-account="${esc(accountKey(item))}"><img src="/assets/momo-avatar.png"', home)

    def test_home_hero_prefetches_blob_and_retries_slow_official_images(self):
        for needle in (
            "fetch(url, { cache: \"no-store\" })",
            "URL.createObjectURL(blob)",
            "scheduleHeroRetry",
            "const delays = [1500, 3000, 6000, 10000, 20000, 30000]",
            'brandStageCopy("loading")',
            "MOMO · OFFICIAL STAGE",
            "正在载入",
            "mmBrandCopy",
            "ui.heroRetryTimer || !ui.heroRequestedUrl",
        ):
            self.assertIn(needle, self.home, f"hero 加载/重试逻辑缺少 {needle}")
        self.assertIn('id="mmBrandCopy"', self.html)
        self.assertIn('id="mmBrandTitle"', self.html)
        # 不再用一次 <img> 错误永久判定背景不可用
        self.assertNotIn("img.src = bg.url;", self.home)

    def test_first_run_official_defaults_are_enabled_and_latest_background(self):
        from momolauncher.core.config import DEFAULT_CONFIG
        self.assertEqual(DEFAULT_CONFIG.get("official"), {"enabled": True, "background": "auto"})
        example = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
        self.assertIn("official:\n  enabled: true\n  background: auto", example)

    def test_legacy_buttons_restored_padding_and_copy_is_lighter(self):
        for needle in (
            ".mm-view :where(button)",
            "padding: 0 11px",
            ".mm-view button.btn { display: inline-flex",
            ".modal-overlay :where(button:not(.btn))",
            ".mm-view :where(button.icon-only)",
            ".mm-view .acc-add-card { width: 100%; min-height: 42px; border-style: dashed;",
            ".mm-view .choice-button {",
            "--text-2: #EFEBF5",
            "--text-3: #DAD5E3",
        ):
            self.assertIn(needle, self.css, f"可读性/按钮修复缺少 {needle}")
        # 原型重置按钮样式仍在，但旧按钮获得可读的 padding 与字号
        self.assertIn("button { color: inherit; border: 0; background: none; padding: 0; cursor: pointer; }", self.css)

    def test_login_and_cloud_account_components_are_dark_theme_readable(self):
        for needle in (
            ".mm-view .inline-login {",
            "background: var(--note-bg);",
            ".mm-view .inline-login p { color: var(--text-2); }",
            ".mm-view .qr-refresh-btn { display: block; width: 150px;",
            ".mm-view .choice-toggle span,",
            ".modal-overlay .choice-toggle span {",
            "background: var(--input-bg);",
            ".mm-view .choice-toggle input:checked + span,",
        ):
            self.assertIn(needle, self.css, f"登录/云游戏组件可读性样式缺少 {needle}")
        self.assertIn("data-login-method-captcha", self.js)
        self.assertIn("data-login-method-scan", self.js)
        self.assertIn("data-toggle-cloud", self.js)

    def test_daily_tasks_game_rows_and_bbs_progress_are_dark_theme(self):
        for needle in (
            ".mm-view .daily-item { background: rgba(238,222,255,.045); border-color: var(--line); color: var(--text-2); }",
            ".mm-view .daily-reward { background: rgba(232,182,111,.13); border-color: rgba(232,182,111,.32); color: var(--accent-strong); }",
            ".mm-view .daily-bbs-progress { background: rgba(238,222,255,.035); border-color: var(--line); }",
            ".mm-view .daily-bar { background: rgba(255,255,255,.12); }",
            ".mm-view .daily-bar-fill { background: var(--accent); }",
            ".mm-view .daily-status.is-ok, .mm-view .daily-status.is-already { color: #A6E2CD; background: rgba(140,214,184,.11); border-color: transparent; }",
            ".mm-view .daily-bbs-item-name, .mm-view .daily-forum-name { color: var(--text-1); }",
            ".mm-view .daily-item-account { color: var(--text-3); }",
        ):
            self.assertIn(needle, self.css, f"今日任务深色可读性样式缺少 {needle}")

    def test_launch_backend_and_cloud_policy_ui_contract(self):
        policy = _read("launch_policy.js")
        for needle in (
            'id="desktopLaunchBackend"',
            'id="desktopGfuFps"',
            'id="desktopLaunchPolicyStatus"',
            'id="desktopLaunchOverrideBtn"',
        ):
            self.assertIn(needle, self.html)
        self.assertIn("立即检查策略", self.html)
        for needle in ('id = "launchPolicyBanner"', 'id = "launchPolicyModalLayer"', "launchPolicyBanner", "launchPolicyModalLayer"):
            self.assertIn(needle, policy)
        for needle in (
            "/api/launch-policy/check",
            "/api/launch-policy/override",
            "/api/launch-policy/notice/ack",
            'action: "use_exh"',
        ):
            self.assertIn(needle, policy)
        self.assertIn("仍使用 Ex_M（我已知晓风险）", self.html)
        for needle in ("插件降级提醒", "插件已恢复兼容", "云控策略已生效", "云控策略已恢复", "知道了"):
            self.assertIn(needle, policy)
        self.assertNotIn("launchPolicyModalOverride", policy)
        self.assertNotIn("云控只切换随包的", policy)
        self.assertIn(".launch-policy-dialog .dialog-head h2 { color: #FFB454; }", self.css)
        self.assertIn(".launch-policy-dialog #launchPolicyModalSub { color: var(--text-1); }", self.css)
        self.assertIn('<script src="/launch_policy.js"></script>', self.html)
        self.assertIn(".launch-policy-banner", self.css)
        self.assertIn(".launch-policy-modal", self.css)
        self.assertIn('"launch_policy.js"', (ROOT / "momolauncher" / "service" / "web.py").read_text(encoding="utf-8"))

    def test_settings_defaults_to_startup_and_post_launch_loading_text_updates(self):
        settings = _read("settings.js")
        home = _read("home.js")
        policy = _read("launch_policy.js")
        self.assertIn('let activeGroup = "startup";', settings)
        self.assertIn('openGroup(button.getAttribute("data-mm-settings-group") || "startup")', settings)
        self.assertIn("applyGroup(activeGroup)", settings)
        self.assertIn('openSettings("startup")', home)
        self.assertIn('group || "startup"', home)
        startup_button = self.html[self.html.index('data-mm-settings-group="startup"') - 80:self.html.index('data-mm-settings-group="startup"')]
        self.assertIn("is-active", startup_button)
        self.assertIn('<section class="settings-group" data-mm-group="startup">', self.html)
        self.assertIn('<section class="settings-group" data-mm-group="official" hidden>', self.html)
        self.assertIn('const backendStatus = $("desktopLaunchBackendStatus")', policy)
        self.assertIn("选择启动器和游戏启动后行为，点击「保存启动设置」生效。", policy)

    def test_unsaved_settings_guard_offers_apply_all_and_covers_tab_and_view_switches(self):
        app = _read("app.js")
        settings = _read("settings.js")
        policy = _read("launch_policy.js")
        for needle in (
            "function hasUnsavedDesktopChanges()",
            "function guardUnsavedDesktopChanges()",
            "function ensureUnsavedSettingsDialog()",
            "全部应用",
            "放弃更改",
            "有未保存的设置更改",
            "unsavedSettingsDialogPromise",
            "hasUnsavedDesktopChanges: boolean",
        ):
            if needle == "hasUnsavedDesktopChanges: boolean":
                continue
            self.assertIn(needle, app, f"未保存提醒缺少 {needle}")
        self.assertIn("hasUnsavedDesktopChanges,", app)
        switch_start = app.index("function switchView(")
        switch = app[switch_start:app.index("function ", switch_start + 1)]
        self.assertIn("!skipUnsavedGuard && targetView !== activeView && hasUnsavedDesktopChanges()", switch)
        self.assertIn("guardUnsavedDesktopChanges().then", switch)
        self.assertIn("guardUnsavedDesktopChanges", settings)
        self.assertIn("await L().guardUnsavedDesktopChanges()", settings)
        self.assertIn("return await saveDesktopSettings();", app)
        self.assertIn("hasPendingEdits", policy)
        self.assertIn(".unsaved-settings-dialog-layer", self.css)

    def test_guest_hud_compact_during_onboarding_then_full_after_dismiss(self):
        self.assertNotIn(".hud.is-guest { width: auto", self.css)
        self.assertIn(".left-stack .hud { align-self: stretch; }", self.css)
        self.assertIn(".hud.is-guest.is-guest-compact { width: auto; padding: 5px; border-radius: 999px; }", self.css)
        self.assertIn(".left-stack .hud.is-guest.is-guest-compact { align-self: flex-end; }", self.css)
        home = _read("home.js")
        self.assertIn('host.className = "hud is-guest is-guest-compact";', home)
        self.assertIn('host.className = "hud is-guest";', home)
        guest = home[home.index("if (!account) {"):home.index("host.className = \"hud\";")]
        self.assertIn('readStore(ONBOARDING_KEY) !== "1"', guest)
        self.assertIn("hud-resources", guest)
        self.assertIn("hud-res is-placeholder", guest)
        self.assertIn("原粹树脂", guest)
        self.assertIn("洞天宝钱", guest)
        self.assertIn("未登录", guest)

    def test_update_entry_is_always_visible_swapped_with_background_and_has_mini_banner(self):
        self.assertLess(self.html.index('id="updateBadgeBtn"'), self.html.index('id="mmGalleryBtn"'))
        badge = self.html[self.html.index('id="updateBadgeBtn"') - 70:self.html.index('id="updateBadgeBtn"') + 30]
        self.assertNotIn("is-hidden", badge)
        self.assertIn('id="updateMiniBanner"', self.html)
        self.assertIn('data-update-action="open"', self.html)
        self.assertIn('data-update-action="dismiss-banner"', self.html)
        self.assertIn('.update-badge-btn.has-update .update-dot', self.css)
        self.assertIn('.update-mini-banner', self.css)
        app = _read("app.js")
        self.assertIn('badgeBtn.classList.toggle("has-update", hasUpdate)', app)
        self.assertNotIn('badgeBtn.classList.toggle("is-hidden", !hasUpdate)', app)
        self.assertIn('const miniBanner = $("updateMiniBanner")', app)
        self.assertIn("updateReminderBanner();\n}", self.js)

    def test_home_refresh_can_verify_on_home_and_banner_focus_recovers(self):
        app = _read("app.js")
        self.assertIn("function noteViewCanAutoVerify()", app)
        self.assertIn('activeView === NOTE_VIEW || activeView === "home"', app)
        self.assertIn("if (autoVerify) maybeAutoVerifyNote();", app)
        self.assertNotIn('if (activeView !== NOTE_VIEW || noteLoading || noteVerifying || !noteData) return;', app)
        self.assertIn("noteLastVerifySignature = \"\";\n        maybeAutoVerifyNote();", app)
        home = _read("home.js")
        self.assertIn("if (ui.bannerFocused && !host.contains(document.activeElement)) ui.bannerFocused = false;", home)
        self.assertIn("if (ui.bannerHovered && typeof host.matches", home)

    def test_cache_bust_covers_all_new_shell_assets(self):
        web = (ROOT / "momolauncher" / "service" / "web.py").read_text(encoding="utf-8")
        for asset in ("official.js", "home.js", "settings.js", "shell.js"):
            self.assertIn(f'"{asset}"', web)
        self.assertIn('for stylesheet in ("ui.css",)', web)

    def test_privacy_docs_disclose_official_network_and_cache(self):
        privacy = (ROOT / "docs" / "privacy.md").read_text(encoding="utf-8")
        desktop = (ROOT / "docs" / "desktop.md").read_text(encoding="utf-8")
        for needle in ("data/official-content/", "hyp-api.mihoyo.com", "不发送 Cookie", "64 MiB", "raw.githubusercontent.com", "data/launch-policy-state.json"):
            self.assertIn(needle, privacy)
        for needle in ("Gate B", "HarmonyOS Sans SC", "HarmonyOS-Sans-LICENSE.txt", "Smiley Sans", "OFL-1.1", "game_path_valid", "官方内容", "frameless"):
            self.assertIn(needle, desktop)


if __name__ == "__main__":
    unittest.main()
