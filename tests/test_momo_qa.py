# -*- coding: utf-8 -*-
"""MoMoLauncher 独立 QA 补充测试（不修改业务/前端/文档）。

覆盖现有测试之外的发布前检查点：
* GitHub-facing 文本（README/docs/packaging/installer）隐私关键词；安装包快捷方式 Comment 已清理（QA-ML-1 回归）；
* 掩码仓库名 `MoMo-chan-987/MoMoL-r` 的一致性（不含未掩码仓库链接）；
* 前端不再残留被删功能控件 / 旧更新模式（mirror、GHCR、Docker、一键更新、push/qq/overseas/starrail 等）；
* 旧 MiyoQian 形态配置的迁移清理（push、旧 games/black_list/cloud/forums、旧 update 字段、账号 region）且不崩溃；
* 安装包 SHA256 与 `release/SHA256SUMS.txt` 一致；
* 原项目 `D:\\Softwares\\MiyoQian` 仍停在 6f9205bc 且干净（存在时）。

真实安装版 UI、Win32 生命周期、假 Ex_M 启动、快捷方式等由独立 QA 脚本/报告覆盖，不放进单元测试。
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
_OLD_PROJECT_CANDIDATES = (
    ROOT.parent / "MiyoQian",
    ROOT.parent.parent / "MiyoQian",
    pathlib.Path(r"D:\Softwares\MiyoQian"),
)
OLD_PROJECT = next((path for path in _OLD_PROJECT_CANDIDATES if path.is_dir()), _OLD_PROJECT_CANDIDATES[0])
OLD_HEAD = "6f9205bc93ccfd5bebd220ccb5fb081f59bfdf66"
MASKED_REPO = "MoMo-chan-987/MoMoL-r"
UNMASKED_REPO = "MoMo-chan-987/MoMoLauncher"
# 公开 GitHub-facing 文本中不允许出现的产品/厂商品牌词（第三方参考 URL 单独剔除后检查）。
BANNED = re.compile(
    r"原神|米哈游|米游社|米游签|绝区零|星布谷地|原粹树脂|洞天财瓮|米游币|"
    r"HoYoLAB|Genshin|YuanShen|miHoYo|Mihoyo|HoYoverse"
)


def _without_urls(text: str) -> str:
    return re.sub(r"https?://\S+", "", text)


class GitHubFacingPrivacyTests(unittest.TestCase):
    def test_readme_docs_packaging_have_no_brand_keywords_after_url_strip(self):
        files = [ROOT / "README.md"]
        files += sorted((ROOT / "docs").glob("*.md"))
        files += [p for p in sorted((ROOT / "packaging").glob("*")) if p.is_file() and p.suffix in (".txt", ".py")]
        self.assertTrue(files)
        hits = []
        for path in files:
            text = _without_urls(path.read_text(encoding="utf-8", errors="ignore"))
            for line_no, line in enumerate(text.splitlines(), 1):
                m = BANNED.search(line)
                if m:
                    hits.append(f"{path.relative_to(ROOT)}:{line_no}: {m.group(0)}")
        self.assertEqual(hits, [], "GitHub-facing 文本出现品牌关键词: " + "; ".join(hits[:8]))

    def test_installer_shortcut_comments_have_no_brand_keywords(self):
        """回归 QA-ML-1：安装脚本 Icons 的 Comment 不再包含品牌关键词。"""
        iss = (ROOT / "installer" / "MoMoLauncher.iss").read_text(encoding="utf-8")
        icon_lines = [line for line in iss.splitlines() if line.strip().startswith("Name:") and "Comment:" in line]
        self.assertTrue(icon_lines, "未找到 Icons 段快捷方式 Comment")
        for line in icon_lines:
            self.assertIsNone(BANNED.search(line), f"安装包快捷方式 Comment 含品牌关键词: {line.strip()[:120]}")
        self.assertNotIn("米游签", iss)

    def test_masked_repo_name_is_consistent_and_no_unmasked_repo_reference(self):
        files = [
            ROOT / "README.md",
            ROOT / "docs" / "daily-note.md",
            ROOT / "docs" / "desktop.md",
            ROOT / "packaging" / "install-info.txt",
            ROOT / "momolauncher" / "core" / "updater.py",
            ROOT / "momolauncher" / "webui" / "app.js",
            ROOT / "momolauncher" / "webui" / "index.html",
        ]
        for path in files:
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn(UNMASKED_REPO, text, f"{path.relative_to(ROOT)} 仍含未掩码仓库链接")
        # 更新源、前端 repo 链接、docs 都必须使用同一掩码仓库名；README 已改为仅许可与免责声明。
        updater = (ROOT / "momolauncher" / "core" / "updater.py").read_text(encoding="utf-8")
        app_js = (ROOT / "momolauncher" / "webui" / "app.js").read_text(encoding="utf-8")
        index = (ROOT / "momolauncher" / "webui" / "index.html").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(MASKED_REPO, updater)
        self.assertIn("https://github.com/" + MASKED_REPO, app_js)
        self.assertIn("https://github.com/" + MASKED_REPO, index)
        self.assertIn("免责声明", readme)
        self.assertNotIn("MoMo-chan-987/", readme)
        self.assertIn("/releases/latest", updater)
        self.assertIn("MoMoLauncher-Updater", updater)


class PruningUiTests(unittest.TestCase):
    def test_ui_has_no_removed_feature_controls_or_old_update_mode(self):
        files = [ROOT / "momolauncher" / "webui" / "app.js", ROOT / "momolauncher" / "webui" / "index.html"]
        # 12243 起「一键更新」指安装版的下载+SHA256+静默安装，不再是被裁掉的 git/GHCR/apply 旧自更新。
        banned = re.compile(
            r"ghcr|github_mirror|ghcr_mirror|docker|/api/update/apply|"
            r"/api/push|/api/qqbot|onebot|hoyolab|overseas|starrail|honkai|"
            r"推送设置|QQ 绑定|国际服|星铁|崩坏3|未定事件簿|崩坏学园2"
        )
        for path in files:
            text = path.read_text(encoding="utf-8", errors="ignore")
            m = banned.search(text)
            self.assertIsNone(m, f"{path.name} 残留被删功能/旧更新模式: {m.group(0) if m else ''}")
        app_js = files[0].read_text(encoding="utf-8")
        # 保留功能：新仓库、启动按钮、桌面设置、Release 更新入口仍在源码中。
        for needed in ("launchGameBtn", "desktopSettings", "/api/desktop/launch-game", "/api/update/check", "GITHUB_RELEASE_URL",
                       "updateBannerInstallBtn", "/api/update/install"):
            self.assertIn(needed, app_js + files[1].read_text(encoding="utf-8"))


class LegacyConfigMigrationTests(unittest.TestCase):
    def test_old_miyoqian_shape_is_pruned_and_does_not_crash(self):
        from momolauncher.core.config import load_config, save_config

        old = {
            "enable": True,
            "accounts": [{
                "name": "旧账号", "region": "os", "cookie": "ltoken_v2=QA_FICTIONAL", "stuid": "1",
                "stoken": "QA_FICTIONAL", "mid": "1",
                "cloud_games": {"enabled": ["starrail", "genshin"], "tokens": {"starrail": "x", "genshin": "y"}},
            }],
            "device": {"id": "qa-device", "fp": "qa-fp"},
            "games": {
                "enabled": ["genshin", "starrail", "honkai3rd", "tears", "honkai2", "zzz", "planet"],
                "black_list": {"genshin": [], "starrail": ["x"], "honkai3rd": [], "tears": [], "honkai2": [], "zzz": [], "planet": []},
            },
            "cloud_games": {"enabled": ["genshin", "starrail", "zzz"]},
            "bbs": {"forums": [1, 2, 3, 4, 5, 6, 8, 9, 10], "smart_mode": True},
            "push": {"enable": True, "channels": [{"provider": "qqbot", "enable": True, "app_id": "x"}]},
            "shop_exchange": {"enable": False, "push": True, "plans": []},
            "web": {"host": "127.0.0.1", "port": 5890, "password": ""},
            "update": {
                "check_on_start": False, "check_interval_hours": 6, "github_mirror": "https://old",
                "ghcr_mirror": "old", "notify_on_update": True,
            },
            "storage": {"data_dir": "data", "credentials_file": "credentials.yaml", "log_dir": "logs", "log_file": "momolauncher.log"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "config.yaml"
            path.write_text(yaml.safe_dump(old, allow_unicode=True, sort_keys=False), encoding="utf-8")
            cfg = load_config(path)
            self.assertNotIn("push", cfg)
            self.assertNotIn("qq_bot", cfg)
            self.assertEqual(cfg["games"]["enabled"], ["genshin", "zzz", "planet"])
            self.assertEqual(sorted((cfg["games"].get("black_list") or {}).keys()), ["genshin", "planet", "zzz"])
            self.assertEqual(cfg["cloud_games"]["enabled"], ["genshin", "zzz"])
            self.assertEqual(cfg["bbs"]["forums"], [2, 5, 8, 9, 10])
            self.assertEqual(cfg["update"], {"check_on_start": False, "check_interval_hours": 6})
            acct = cfg["accounts"][0]
            self.assertNotIn("region", acct)
            self.assertEqual(acct["cloud_games"]["enabled"], ["genshin"])
            self.assertNotIn("push", cfg.get("shop_exchange") or {})
            self.assertEqual((cfg.get("desktop") or {}).get("close_behavior"), "minimize_to_taskbar")
            # 保存后旧字段不得复活；重新加载仍可用。
            save_config(path, cfg)
            raw = path.read_text(encoding="utf-8")
            for gone in ("push", "qqbot", "starrail", "honkai3rd", "tears", "github_mirror", "ghcr_mirror",
                         "notify_on_update", "region", "qq_bot"):
                self.assertNotIn(gone, raw, f"保存后的 config 仍含旧字段 {gone}")
            reloaded = load_config(path)
            self.assertEqual(reloaded["games"]["enabled"], ["genshin", "zzz", "planet"])


class ReleaseArtifactTests(unittest.TestCase):
    def test_installer_sha256_matches_sha256sums(self):
        sums = ROOT / "release" / "SHA256SUMS.txt"
        installer = ROOT / "release" / "MoMoLauncher-Setup-12250.exe"
        if not (sums.is_file() and installer.is_file()):
            self.skipTest("release 产物不存在（构建前）")
        expected = None
        for line in sums.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[-1].endswith(".exe"):
                expected = parts[0].lower()
        self.assertIsNotNone(expected, "SHA256SUMS.txt 未列出安装包")
        h = hashlib.sha256()
        with installer.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        self.assertEqual(h.hexdigest(), expected, "安装包 SHA256 与 SHA256SUMS.txt 不一致")
        # 安装脚本必须携带 Ex_M 且把 README/docs 放入安装目录。
        iss = (ROOT / "installer" / "MoMoLauncher.iss").read_text(encoding="utf-8")
        self.assertIn('Source: "..\\dist\\MoMoLauncher\\*"', iss)
        build = (ROOT / "packaging" / "build_windows.py").read_text(encoding="utf-8")
        self.assertIn("ex_m", build)
        self.assertIn("loader.release.exe", build)


class OldProjectIsolationTests(unittest.TestCase):
    def test_old_project_head_and_worktree_unchanged(self):
        if not OLD_PROJECT.is_dir():
            self.skipTest("未找到原项目目录")
        head = subprocess.run(["git", "-C", str(OLD_PROJECT), "rev-parse", "HEAD"], capture_output=True, text=True)
        self.assertEqual(head.returncode, 0, head.stderr)
        self.assertEqual(head.stdout.strip(), OLD_HEAD, "原 MiyoQian HEAD 被改动")
        status = subprocess.run(["git", "-C", str(OLD_PROJECT), "status", "--porcelain"], capture_output=True, text=True)
        self.assertEqual(status.stdout.strip(), "", "原 MiyoQian 工作区不干净: " + status.stdout[:200])

    def test_new_repo_has_no_ignored_runtime_data_staged(self):
        # ex_m/、release/、dist/、build/、config.yaml、data/、logs/ 均不应被 git 跟踪。
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        tracked = out.stdout.splitlines()
        bad = [p for p in tracked if p.startswith(("ex_m/", "release/", "dist/", "build/", "data/", "logs/")) or p in ("config.yaml", "desktop-state.json", "desktop-ipc.json")]
        self.assertEqual(bad, [], "运行时/构建/Ex_M 文件被 git 跟踪: " + ", ".join(bad[:10]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
