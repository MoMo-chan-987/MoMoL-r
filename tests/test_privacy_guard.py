# -*- coding: utf-8 -*-
"""账号数据防泄漏：路径/内容守卫、.gitignore、钩子、构建与发布守卫。"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUARD_PATH = ROOT / "scripts" / "privacy_guard.py"


def _load_guard():
    spec = importlib.util.spec_from_file_location("momolauncher_privacy_guard", GUARD_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


pg = _load_guard()


class PrivacyGuardRuleTests(unittest.TestCase):
    def test_runtime_paths_are_blocked(self):
        for path in (
            "config.yaml",
            "config.local.yaml",
            "config-12242.yaml",
            "data/credentials.yaml",
            "data/webview/Default/Cookies",
            "logs/momolauncher.log",
            "desktop-state.json",
            "desktop-ipc.json",
            "qrcode.png",
            "credentials.yaml",
            "cookies.txt",
            "session.har",
            "backup/config.yaml",
            ".env",
            "releases/foo.har",
            "ex_m/Release/loader.release.exe",
            "release/MoMoLauncher-Setup-12242.exe",
            "dist/MoMoLauncher/MoMoLauncher.exe",
        ):
            with self.subTest(path=path):
                self.assertTrue(pg.check_path(path), path)

    def test_template_and_source_are_allowed(self):
        for path in (
            "config.example.yaml",
            "docs/privacy.md",
            "docs/desktop.md",
            "momolauncher/core/config.py",
            "momolauncher/core/updater.py",
            "scripts/privacy_guard.py",
            "tests/test_privacy_guard.py",
            ".githooks/pre-commit",
        ):
            with self.subTest(path=path):
                self.assertEqual(pg.check_path(path), [], path)

    def test_secret_shaped_content_is_blocked_without_echoing_value(self):
        fake_stoken = "S" * 44
        fake_cookie = "C" * 36
        fake_uid = "123456789"
        samples = {
            "Cookie / Token 值": 'stoken="' + fake_stoken + '"',
            "Cookie 头": 'cookie="ltuid_v2=' + fake_uid + '; ltoken_v2=' + fake_cookie + '"',
            "账号 UID": '{"stuid": "' + fake_uid + '"}',
            "GitHub 令牌": "ghp_" + "a" * 36,
            "私钥": "-----BEGIN " + "RSA PRIVATE KEY-----",
        }
        for expected_label, text in samples.items():
            with self.subTest(expected=expected_label):
                findings = pg.scan_text_content(text)
                self.assertTrue(any(label == expected_label for _, label in findings), findings)
                # scan_blob 的返回值只包含规则名/行号，不得回显凭证内容
                rendered = " | ".join(pg.scan_blob("logs/x.txt", text.encode()))
                self.assertNotIn(fake_stoken, rendered)
                self.assertNotIn(fake_cookie, rendered)
                self.assertNotIn(fake_uid, rendered)

    def test_existing_fake_test_values_do_not_false_positive(self):
        fake = (
            'SECRET_STOKEN = "QA_FICTIONAL_STOKEN_VALUE_DO_NOT_LOG"\n'
            'SECRET_COOKIE = "QA_FICTIONAL_COOKIE_VALUE_DO_NOT_LOG"\n'
            'ltuid_v2=123\nltoken_v2=refreshed\nstuid": "10001"\n'
        )
        self.assertEqual(pg.scan_text_content(fake), [])


class GitIgnoreAndHooksTests(unittest.TestCase):
    def _ignored(self, path: str) -> bool:
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", path], cwd=str(ROOT), capture_output=True
        )
        return result.returncode == 0

    def test_gitignore_blocks_runtime_data_but_keeps_template(self):
        for path in (
            "config.yaml",
            "config.local.yaml",
            "config-12242.yaml",
            "data/credentials.yaml",
            "logs/momolauncher.log",
            "desktop-state.json",
            "desktop-ipc.json",
            "qrcode.png",
            "credentials.yaml",
            "session.har",
            "cookies.txt",
            ".env",
            "backups/config.yaml",
            "exports/data.yaml",
            "ex_m/Release/loader.release.exe",
            "release/MoMoLauncher-Setup-12242.exe",
            "dist/MoMoLauncher/MoMoLauncher.exe",
        ):
            with self.subTest(path=path):
                self.assertTrue(self._ignored(path), f"应被 .gitignore 忽略: {path}")
        for path in ("config.example.yaml", "docs/privacy.md", "scripts/privacy_guard.py"):
            with self.subTest(path=path):
                self.assertFalse(self._ignored(path), f"不应被忽略: {path}")

    def test_hooks_exist_and_are_enabled(self):
        pre_commit = (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
        pre_push = (ROOT / ".githooks" / "pre-push").read_text(encoding="utf-8")
        self.assertIn("--staged", pre_commit)
        self.assertIn("--git-range", pre_push)
        configured = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"], cwd=str(ROOT), capture_output=True, text=True
        ).stdout.strip()
        self.assertEqual(configured, ".githooks")

    def test_no_runtime_data_is_tracked(self):
        tracked = subprocess.run(
            ["git", "ls-files", "-z"], cwd=str(ROOT), capture_output=True
        ).stdout.decode("utf-8", errors="replace").split("\0")
        for rel in tracked:
            if not rel:
                continue
            with self.subTest(path=rel):
                self.assertEqual(pg.check_path(rel), [], f"被跟踪文件命中运行数据规则: {rel}")

    def test_current_repo_passes_guard_worktree_and_history(self):
        for mode in ("--all", "--history"):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    [sys.executable, str(GUARD_PATH), mode],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)


class BuildAndReleaseGuardTests(unittest.TestCase):
    def test_build_script_has_clean_dist_guard_and_excludes(self):
        build = (ROOT / "packaging" / "build_windows.py").read_text(encoding="utf-8")
        for needle in ("runtime_data_in_dist", "assert_clean_dist", "运行期数据", "SHA256SUMS"):
            self.assertIn(needle, build)
        iss = (ROOT / "installer" / "MoMoLauncher.iss").read_text(encoding="utf-8")
        self.assertIn("Excludes:", iss)
        line = next(line for line in iss.splitlines() if "dist\\MoMoLauncher\\*" in line)
        for needle in ("config.yaml", "data\\*", "logs\\*", "desktop-ipc.json", "*.log", "credentials*"):
            self.assertIn(needle, line)
        self.assertIn("docs\\privacy.md", iss)

    def test_dist_guard_detects_runtime_data_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = pathlib.Path(tmp) / "MoMoLauncher"
            dist.mkdir()
            (dist / "MoMoLauncher.exe").write_bytes(b"fake")
            self.assertEqual(pg.check_dist_no_runtime_data(dist), [])
            (dist / "config.yaml").write_text("accounts: []\n", encoding="utf-8")
            (dist / "data").mkdir()
            (dist / "data" / "credentials.yaml").write_text("accounts: []\n", encoding="utf-8")
            (dist / "logs").mkdir()
            (dist / "logs" / "momolauncher.log").write_text("x\n", encoding="utf-8")
            hits = pg.check_dist_no_runtime_data(dist)
            self.assertGreaterEqual(len(hits), 4)

    def test_release_directory_whitelist_and_current_artifacts(self):
        release = ROOT / "release"
        if not release.is_dir():
            self.skipTest("release 尚未构建")
        files = sorted(p.name for p in release.iterdir() if p.is_file())
        for name in files:
            self.assertRegex(name, pg.RELEASE_ALLOWED, f"release 有白名单外文件: {name}")
        self.assertEqual(len([n for n in files if n.endswith(".exe")]), 1)
        sums = (release / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(sums), 1)
        digest, name = sums[0].split("  ", 1)
        self.assertEqual(digest, pg._sha256(release / name))

    def test_updater_only_reads_github_never_uploads(self):
        updater_src = (ROOT / "momolauncher" / "core" / "updater.py").read_text(encoding="utf-8")
        self.assertIn("httpx.get(", updater_src)
        for bad in ("httpx.post", "httpx.put", "uploads.github.com", "api.github.com/repos/" + "x"):
            self.assertNotIn(bad, updater_src)
        for path in (ROOT / "momolauncher").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path)):
                for bad in ("uploads.github.com", "git push", "git commit", "git add"):
                    self.assertNotIn(bad, text)
        web = (ROOT / "momolauncher" / "service" / "web.py").read_text(encoding="utf-8")
        self.assertNotIn("github.com", web)


if __name__ == "__main__":
    unittest.main()
