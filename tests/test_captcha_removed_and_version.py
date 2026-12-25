# -*- coding: utf-8 -*-
"""验证码自动识别模块已移除；人工 Geetest / 短信验证码保留；版本号使用日期式 12252。"""

from __future__ import annotations

import pathlib
import re
import tempfile
import tomllib
import unittest

import yaml

from momolauncher import __version__
from momolauncher.core import config as config_mod
from momolauncher.core import updater
from momolauncher.desktop.app import icon_path

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "momolauncher"
UI = PKG / "webui"


class CaptchaRecognitionRemovedTests(unittest.TestCase):
    def test_captcha_module_and_custom_doc_are_gone(self):
        self.assertFalse((PKG / "core" / "captcha.py").exists())
        self.assertFalse((UI / "custom-captcha-api.md").exists())
        for path in PKG.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\bcaptcha\.(is_enabled|solve|parse_task|active_provider_label)\b", str(path))
            self.assertNotIn("from . import captcha", text, str(path))
            self.assertNotIn("import captcha", text, str(path))

    def test_default_and_example_config_have_no_captcha(self):
        self.assertNotIn("captcha", config_mod.DEFAULT_CONFIG)
        example = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("captcha", example)
        self.assertIn("desktop", example)

    def test_old_captcha_config_is_dropped_on_load_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "config.yaml"
            path.write_text(
                yaml.safe_dump(
                    {
                        "captcha": {
                            "enable": True,
                            "max_retries": 5,
                            "channels": [{"provider": "damagou", "enable": True, "userkey": "fake"}],
                        },
                        "features": {"game_checkin": True},
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            loaded = config_mod.load_config(path)
            self.assertNotIn("captcha", loaded)
            config_mod.save_config(path, loaded)
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertNotIn("captcha", raw)

    def test_webui_has_no_captcha_recognition_ui_or_js(self):
        html = (UI / "index.html").read_text(encoding="utf-8")
        js = (UI / "app.js").read_text(encoding="utf-8")
        for needle in ('data-panel="captcha"', "验证码识别", "captchaChannels", "captchaMaxRetries", "打码狗"):
            self.assertNotIn(needle, html)
        for needle in (
            "captchaChannelOptions",
            "renderCaptchaChannels",
            "custom-captcha-api.md",
            "collectCaptchaChannel",
            "data-captcha-toggle",
        ):
            self.assertNotIn(needle, js)
        self.assertIn("delete config.captcha;", js)
        self.assertNotRegex(js, r"config\.captcha\s*=")

    def test_manual_geetest_and_sms_login_remain(self):
        js = (UI / "app.js").read_text(encoding="utf-8")
        html = (UI / "index.html").read_text(encoding="utf-8")
        for needle in ("initGeetest4", "showGeetestDialog", "/api/daily-note/verification/start", "data-login-captcha"):
            self.assertIn(needle, js)
        self.assertIn("验证码登录", js)
        web = (PKG / "service" / "web.py").read_text(encoding="utf-8")
        self.assertIn("/api/login/captcha/send", web)
        self.assertIn("/api/daily-note/verification/start", web)
        login = (PKG / "auth" / "login.py").read_text(encoding="utf-8")
        self.assertIn("AigisRequired", login)
        self.assertNotIn("_solve_aigis", login)
        self.assertNotIn("captchalib", login)


class DateVersionTests(unittest.TestCase):
    def test_version_is_12252_across_metadata(self):
        self.assertEqual(__version__, "12252")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["project"]["version"], "12252")
        iss = (ROOT / "installer" / "MoMoLauncher.iss").read_text(encoding="utf-8")
        self.assertIn('#define MyAppVersion "12252"', iss)
        self.assertIn("VersionInfoVersion=12252.0.0.0", iss)
        vi = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
        self.assertIn("filevers=(12252, 0, 0, 0)", vi)
        self.assertIn("'FileVersion', '12252'", vi)

    def test_numeric_version_comparison_and_legacy(self):
        self.assertEqual(updater.normalize_version("v12253"), "12253")
        self.assertEqual(updater.get_current_version(), "12252")
        self.assertEqual(updater.parse_version("v12253"), (12253, 0, 0))
        self.assertGreater(updater.parse_version("12253"), updater.parse_version("12252"))
        self.assertGreater(updater.parse_version("12252"), updater.parse_version("v0.9.9"))
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        # 跨年可改用 7 位 YYMMDD+序号，仍能保持单调
        self.assertGreater(updater.parse_version("2701010"), updater.parse_version("12252"))

    def test_update_check_with_date_versions(self):
        payload = {
            "tag_name": "v12253",
            "name": "MoMoL++++++r v12253",
            "body": "修复问题",
            "published_at": "2026-12-24T00:00:00Z",
            "html_url": "https://github.com/MoMo-chan-987/MoMoL-r/releases/tag/v12253",
            "draft": False,
            "prerelease": False,
            "assets": [],
        }
        check = updater.parse_release(payload)
        self.assertEqual((check["current"], check["latest"], check["has_update"]), ("12252", "12253", True))
        same = updater.parse_release({**payload, "tag_name": "v12252"}, current_version="12252")
        self.assertFalse(same["has_update"])
        older = updater.parse_release({**payload, "tag_name": "v12239"}, current_version="12252")
        self.assertFalse(older["has_update"])


class BrandAssetsTests(unittest.TestCase):
    def test_new_icon_is_used_and_old_logo_assets_are_gone(self):
        self.assertEqual(icon_path(), ROOT / "assets" / "momo.ico")
        self.assertTrue((ROOT / "assets" / "momo.ico").is_file())
        self.assertTrue((ROOT / "assets" / "momo.png").is_file())
        self.assertTrue((UI / "assets" / "momo-logo.png").is_file())
        self.assertTrue((UI / "assets" / "momo-avatar.png").is_file())
        for old in (
            ROOT / "assets" / "myq_logo.png",
            ROOT / "assets" / "QQ_qrcode.jpg",
            ROOT / "assets" / "home.png",
            UI / "assets" / "myq_logo.png",
            UI / "assets" / "myq_logo_clip.png",
            UI / "assets" / "paimon-avatar-192.webp",
        ):
            self.assertFalse(old.exists(), str(old))
        app_py = (PKG / "desktop" / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("myq_logo", app_py)
        for path in list(PKG.rglob("*.py")) + list(PKG.rglob("*.js")) + list(PKG.rglob("*.html")) + list(PKG.rglob("*.css")):
            self.assertNotIn("myq_logo", path.read_text(encoding="utf-8"), str(path))


if __name__ == "__main__":
    unittest.main()
