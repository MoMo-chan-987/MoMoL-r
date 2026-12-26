# -*- coding: utf-8 -*-
"""发布打包检查：新用户安装包中的 Ex_M gamepath 必须为空，不继承构建机路径。"""

from __future__ import annotations

import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _build_module():
    path = ROOT / "packaging" / "build_windows.py"
    spec = importlib.util.spec_from_file_location("momolauncher_build_windows_for_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class ReleasePackagingTests(unittest.TestCase):
    def test_installer_preserves_existing_exm_config_on_upgrade(self):
        installer = (ROOT / "installer" / "MoMoLauncher.iss").read_text(encoding="utf-8")
        wildcard = next(line for line in installer.splitlines() if 'Source: "..\\dist\\MoMoLauncher\\*"' in line)
        self.assertIn("ex_m\\Release\\config", wildcard)
        preserve = next(line for line in installer.splitlines() if 'Source: "..\\dist\\MoMoLauncher\\ex_m\\Release\\config"' in line)
        self.assertIn('DestDir: "{app}\\ex_m\\Release"', preserve)
        self.assertIn("onlyifdoesntexist", preserve)
        self.assertNotIn("ignoreversion", preserve)

    def test_clear_exm_dist_gamepath_keeps_other_options_and_clears_path(self):
        module = _build_module()
        with tempfile.TemporaryDirectory() as tmp:
            dist = pathlib.Path(tmp) / "MoMoLauncher"
            config = dist / "ex_m" / "Release" / "config"
            config.parent.mkdir(parents=True)
            config.write_bytes(
                b"fpsvalue=120\r\nndither=1\r\nhideuid=0\r\ngamepath=E:\\Games\\Dev\\YuanShen.exe"
            )
            old = module.APP_DIST
            module.APP_DIST = dist
            try:
                module.clear_exm_dist_gamepath()
            finally:
                module.APP_DIST = old
            text = config.read_bytes().decode("utf-8")
            self.assertIn("fpsvalue=120\r\nndither=1\r\nhideuid=0\r\n", text)
            self.assertTrue(text.endswith("gamepath="))
            self.assertNotIn("E:\\Games\\Dev", text)

    def test_clear_exm_dist_gamepath_adds_missing_key(self):
        module = _build_module()
        with tempfile.TemporaryDirectory() as tmp:
            dist = pathlib.Path(tmp) / "MoMoLauncher"
            config = dist / "ex_m" / "Release" / "config"
            config.parent.mkdir(parents=True)
            config.write_text("fpsvalue=120\n", encoding="utf-8")
            old = module.APP_DIST
            module.APP_DIST = dist
            try:
                module.clear_exm_dist_gamepath()
            finally:
                module.APP_DIST = old
            self.assertEqual(config.read_text(encoding="utf-8"), "fpsvalue=120\ngamepath=\n")


if __name__ == "__main__":
    unittest.main()
