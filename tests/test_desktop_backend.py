# -*- coding: utf-8 -*-
"""MoMoLauncher 桌面后端测试：桌面信息 / 设置 / 开机自启 / Ex_M / 启动原神 / 本机免认证。

全部离线：
* Ex_M 永远指向临时假目录（``MOMOLAUNCHER_EXM_DIR``），不会读写真实 ``ex_m/Release``；
* 注册表用假 ``winreg`` 模块；``subprocess.Popen`` 一律 mock，不会真的启动游戏；
* HTTP 路由测试起在 127.0.0.1 的临时随机端口，用完即关。
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

from momolauncher.core import desktop as desktoplib
from momolauncher.core.config import DEFAULT_CONFIG, load_config, save_config
from momolauncher.service import web as web_mod
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
PASSWORD = "qa-desktop-password-123"
EXM_CONFIG_WITH_PATH = (
    "fpsvalue=120\n"
    "ndither=1\n"
    "# 中文注释保留\n"
    "gamepath=E:\\Old\\Genshin\\YuanShen.exe\n"
    "extra=keep=me\n"
)


def fresh_config() -> dict:
    return {
        "enable": True,
        "accounts": [],
        "web": {"host": "127.0.0.1", "port": 0, "password": ""},
        "update": {"check_on_start": False, "check_interval_hours": 6},
        "schedule": {"enable": False, "run_on_start": False},
        "shop_exchange": {"enable": False},
        "storage": {
            "data_dir": "data",
            "credentials_file": "credentials.yaml",
            "log_dir": "logs",
            "log_file": "momolauncher.log",
        },
    }


class FakeKey:
    def __init__(self, registry: "FakeWinreg", path: str) -> None:
        self.registry = registry
        self.path = path

    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class FakeWinreg:
    """只实现 desktop 模块用到的注册表操作：HKCU Run 的查询 / 写入 / 删除。"""

    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.set_calls: list[tuple[str, str, int, str]] = []
        self.delete_calls: list[str] = []

    def OpenKey(self, root: object, path: str, reserved: int = 0, access: int = 0) -> FakeKey:
        return FakeKey(self, path)

    def CreateKeyEx(self, root: object, path: str, reserved: int = 0, access: int = 0) -> FakeKey:
        return FakeKey(self, path)

    def QueryValueEx(self, key: FakeKey, name: str) -> tuple[str, int]:
        try:
            return self.values[(key.path, name)], self.REG_SZ
        except KeyError:
            raise FileNotFoundError(name) from None

    def SetValueEx(self, key: FakeKey, name: str, reserved: int, kind: int, value: str) -> None:
        self.values[(key.path, name)] = value
        self.set_calls.append((key.path, name, kind, value))

    def DeleteValue(self, key: FakeKey, name: str) -> None:
        self.delete_calls.append(name)
        if (key.path, name) not in self.values:
            raise FileNotFoundError(name)
        del self.values[(key.path, name)]


class _AppCase(unittest.TestCase):
    host = "127.0.0.1"
    password = ""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        cfg = fresh_config()
        cfg["web"] = {"host": self.host, "port": 0, "password": self.password}
        save_config(self.config_path, cfg)
        self._log_patch = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._append_patch = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._log_patch.start()
        self._append_patch.start()
        self.addCleanup(self._append_patch.stop)
        self.addCleanup(self._log_patch.stop)
        self.app = WebApp(self.config_path, host=self.host, port=0)

    # ---- 临时 Ex_M / 假 exe -------------------------------------------
    def make_exm(self, config_text: str = EXM_CONFIG_WITH_PATH, name: str = "Release") -> pathlib.Path:
        release = self.root / name
        release.mkdir(parents=True, exist_ok=True)
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ-FAKE-LOADER")
        if config_text is not None:
            with (release / desktoplib.EXM_CONFIG_NAME).open("w", encoding="utf-8", newline="") as file:
                file.write(config_text)
        return release

    def make_exe(self, name: str = "YuanShen.exe") -> pathlib.Path:
        path = self.root / "game" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"MZ-FAKE-EXE")
        return path

    def read_exm(self, release: pathlib.Path) -> str:
        with (release / desktoplib.EXM_CONFIG_NAME).open("r", encoding="utf-8", newline="") as file:
            return file.read()

    def persisted(self) -> dict:
        return load_config(self.config_path)["desktop"]

    # ---- 临时 HTTP 服务 ------------------------------------------------
    def start_server(self) -> None:
        self.server, _ = web_mod.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = self.app
        self.addCleanup(self._restore_handler, previous)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)

    def _restore_handler(self, previous: object) -> None:
        if previous is None:
            try:
                del web_mod.Handler.app
            except AttributeError:
                pass
        else:
            web_mod.Handler.app = previous

    def _close_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, path: str, body: dict | None = None, opener=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            self.url(path), data=data, headers=headers, method="GET" if body is None else "POST"
        )
        try:
            with (opener or urllib.request.build_opener()).open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 纯函数：loopback / Ex_M 解析 / gamepath 读写 / 校验 / 注册表
# ---------------------------------------------------------------------------
class LoopbackTests(unittest.TestCase):
    def test_loopback_addresses(self):
        for value in ("127.0.0.1", "127.0.0.2", "::1", "[::1]", "::ffff:127.0.0.1", "localhost", "LOCALHOST"):
            self.assertTrue(desktoplib.loopback_client(value), value)

    def test_non_loopback_addresses(self):
        for value in ("192.168.1.20", "10.0.0.5", "::ffff:192.168.1.20", "example.com", "", None, "0.0.0.0"):
            self.assertFalse(desktoplib.loopback_client(value), value)


class ExmResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)

    def _with_env(self, value: str | None):
        env = {k: v for k, v in os.environ.items() if k != "MOMOLAUNCHER_EXM_DIR"}
        if value is not None:
            env["MOMOLAUNCHER_EXM_DIR"] = value
        return patch.dict(os.environ, env, clear=True)

    def test_env_points_to_release_directory_directly(self):
        release = self.root / "Release"
        release.mkdir()
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ")
        with self._with_env(str(release)):
            self.assertEqual(desktoplib.find_exm_release_dir(), release.resolve())
            self.assertTrue(desktoplib.exm_available())

    def test_env_points_to_parent_containing_release(self):
        release = self.root / "pkg" / "Release"
        release.mkdir(parents=True)
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ")
        with self._with_env(str(self.root / "pkg")):
            self.assertEqual(desktoplib.find_exm_release_dir(), release.resolve())

    def test_frozen_uses_exe_dir_exm(self):
        exe_dir = self.root / "app"
        release = exe_dir / "ex_m" / "Release"
        release.mkdir(parents=True)
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ")
        with self._with_env(None), patch.object(desktoplib.sys, "executable", str(exe_dir / "MoMoLauncher.exe")), patch.object(
            desktoplib.sys, "frozen", True, create=True
        ):
            self.assertEqual(desktoplib.find_exm_release_dir(), release.resolve())

    def test_dev_falls_back_to_project_root_exm(self):
        project = self.root / "proj"
        release = project / "ex_m" / "Release"
        release.mkdir(parents=True)
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ")
        with self._with_env(None), patch.object(desktoplib, "project_root", return_value=project):
            self.assertEqual(desktoplib.find_exm_release_dir(), release.resolve())

    def test_broken_env_dir_falls_through_to_default_candidates(self):
        project = self.root / "proj"
        release = project / "ex_m" / "Release"
        release.mkdir(parents=True)
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ")
        with self._with_env(str(self.root / "missing")), patch.object(desktoplib, "project_root", return_value=project):
            self.assertEqual(desktoplib.find_exm_release_dir(), release.resolve())

    def test_missing_loader_means_unavailable(self):
        project = self.root / "proj"
        (project / "ex_m" / "Release").mkdir(parents=True)
        with self._with_env(None), patch.object(desktoplib, "project_root", return_value=project):
            self.assertIsNone(desktoplib.find_exm_release_dir())
            self.assertFalse(desktoplib.exm_available())
            self.assertEqual(desktoplib.read_exm_gamepath(), "")


class ExmGamepathReadWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.release = self.root / "Release"
        self.release.mkdir()

    def _write(self, text: str, newline: str | None = None) -> pathlib.Path:
        path = self.release / "config"
        with path.open("w", encoding="utf-8", newline="") as file:
            file.write(text)
        return path

    def _read(self) -> str:
        with (self.release / "config").open("r", encoding="utf-8", newline="") as file:
            return file.read()

    def test_read_gamepath_first_match_and_quotes(self):
        self._write('fpsvalue=120\ngamepath="E:\\Games\\YuanShen.exe"\nother=1\n')
        self.assertEqual(desktoplib.read_exm_gamepath(self.release), "E:\\Games\\YuanShen.exe")
        self._write("fpsvalue=120\nother=1\n")
        self.assertEqual(desktoplib.read_exm_gamepath(self.release), "")

    def test_missing_config_returns_empty(self):
        self.assertEqual(desktoplib.read_exm_gamepath(self.release), "")

    def test_write_replaces_only_gamepath_and_preserves_other_lines(self):
        original = "fpsvalue=120\nndither=1\n# 中文注释\ngamepath=E:\\Old\\YuanShen.exe\nextra=keep=me\n"
        self._write(original)
        desktoplib.write_exm_gamepath(self.release, "E:\\New Dir\\YuanShen.exe")
        self.assertEqual(
            self._read(),
            "fpsvalue=120\nndither=1\n# 中文注释\ngamepath=E:\\New Dir\\YuanShen.exe\nextra=keep=me\n",
        )
        self.assertEqual(desktoplib.read_exm_gamepath(self.release), "E:\\New Dir\\YuanShen.exe")

    def test_write_preserves_crlf_and_no_final_newline(self):
        original = "fpsvalue=120\r\ngamepath=E:\\Old.exe\r\nextra=1"
        self._write(original)
        desktoplib.write_exm_gamepath(self.release, "E:\\New.exe")
        self.assertEqual(self._read(), "fpsvalue=120\r\ngamepath=E:\\New.exe\r\nextra=1")
        self.assertNotIn("\n", self._read().replace("\r\n", ""))

    def test_write_appends_when_missing_keeps_original_style(self):
        self._write("fpsvalue=120\nndither=1\n")
        desktoplib.write_exm_gamepath(self.release, "E:\\Games\\YuanShen.exe")
        self.assertEqual(self._read(), "fpsvalue=120\nndither=1\ngamepath=E:\\Games\\YuanShen.exe\n")

    def test_write_appends_to_file_without_final_newline(self):
        self._write("fpsvalue=120")
        desktoplib.write_exm_gamepath(self.release, "E:\\Games\\YuanShen.exe")
        self.assertEqual(self._read(), "fpsvalue=120\ngamepath=E:\\Games\\YuanShen.exe")

    def test_write_empty_file(self):
        self._write("")
        desktoplib.write_exm_gamepath(self.release, "E:\\Games\\YuanShen.exe")
        self.assertEqual(self._read(), "gamepath=E:\\Games\\YuanShen.exe\n")

    def test_write_collapses_duplicate_gamepath_lines_to_first_position(self):
        self._write("a=1\ngamepath=one\nb=2\ngamepath=two\n")
        desktoplib.write_exm_gamepath(self.release, "E:\\Only.exe")
        self.assertEqual(self._read(), "a=1\ngamepath=E:\\Only.exe\nb=2\n")

    def test_write_requires_existing_config(self):
        with self.assertRaises(FileNotFoundError):
            desktoplib.write_exm_gamepath(self.release, "E:\\Games\\YuanShen.exe")


class GameExeValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)

    def test_valid_exe_with_quotes_and_whitespace_is_normalized(self):
        exe = self.root / "YuanShen.exe"
        exe.write_bytes(b"MZ")
        self.assertEqual(desktoplib.validate_game_exe(f'  "{exe}"  '), str(exe))
        self.assertTrue(desktoplib.is_valid_game_exe(str(exe)))

    def test_invalid_paths_raise_contract_message(self):
        missing = self.root / "missing.exe"
        not_exe = self.root / "YuanShen.txt"
        not_exe.write_text("x", encoding="utf-8")
        directory = self.root / "dir.exe"
        directory.mkdir()
        for value in ("", "   ", '""', str(missing), str(not_exe), str(directory), str(self.root)):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "原神游戏路径无效，请选择 YuanShen.exe"):
                    desktoplib.validate_game_exe(value)
                self.assertFalse(desktoplib.is_valid_game_exe(value))


class AutostartTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.winreg = FakeWinreg()
        self._modules = patch.dict(sys.modules, {"winreg": self.winreg})
        self._modules.start()
        self.addCleanup(self._modules.stop)

    def test_supported_requires_windows_and_frozen(self):
        # 本机是 Windows 开发环境：未 frozen → 不支持
        self.assertFalse(desktoplib.autostart_supported())
        with patch.object(desktoplib.sys, "frozen", True, create=True):
            self.assertTrue(desktoplib.autostart_supported())

    def test_registry_helpers(self):
        self.assertFalse(desktoplib.autostart_registry_installed())
        desktoplib.set_autostart_registry(True)
        self.assertTrue(desktoplib.autostart_registry_installed())
        path, name, kind, value = self.winreg.set_calls[-1]
        self.assertEqual(path, r"Software\Microsoft\Windows\CurrentVersion\Run")
        self.assertEqual(name, "MoMoLauncher")
        self.assertEqual(kind, self.winreg.REG_SZ)
        self.assertEqual(value, f'"{sys.executable}" --autostart')
        self.assertTrue(value.endswith('" --autostart'))
        desktoplib.set_autostart_registry(False)
        self.assertFalse(desktoplib.autostart_registry_installed())
        self.assertEqual(self.winreg.delete_calls, ["MoMoLauncher"])
        # 已不存在时关闭也不报错
        desktoplib.set_autostart_registry(False)
        self.assertEqual(self.winreg.delete_calls, ["MoMoLauncher", "MoMoLauncher"])

    def test_autostart_enabled_reads_registry_when_supported_else_config(self):
        cfg = {"desktop": {"autostart": True}}
        self.assertTrue(desktoplib.autostart_enabled(cfg))  # 开发模式读配置
        self.assertFalse(desktoplib.autostart_enabled({"desktop": {"autostart": False}}))
        with patch.object(desktoplib, "autostart_supported", return_value=True):
            self.assertFalse(desktoplib.autostart_enabled(cfg))  # 安装版读注册表（当前为空）
            desktoplib.set_autostart_registry(True)
            self.assertTrue(desktoplib.autostart_enabled({"desktop": {"autostart": False}}))


# ---------------------------------------------------------------------------
# WebApp：desktop_info / settings
# ---------------------------------------------------------------------------
class DesktopInfoTests(_AppCase):
    def test_info_defaults_shape(self):
        release = self.make_exm("fpsvalue=120\ngamepath=E:\\Games\\YuanShen.exe\n")
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            info = self.app.desktop_info(local=True)
        self.assertEqual(
            set(info),
            {
                "local", "desktop_mode", "version", "repo", "release_url", "close_behavior",
                "close_behavior_options", "autostart", "autostart_supported", "game_path",
                "exm_available", "exm_loader",
            },
        )
        self.assertIs(info["local"], True)
        self.assertIs(info["desktop_mode"], False)
        self.assertEqual(info["version"], "12241")
        self.assertEqual(info["repo"], "MoMo-chan-987/MoMoL-r")
        self.assertEqual(info["release_url"], "https://github.com/MoMo-chan-987/MoMoL-r/releases")
        self.assertEqual(info["close_behavior"], "minimize_to_taskbar")
        self.assertEqual(
            info["close_behavior_options"],
            [
                {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
                {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
                {"value": "exit", "label": "直接退出程序"},
            ],
        )
        self.assertIs(info["autostart"], False)
        self.assertIs(info["autostart_supported"], False)
        self.assertEqual(info["game_path"], "E:\\Games\\YuanShen.exe")
        self.assertIs(info["exm_available"], True)
        self.assertEqual(info["exm_loader"], "loader.release.exe")
        self.assertIs(self.app.desktop_info(local=False)["local"], False)

    def test_desktop_mode_follows_env(self):
        with patch.dict(os.environ, {"MOMOLAUNCHER_DESKTOP": "1"}):
            self.assertIs(self.app.desktop_info()["desktop_mode"], True)
        with patch.dict(os.environ, {"MOMOLAUNCHER_DESKTOP": "0"}):
            self.assertIs(self.app.desktop_info()["desktop_mode"], False)

    def test_config_game_path_takes_priority_over_exm(self):
        release = self.make_exm("gamepath=E:\\From\\Exm.exe\n")
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            self.app.update_desktop_settings({"close_behavior": "exit"}, local=True)
            self.assertEqual(self.app.desktop_info()["game_path"], "E:\\From\\Exm.exe")
            exe = self.make_exe()
            self.app.update_desktop_settings({"game_path": str(exe)}, local=True)
            info = self.app.desktop_info()
        self.assertEqual(info["game_path"], str(exe))

    def test_exm_unavailable_when_no_candidate(self):
        empty_project = self.root / "nope"
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.root / "absent")}), patch.object(
            desktoplib, "project_root", return_value=empty_project
        ):
            info = self.app.desktop_info()
        self.assertIs(info["exm_available"], False)
        self.assertEqual(info["game_path"], "")


class DesktopSettingsTests(_AppCase):
    def test_close_behavior_saved_and_returned(self):
        result = self.app.update_desktop_settings({"close_behavior": "minimize_to_tray"}, local=True)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["close_behavior"], "minimize_to_tray")
        self.assertEqual(result["local"], True)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_tray")
        # 其它字段原样保留
        self.assertEqual(self.persisted()["game_path"], "")
        self.assertEqual(self.persisted()["autostart"], False)
        loaded = load_config(self.config_path)
        self.assertEqual(loaded["desktop"]["close_behavior"], "minimize_to_tray")

    def test_invalid_close_behavior_is_400_and_not_saved(self):
        with self.assertRaisesRegex(ValueError, "关闭行为"):
            self.app.update_desktop_settings({"close_behavior": "hibernate"}, local=True)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")
        for bad in (None, "", 123, "EXIT"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "关闭行为"):
                self.app.update_desktop_settings({"close_behavior": bad}, local=True)

    def test_empty_payload_is_noop_success(self):
        before = self.persisted()
        result = self.app.update_desktop_settings({}, local=True)
        self.assertEqual((result["ok"], result["close_behavior"]), (True, "minimize_to_taskbar"))
        self.assertEqual(self.persisted(), before)

    def test_autostart_true_unsupported_is_400(self):
        with self.assertRaisesRegex(ValueError, "开机自启仅在安装版中可用"):
            self.app.update_desktop_settings({"autostart": True}, local=True)
        self.assertEqual(self.persisted()["autostart"], False)

    def test_autostart_false_allowed_in_dev(self):
        result = self.app.update_desktop_settings({"autostart": False}, local=True)
        self.assertEqual((result["ok"], result["autostart"]), (True, False))

    def test_autostart_supported_writes_and_deletes_registry(self):
        winreg = FakeWinreg()
        with patch.dict(sys.modules, {"winreg": winreg}), patch.object(
            desktoplib, "autostart_supported", return_value=True
        ):
            result = self.app.update_desktop_settings({"autostart": True}, local=True)
            self.assertEqual((result["ok"], result["autostart"], result["autostart_supported"]), (True, True, True))
            self.assertEqual(winreg.values[(desktoplib.AUTOSTART_REG_PATH, "MoMoLauncher")], f'"{sys.executable}" --autostart')
            self.assertEqual(self.persisted()["autostart"], True)

            result = self.app.update_desktop_settings({"autostart": False}, local=True)
            self.assertEqual((result["ok"], result["autostart"]), (True, False))
            self.assertNotIn((desktoplib.AUTOSTART_REG_PATH, "MoMoLauncher"), winreg.values)
            self.assertEqual(self.persisted()["autostart"], False)

    def test_autostart_registry_failure_leaves_config_unchanged(self):
        with patch.object(desktoplib, "autostart_supported", return_value=True), patch.object(
            desktoplib, "set_autostart_registry", side_effect=OSError("注册表拒绝访问")
        ):
            with self.assertRaisesRegex(ValueError, "设置开机自启失败"):
                self.app.update_desktop_settings({"autostart": True}, local=True)
        self.assertEqual(self.persisted()["autostart"], False)

    def test_game_path_valid_updates_exm_and_config(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        exe = self.make_exe()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            result = self.app.update_desktop_settings({"game_path": f'"{exe}"'}, local=True)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["game_path"], str(exe))
        self.assertEqual(self.persisted()["game_path"], str(exe))
        content = self.read_exm(release)
        self.assertIn(f"gamepath={exe}\n", content)
        self.assertIn("fpsvalue=120\n", content)
        self.assertIn("ndither=1\n", content)
        self.assertIn("# 中文注释保留\n", content)
        self.assertIn("extra=keep=me\n", content)
        self.assertNotIn("Old\\Genshin", content)

    def test_game_path_invalid_is_400_and_no_side_effect(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        exe = self.make_exe()
        bad_candidates = [
            "",
            "   ",
            str(self.root / "missing.exe"),
            str(exe.with_suffix(".txt")),
        ]
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            for bad in bad_candidates:
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "原神游戏路径无效，请选择 YuanShen.exe"):
                    self.app.update_desktop_settings({"game_path": bad}, local=True)
            # 同时带合法 close_behavior 也因校验失败而不落盘（先校验后写入）
            with self.assertRaisesRegex(ValueError, "原神游戏路径无效"):
                self.app.update_desktop_settings({"close_behavior": "exit", "game_path": str(self.root / "nope.exe")}, local=True)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")
        self.assertEqual(self.persisted()["game_path"], "")
        self.assertEqual(self.read_exm(release), EXM_CONFIG_WITH_PATH)

    def test_game_path_requires_exm_config(self):
        release = self.make_exm(config_text=None)
        exe = self.make_exe()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            with self.assertRaisesRegex(ValueError, "Ex_M"):
                self.app.update_desktop_settings({"game_path": str(exe)}, local=True)
            info = self.app.desktop_info()
        self.assertIs(info["exm_available"], True)
        self.assertEqual(self.persisted()["game_path"], "")

    def test_game_path_no_exm_dir_is_400(self):
        exe = self.make_exe()
        empty_project = self.root / "nope"
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.root / "absent")}), patch.object(
            desktoplib, "project_root", return_value=empty_project
        ):
            with self.assertRaisesRegex(ValueError, "Ex_M"):
                self.app.update_desktop_settings({"game_path": str(exe)}, local=True)
        self.assertEqual(self.persisted()["game_path"], "")

    def test_combined_payload_applies_all_three(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        exe = self.make_exe()
        winreg = FakeWinreg()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}), patch.dict(
            sys.modules, {"winreg": winreg}
        ), patch.object(desktoplib, "autostart_supported", return_value=True):
            result = self.app.update_desktop_settings(
                {"close_behavior": "exit", "autostart": True, "game_path": str(exe)}, local=True
            )
        self.assertIs(result["ok"], True)
        self.assertEqual(result["close_behavior"], "exit")
        self.assertEqual(result["autostart"], True)
        self.assertEqual(result["game_path"], str(exe))
        self.assertEqual(self.persisted(), {"close_behavior": "exit", "autostart": True, "game_path": str(exe)})
        self.assertIn(f"gamepath={exe}\n", self.read_exm(release))

    def test_non_local_is_forbidden_without_side_effects(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        exe = self.make_exe()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            for payload in (
                {"close_behavior": "exit"},
                {"game_path": str(exe)},
                {"autostart": True},
            ):
                with self.subTest(payload=payload), self.assertRaisesRegex(PermissionError, "仅允许本机操作"):
                    self.app.update_desktop_settings(payload, local=False)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")
        self.assertEqual(self.read_exm(release), EXM_CONFIG_WITH_PATH)


# ---------------------------------------------------------------------------
# WebApp：启动原神（mock Popen，不真的启动游戏）
# ---------------------------------------------------------------------------
class LaunchGameTests(_AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.release = self.make_exm("fpsvalue=120\ngamepath=E:\\From\\Exm\\YuanShen.exe\n")
        self.exe = self.make_exe()
        self.env = patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.release)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _set_game_path(self, value: str) -> None:
        with self.app.lock:
            self.app.config["desktop"]["game_path"] = value
            save_config(self.config_path, self.app.config)

    def _mock_popen(self, **kwargs):
        popen = MagicMock(return_value=MagicMock(pid=4242))
        patcher = patch.object(web_mod.subprocess, "Popen", popen)
        patcher.start()
        self.addCleanup(patcher.stop)
        return popen

    def test_launch_uses_loader_cwd_and_detached_flags(self):
        self._set_game_path(str(self.exe))
        popen = self._mock_popen()
        result = self.app.launch_game(local=True)
        self.assertEqual(result, {"ok": True, "started": True, "message": "正在启动原神…"})
        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(self.release.resolve() / "loader.release.exe")])
        self.assertEqual(kwargs["cwd"], str(self.release.resolve()))
        self.assertIs(kwargs["close_fds"], True)
        if os.name == "nt":
            self.assertEqual(
                kwargs["creationflags"],
                subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        # 不等待、不传参数、不把游戏路径当参数
        self.assertNotIn("wait", kwargs)
        self.assertTrue(any("已启动原神" in line for line in self.app.logs))

    def test_launch_falls_back_to_exm_config_gamepath(self):
        # config.desktop.game_path 留空时，用 Ex_M config 里的 gamepath（这里指向真实存在的假 exe）
        desktoplib.write_exm_gamepath(self.release, str(self.exe))
        self._set_game_path("")
        popen = self._mock_popen()
        result = self.app.launch_game(local=True)
        self.assertTrue(result["started"])
        popen.assert_called_once()

    def test_launch_without_valid_game_path_is_400(self):
        popen = self._mock_popen()
        self._set_game_path("")
        with self.assertRaisesRegex(ValueError, "请先在桌面设置中设置游戏路径"):
            self.app.launch_game(local=True)
        self._set_game_path(str(self.root / "gone.exe"))
        with self.assertRaisesRegex(ValueError, "请先在桌面设置中设置游戏路径"):
            self.app.launch_game(local=True)
        popen.assert_not_called()

    def test_launch_missing_exm_is_400(self):
        popen = self._mock_popen()
        self._set_game_path(str(self.exe))
        with patch.object(desktoplib, "find_exm_release_dir", return_value=None):
            with self.assertRaisesRegex(ValueError, "Ex_M"):
                self.app.launch_game(local=True)
        popen.assert_not_called()

    def test_launch_popen_failure_becomes_message_not_crash(self):
        self._set_game_path(str(self.exe))
        with patch.object(web_mod.subprocess, "Popen", side_effect=OSError("拒绝访问")):
            with self.assertRaisesRegex(ValueError, "启动原神失败"):
                self.app.launch_game(local=True)
        self.assertTrue(any("启动原神失败" in line for line in self.app.logs))

    def test_launch_non_local_is_forbidden_before_popen(self):
        self._set_game_path(str(self.exe))
        popen = self._mock_popen()
        with self.assertRaisesRegex(PermissionError, "仅允许本机操作"):
            self.app.launch_game(local=False)
        popen.assert_not_called()


# ---------------------------------------------------------------------------
# HTTP 路由 + 鉴权
# ---------------------------------------------------------------------------
class DesktopHttpTests(_AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.start_server()
        self.release = self.make_exm(EXM_CONFIG_WITH_PATH)
        self.exe = self.make_exe()
        self.env = patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.release)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_get_desktop_info_route(self):
        status, body = self.request("/api/desktop/info")
        self.assertEqual(status, 200)
        self.assertEqual(body["local"], True)
        self.assertEqual(body["repo"], "MoMo-chan-987/MoMoL-r")
        self.assertEqual(body["game_path"], "E:\\Old\\Genshin\\YuanShen.exe")
        self.assertTrue(body["exm_available"])
        self.assertNotIn("ok", body)

    def test_post_settings_route_success_and_errors(self):
        status, body = self.request("/api/desktop/settings", {"close_behavior": "minimize_to_tray"})
        self.assertEqual((status, body["ok"], body["close_behavior"]), (200, True, "minimize_to_tray"))
        status, body = self.request("/api/desktop/settings", {"close_behavior": "bad"})
        self.assertEqual((status, body["ok"]), (400, False))
        self.assertIn("关闭行为", body["error"])
        status, body = self.request("/api/desktop/settings", {"autostart": True})
        self.assertEqual((status, body["ok"]), (400, False))
        self.assertEqual(body["error"], "开机自启仅在安装版中可用")
        status, body = self.request("/api/desktop/settings", {"game_path": str(self.exe)})
        self.assertEqual((status, body["ok"], body["game_path"]), (200, True, str(self.exe)))

    def test_post_launch_route_mocked(self):
        self.request("/api/desktop/settings", {"game_path": str(self.exe)})
        popen = MagicMock(return_value=MagicMock(pid=777))
        with patch.object(web_mod.subprocess, "Popen", popen):
            status, body = self.request("/api/desktop/launch-game", {})
        self.assertEqual((status, body), (200, {"ok": True, "started": True, "message": "正在启动原神…"}))
        popen.assert_called_once()

    def test_non_local_requests_are_403(self):
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            status, info = self.request("/api/desktop/info")
            self.assertEqual((status, info["local"]), (200, False))
            popen = MagicMock()
            with patch.object(web_mod.subprocess, "Popen", popen):
                s1, b1 = self.request("/api/desktop/settings", {"close_behavior": "exit"})
                s2, b2 = self.request("/api/desktop/launch-game", {})
        self.assertEqual((s1, b1), (403, {"ok": False, "error": "仅允许本机操作"}))
        self.assertEqual((s2, b2), (403, {"ok": False, "error": "仅允许本机操作"}))
        popen.assert_not_called()
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")

    def test_desktop_routes_require_post(self):
        status, body = self.request("/api/desktop/settings")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])


class LoopbackNoAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        self._log_patch = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._append_patch = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._log_patch.start()
        self._append_patch.start()
        self.addCleanup(self._append_patch.stop)
        self.addCleanup(self._log_patch.stop)

    def _make_app(self, host: str, password: str = "") -> WebApp:
        cfg = fresh_config()
        cfg["web"] = {"host": host, "port": 0, "password": password}
        save_config(self.config_path, cfg)
        return WebApp(self.config_path, host=host, port=0)

    def _serve(self, app: WebApp):
        server, _ = web_mod.create_server("127.0.0.1", 0)
        port = server.server_address[1]
        previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def cleanup():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            if previous is None:
                try:
                    del web_mod.Handler.app
                except AttributeError:
                    pass
            else:
                web_mod.Handler.app = previous

        self.addCleanup(cleanup)

        def request(path: str, body: dict | None = None, opener=None):
            data = None if body is None else json.dumps(body).encode("utf-8")
            headers = {"Content-Type": "application/json"} if body is not None else {}
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="GET" if body is None else "POST"
            )
            try:
                with (opener or urllib.request.build_opener()).open(req, timeout=10) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        return request

    def test_loopback_host_needs_no_password_or_session(self):
        app = self._make_app("127.0.0.1")
        self.assertFalse(app.need_auth)
        self.assertFalse(app.auth_status()["need_auth"])
        request = self._serve(app)
        status, body = request("/api/auth/status")
        self.assertEqual((status, body["need_auth"], body["password_set"]), (200, False, False))
        status, config = request("/api/config")
        self.assertEqual((status, config["desktop"]["close_behavior"]), (200, "minimize_to_taskbar"))
        status, info = request("/api/desktop/info")
        self.assertEqual((status, info["local"]), (200, True))
        # 本机模式没有密码时不允许走「设置密码/登录」流程
        status, body = request("/api/auth/login", {"password": "whatever-password"})
        self.assertEqual(status, 400)

    def test_localhost_and_ipv6_are_local_but_lan_ip_is_external(self):
        self.assertFalse(self._make_app("localhost").need_auth)
        self.assertFalse(self._make_app("::1").need_auth)
        self.assertTrue(self._make_app("0.0.0.0").need_auth)
        self.assertTrue(self._make_app("192.168.1.10").need_auth)

    def test_external_host_keeps_auth_flow_and_protects_desktop_writes(self):
        app = self._make_app("0.0.0.0")
        self.assertTrue(app.need_auth)
        request = self._serve(app)
        # 未认证：除 auth/status 外全部 401
        for path, body in (
            ("/api/config", None),
            ("/api/desktop/info", None),
            ("/api/desktop/settings", {"close_behavior": "exit"}),
            ("/api/desktop/launch-game", {}),
            ("/api/update/status", None),
        ):
            status, payload = request(path, body)
            self.assertEqual(status, 401, f"{path} should require auth")
            self.assertEqual(payload, {"ok": False, "error": "未登录"})
        status, auth = request("/api/auth/status")
        self.assertEqual((status, auth), (200, {"need_auth": True, "password_set": False}))
        # 非回环客户端即使未登录，桌面写接口也直接 403（契约：非回环 POST 返回 403）
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            for path, body in (("/api/desktop/settings", {"close_behavior": "exit"}), ("/api/desktop/launch-game", {})):
                status, payload = request(path, body)
                self.assertEqual((status, payload), (403, {"ok": False, "error": "仅允许本机操作"}), path)
        # 首次设置外网访问密码
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        status, setup = request("/api/auth/setup", {"password": "external-pass-123"}, opener=opener)
        self.assertEqual((status, setup), (200, {"ok": True}))
        # 登录后可以读取 config / update / desktop info
        for path in ("/api/config", "/api/update/status"):
            status, payload = request(path, None, opener=opener)
            self.assertEqual(status, 200, path)
        status, info = request("/api/desktop/info", None, opener=opener)
        self.assertEqual((status, info["local"]), (200, True))  # 请求来自 127.0.0.1
        # 但非回环客户端的桌面写操作仍 403
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            status, payload = request("/api/desktop/settings", {"close_behavior": "exit"}, opener=opener)
        self.assertEqual((status, payload), (403, {"ok": False, "error": "仅允许本机操作"}))
        self.assertEqual(load_config(self.config_path)["desktop"]["close_behavior"], "minimize_to_taskbar")
        # 注销/未登录的会话不存在；换个没有 cookie 的 opener 仍 401
        status, _payload = request("/api/config")
        self.assertEqual(status, 401)

    def test_external_host_with_existing_password_requires_login(self):
        app = self._make_app("0.0.0.0", password=PASSWORD)
        request = self._serve(app)
        status, auth = request("/api/auth/status")
        self.assertEqual((status, auth), (200, {"need_auth": True, "password_set": True}))
        status, payload = request("/api/auth/login", {"password": "wrong-password"})
        self.assertEqual((status, payload["ok"]), (400, False))
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        status, payload = request("/api/auth/login", {"password": PASSWORD}, opener=opener)
        self.assertEqual((status, payload), (200, {"ok": True}))
        status, payload = request("/api/desktop/info", None, opener=opener)
        self.assertEqual((status, payload["local"]), (200, True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
