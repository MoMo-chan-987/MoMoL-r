# -*- coding: utf-8 -*-
"""MoMoLauncher 桌面后端测试：桌面信息 / 设置 / 开机自启 / Ex_M / 启动原神 / 本机回环访问。

全部离线：
* Ex_M 永远指向临时假目录（``MOMOLAUNCHER_EXM_DIR``），不会读写真实 ``ex_m/Release``；
* 注册表用假 ``winreg`` 模块；``subprocess.Popen`` 一律 mock，不会真的启动游戏；
* HTTP 路由测试起在 127.0.0.1 的临时随机端口，用完即关；
* 12242 起独立浏览器 Web 控制台/外网监听/密码认证已移除，仅保留回环本地 API，
  非回环请求在路由入口统一 403，``/api/auth/*`` 不再存在。
"""

from __future__ import annotations

import contextlib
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
from momolauncher.core.config import DEFAULT_CONFIG, load_config, normalize_config, save_config
from momolauncher.service import web as web_mod
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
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
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, fresh_config())
        self._log_patch = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._append_patch = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._log_patch.start()
        self._append_patch.start()
        self.addCleanup(self._append_patch.stop)
        self.addCleanup(self._log_patch.stop)
        # 只允许回环监听：本地 API / 桌面 WebView2 均走 127.0.0.1。
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.addCleanup(self.app._clear_launch_capture)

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

    def _request(self, path: str, body: dict | None = None, *, method: str | None = None):
        """发送本机请求，返回 (status, body, headers)；headers 用于检查是否误发 Cookie。"""
        if method is None:
            method = "GET" if body is None else "POST"
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.url(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.build_opener().open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)

    def request(self, path: str, body: dict | None = None, *, method: str | None = None):
        status, payload, _headers = self._request(path, body, method=method)
        return status, payload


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

    def test_reconcile_restores_blank_gamepath_from_config_and_keeps_exm_options(self):
        exe = self.root / "game" / "YuanShen.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ-FAKE-EXE")
        self._write("fpsvalue=144\nndither=1\nhideuid=1\ngamepath=\nextra=keep=me\n")
        config = {"desktop": {"game_path": str(exe)}}
        self.assertTrue(desktoplib.reconcile_exm_gamepath(config, release_dir=self.release))
        self.assertEqual(
            self._read(),
            f"fpsvalue=144\nndither=1\nhideuid=1\ngamepath={exe}\nextra=keep=me\n",
        )
        self.assertFalse(desktoplib.reconcile_exm_gamepath(config, release_dir=self.release))

        # 空值或失效路径不应覆盖用户已有的 Ex_M 配置。
        desktoplib.write_exm_gamepath(self.release, "E:\\Keep\\YuanShen.exe")
        self.assertFalse(desktoplib.reconcile_exm_gamepath({"desktop": {"game_path": str(self.root / "missing.exe")}}, release_dir=self.release))
        self.assertFalse(desktoplib.reconcile_exm_gamepath({"desktop": {"game_path": ""}}, release_dir=self.release))
        self.assertEqual(desktoplib.read_exm_gamepath(self.release), "E:\\Keep\\YuanShen.exe")


class ExmOptionsReadWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.release = self.root / "Release"
        self.release.mkdir()

    def _write(self, text: str) -> pathlib.Path:
        path = self.release / "config"
        with path.open("w", encoding="utf-8", newline="") as file:
            file.write(text)
        return path

    def _read(self) -> str:
        with (self.release / "config").open("r", encoding="utf-8", newline="") as file:
            return file.read()

    def test_read_options_returns_typed_values_and_none_for_missing_or_invalid(self):
        self._write(
            "fpsvalue=144\n"
            "ndither=1\n"
            "hideuid=0\n"
            "gamepath=E:\\Games\\YuanShen.exe\n"
            "extra=keep=me\n"
        )
        self.assertEqual(
            desktoplib.read_exm_options(self.release),
            {"fpsvalue": 144, "ndither": 1, "hideuid": 0},
        )
        self._write("fpsvalue=144\n")
        self.assertEqual(
            desktoplib.read_exm_options(self.release),
            {"fpsvalue": 144, "ndither": None, "hideuid": None},
        )
        for raw in ("fpsvalue=0\n", "fpsvalue=1001\n", "fpsvalue=abc\n", "fpsvalue=\n"):
            self._write(raw)
            self.assertEqual(desktoplib.read_exm_options(self.release)["fpsvalue"], None, raw)
        for raw in ("ndither=2\n", "ndither=-1\n", "ndither=true\n", "ndither=\n", "hideuid=yes\n"):
            self._write(raw)
            opts = desktoplib.read_exm_options(self.release)
            self.assertIsNone(opts["ndither"], raw)
            self.assertIsNone(opts["hideuid"], raw)
        # 不存在的 config 返回全 None
        (self.release / "config").unlink()
        self.assertEqual(
            desktoplib.read_exm_options(self.release),
            {"fpsvalue": None, "ndither": None, "hideuid": None},
        )

    def test_validate_exm_options_accepts_allowed_types_and_rejects_invalid(self):
        self.assertEqual(
            desktoplib.validate_exm_options(
                {"fpsvalue": "144", "ndither": True, "hideuid": "0"}
            ),
            {"fpsvalue": 144, "ndither": 1, "hideuid": 0},
        )
        self.assertEqual(
            desktoplib.validate_exm_options({"FPSVALUE": 60, "NDITHER": "1", "HIDEUID": 1}),
            {"fpsvalue": 60, "ndither": 1, "hideuid": 1},
        )
        self.assertEqual(desktoplib.validate_exm_options({}), {})
        bad_payloads = [
            {"fpsvalue": 0},
            {"fpsvalue": 1001},
            {"fpsvalue": 120.5},
            {"fpsvalue": "120.0"},
            {"fpsvalue": True},
            {"fpsvalue": "abc"},
            {"fpsvalue": ""},
            {"fpsvalue": None},
            {"ndither": 2},
            {"ndither": "on"},
            {"ndither": None},
            {"hideuid": -1},
            {"hideuid": "true"},
            {"unknown": 1},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                desktoplib.validate_exm_options(payload)
        for payload in (None, [], "fpsvalue=120"):
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, "JSON 对象"):
                desktoplib.validate_exm_options(payload)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "不支持的 Ex_M 选项"):
            desktoplib.validate_exm_options({"gamepath": "E:\\a.exe"})
        with self.assertRaisesRegex(ValueError, "帧率上限"):
            desktoplib.validate_exm_options({"fpsvalue": 0})
        with self.assertRaisesRegex(ValueError, "ndither 只能是 0 或 1"):
            desktoplib.validate_exm_options({"ndither": 2})

    def test_write_options_changes_only_given_keys_preserves_comments_and_others(self):
        original = (
            "fpsvalue=120\n"
            "ndither=1\n"
            "# 中文注释保留\n"
            "gamepath=E:\\Games\\YuanShen.exe\n"
            "hideuid=0\n"
            "extra=keep=me\n"
        )
        self._write(original)
        desktoplib.write_exm_options(self.release, {"fpsvalue": 144, "hideuid": 1})
        self.assertEqual(
            self._read(),
            "fpsvalue=144\n"
            "ndither=1\n"
            "# 中文注释保留\n"
            "gamepath=E:\\Games\\YuanShen.exe\n"
            "hideuid=1\n"
            "extra=keep=me\n",
        )
        self.assertEqual(
            desktoplib.read_exm_options(self.release),
            {"fpsvalue": 144, "ndither": 1, "hideuid": 1},
        )

    def test_write_combined_config_crlf_and_multiple_missing_keys(self):
        original = "fpsvalue=120\r\ngamepath=E:\\Old.exe\r\nextra=1"
        self._write(original)
        desktoplib.write_exm_config(
            self.release,
            {"fpsvalue": 165, "ndither": 0, "hideuid": 1, "gamepath": "E:\\New.exe"},
        )
        self.assertEqual(
            self._read(),
            "fpsvalue=165\r\n"
            "gamepath=E:\\New.exe\r\n"
            "extra=1\r\n"
            "ndither=0\r\n"
            "hideuid=1",
        )
        self.assertNotIn("\n", self._read().replace("\r\n", ""))
        # 有末尾换行时新增项也保留末尾换行；重复键折叠到第一次出现的位置
        self._write("fpsvalue=120\nfoo=1\nfpsvalue=60\nndither=1\n")
        desktoplib.write_exm_config(self.release, {"fpsvalue": 90, "hideuid": 1})
        self.assertEqual(
            self._read(),
            "fpsvalue=90\nfoo=1\nndither=1\nhideuid=1\n",
        )

    def test_write_options_requires_existing_config(self):
        with self.assertRaises(FileNotFoundError):
            desktoplib.write_exm_options(self.release, {"fpsvalue": 120})
        self._write("fpsvalue=120\n")
        with self.assertRaisesRegex(ValueError, "不支持的 Ex_M 配置项"):
            desktoplib.write_exm_config(self.release, {"other": 1})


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
                "close_behavior_options", "post_launch_behavior", "post_launch_behavior_options",
                "autostart", "autostart_supported", "game_path",
                "game_path_valid", "exm_available", "exm_loader", "exm_config_available", "exm_options",
                "gfu_available", "gfu_loader", "gfu_version", "gfu_fps",
                "launch_backend_preference", "launch_backend_effective", "launch_policy",
            },
        )
        self.assertIs(info["local"], True)
        self.assertIs(info["desktop_mode"], False)
        self.assertEqual(info["version"], "12261")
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
        self.assertEqual(info["post_launch_behavior"], "minimize_to_taskbar")
        self.assertEqual(
            info["post_launch_behavior_options"],
            [
                {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
                {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
                {"value": "stay_open", "label": "保持窗口显示"},
            ],
        )
        self.assertIs(info["autostart"], False)
        self.assertIs(info["autostart_supported"], False)
        self.assertEqual(info["game_path"], "E:\\Games\\YuanShen.exe")
        self.assertIs(info["game_path_valid"], False)
        self.assertIs(info["exm_available"], True)
        self.assertEqual(info["exm_loader"], "loader.release.exe")
        self.assertIs(info["exm_config_available"], True)
        self.assertEqual(info["exm_options"], {"fpsvalue": 120, "ndither": None, "hideuid": None})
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
            self.assertIs(self.app.desktop_info()["game_path_valid"], False)
            exe = self.make_exe()
            self.app.update_desktop_settings({"game_path": str(exe)}, local=True)
            info = self.app.desktop_info()
        self.assertEqual(info["game_path"], str(exe))
        self.assertIs(info["game_path_valid"], True)

    def test_startup_restores_exm_gamepath_from_saved_config_after_upgrade(self):
        release = self.make_exm("fpsvalue=144\nndither=1\nhideuid=1\ngamepath=\n")
        exe = self.make_exe()
        with self.app.lock:
            self.app.config["desktop"]["game_path"] = str(exe)
            save_config(self.config_path, self.app.config)
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            restarted = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.assertEqual(self.read_exm(release), f"fpsvalue=144\nndither=1\nhideuid=1\ngamepath={exe}\n")
        self.assertEqual(desktoplib.read_exm_options(release), {"fpsvalue": 144, "ndither": 1, "hideuid": 1})
        self.assertTrue(any("升级兼容" in line for line in restarted.logs))

    def test_exm_unavailable_when_no_candidate(self):
        empty_project = self.root / "nope"
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.root / "absent")}), patch.object(
            desktoplib, "project_root", return_value=empty_project
        ):
            info = self.app.desktop_info()
        self.assertIs(info["exm_available"], False)
        self.assertIs(info["exm_config_available"], False)
        self.assertIsNone(info["exm_options"])
        self.assertEqual(info["game_path"], "")

    def test_exm_config_missing_marks_options_unavailable(self):
        release = self.make_exm("fpsvalue=120\n")
        for candidate in list(release.iterdir()):
            candidate.unlink()
        (release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ-FAKE-LOADER")
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            info = self.app.desktop_info()
        self.assertIs(info["exm_available"], True)
        self.assertIs(info["exm_config_available"], False)
        self.assertIsNone(info["exm_options"])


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
        self.assertEqual(self.persisted(), {"close_behavior": "exit", "post_launch_behavior": "minimize_to_taskbar", "autostart": True, "game_path": str(exe), "launch_backend": "exh", "gfu_fps": 120})
        self.assertIn(f"gamepath={exe}\n", self.read_exm(release))

    def test_exm_options_saved_to_config_and_returned_without_touching_config_yaml(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            result = self.app.update_desktop_settings(
                {"exm_options": {"fpsvalue": 144, "ndither": 0, "hideuid": 1}}, local=True
            )
        self.assertIs(result["ok"], True)
        self.assertEqual(result["exm_options"], {"fpsvalue": 144, "ndither": 0, "hideuid": 1})
        self.assertTrue(result["exm_config_available"])
        self.assertEqual(
            self.read_exm(release),
            "fpsvalue=144\n"
            "ndither=0\n"
            "# 中文注释保留\n"
            "gamepath=E:\\Old\\Genshin\\YuanShen.exe\n"
            "extra=keep=me\n"
            "hideuid=1\n",
        )
        self.assertNotIn("exm_options", self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(self.persisted(), {"close_behavior": "minimize_to_taskbar", "post_launch_behavior": "minimize_to_taskbar", "autostart": False, "game_path": "", "launch_backend": "exh", "gfu_fps": 120})

    def test_exm_options_invalid_is_400_with_no_partial_write(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        before = self.read_exm(release)
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            cases = [
                {"fpsvalue": 144, "ndither": 2},
                {"fpsvalue": 0},
                {"fpsvalue": 1001},
                {"fpsvalue": "abc"},
                {"hideuid": "yes"},
                {"fpsvalue": 144, "other": 1},
                {},
            ]
            for options in cases[:-1]:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    self.app.update_desktop_settings(
                        {"close_behavior": "exit", "exm_options": options}, local=True
                    )
            with self.subTest(options=cases[-1]), self.assertRaisesRegex(ValueError, "JSON 对象"):
                self.app.update_desktop_settings({"exm_options": None}, local=True)
        self.assertEqual(self.read_exm(release), before)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")

    def test_exm_options_requires_config_and_validates_before_registry(self):
        release = self.make_exm(config_text=None)
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            with self.assertRaisesRegex(ValueError, "Ex_M 配置文件"):
                self.app.update_desktop_settings({"exm_options": {"fpsvalue": 144}}, local=True)
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")

    def test_combined_game_path_and_exm_options_share_one_write(self):
        release = self.make_exm("fpsvalue=120\ngamepath=E:\\Old.exe\n# 注释\n")
        exe = self.make_exe()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            result = self.app.update_desktop_settings(
                {"game_path": str(exe), "exm_options": {"fpsvalue": 240, "hideuid": 1}}, local=True
            )
        self.assertEqual(result["exm_options"], {"fpsvalue": 240, "ndither": None, "hideuid": 1})
        self.assertEqual(
            self.read_exm(release),
            f"fpsvalue=240\ngamepath={exe}\n# 注释\nhideuid=1\n",
        )

    def test_non_local_is_forbidden_without_side_effects(self):
        release = self.make_exm(EXM_CONFIG_WITH_PATH)
        exe = self.make_exe()
        with patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(release)}):
            for payload in (
                {"close_behavior": "exit"},
                {"game_path": str(exe)},
                {"autostart": True},
                {"exm_options": {"fpsvalue": 144}},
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

    def test_launch_uses_loader_cwd_and_hidden_capture_flags(self):
        self._set_game_path(str(self.exe))
        popen = self._mock_popen()
        result = self.app.launch_game(local=True)
        self.assertEqual(result, {"ok": True, "started": True, "backend": "exh", "message": "正在启动原神…"})
        popen.assert_called_once()
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(self.release.resolve() / "loader.release.exe")])
        self.assertEqual(kwargs["cwd"], str(self.release.resolve()))
        self.assertIs(kwargs["close_fds"], True)
        self.assertIs(kwargs["stderr"], subprocess.STDOUT)
        self.assertTrue(str(getattr(kwargs["stdout"], "name", "")).endswith("launch.log"))
        self.assertTrue(kwargs["stdout"].closed)
        if os.name == "nt":
            self.assertEqual(
                kwargs["creationflags"],
                subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        # 不等待、不传参数、不把游戏路径当参数
        self.assertNotIn("wait", kwargs)
        self.assertTrue(any("已启动原神" in line for line in self.app.logs))
        info = self.app.launch_info_status()["launch"]
        self.assertEqual((info["backend"], info["state"]), ("exh", "running"))
        self.assertTrue(any(str(self.exe) in line for line in info["lines"]))
        self.assertTrue(any("加载中..." in line for line in info["lines"]))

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
        self.assertEqual(self.app.launch_info_status()["launch"]["state"], "idle")

    def test_launch_non_local_is_forbidden_before_popen(self):
        self._set_game_path(str(self.exe))
        popen = self._mock_popen()
        with self.assertRaisesRegex(PermissionError, "仅允许本机操作"):
            self.app.launch_game(local=False)
        popen.assert_not_called()


# ---------------------------------------------------------------------------
# HTTP 路由 + 本机回环访问控制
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
        self.assertIs(body["game_path_valid"], False)
        self.assertTrue(body["exm_available"])
        self.assertTrue(body["exm_config_available"])
        self.assertEqual(body["exm_options"], {"fpsvalue": 120, "ndither": 1, "hideuid": None})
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
        status, body = self.request(
            "/api/desktop/settings", {"exm_options": {"fpsvalue": 165, "ndither": 0, "hideuid": 1}}
        )
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(body["exm_options"], {"fpsvalue": 165, "ndither": 0, "hideuid": 1})
        self.assertIn("fpsvalue=165\n", self.read_exm(self.release))
        status, body = self.request("/api/desktop/settings", {"exm_options": {"fpsvalue": 0}})
        self.assertEqual((status, body["ok"]), (400, False))
        self.assertIn("帧率上限", body["error"])

    def test_post_launch_route_mocked(self):
        self.request("/api/desktop/settings", {"game_path": str(self.exe)})
        popen = MagicMock(return_value=MagicMock(pid=777))
        with patch.object(web_mod.subprocess, "Popen", popen):
            status, body = self.request("/api/desktop/launch-game", {})
        self.assertEqual((status, body), (200, {"ok": True, "started": True, "backend": "exh", "message": "正在启动原神…"}))
        popen.assert_called_once()

    def test_desktop_info_only_reachable_from_loopback(self):
        status, info = self.request("/api/desktop/info")
        self.assertEqual((status, info["local"]), (200, True))
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            status, info = self.request("/api/desktop/info")
        self.assertEqual((status, info), (403, {"ok": False, "error": "仅允许本机访问"}))
        # 非回环响应只有统一的错误体，不再泄露桌面信息 / Ex_M 选项
        for key in ("local", "game_path", "exm_options", "exm_config_available", "exm_available"):
            self.assertNotIn(key, info)

    def test_non_local_requests_are_403(self):
        """所有路由（含静态资源与旧 auth 路径）对非回环客户端统一 403，且无副作用。"""
        routes = [
            # GET：静态资源 + 本地 API + 已删除的 auth 路径
            ("GET", "/", None),
            ("GET", "/index.html", None),
            ("GET", "/app.js", None),
            ("GET", "/app.css", None),
            ("GET", "/api/config", None),
            ("GET", "/api/status", None),
            ("GET", "/api/daily-note", None),
            ("GET", "/api/account/points?uid=100000001", None),
            ("GET", "/api/account/avatars?uids=100000001", None),
            ("GET", "/api/shop/goods?game=genshin", None),
            ("GET", "/api/shop/good-detail?goods_id=1", None),
            ("GET", "/api/shop/account-meta?account_index=0&game_biz=hk4e_cn", None),
            ("GET", "/api/shop/device-fp", None),
            ("GET", "/api/device", None),
            ("GET", "/api/desktop/info", None),
            ("GET", "/api/desktop/game-status", None),
            ("GET", "/api/desktop/launch-info", None),
            ("GET", "/api/official/feed", None),
            ("GET", "/api/official/media/0123456789abcdef", None),
            ("GET", "/api/update/status", None),
            ("GET", "/api/update/install-status", None),
            ("GET", "/api/auth/status", None),
            # POST：配置 / 桌面写操作 / 任务 / 登录 / 兑换 / 旧 auth 路径
            ("POST", "/api/config", {}),
            ("POST", "/api/desktop/settings", {"close_behavior": "exit"}),
            ("POST", "/api/desktop/settings", {"game_path": str(self.exe)}),
            ("POST", "/api/desktop/settings", {"exm_options": {"fpsvalue": 144, "hideuid": 1}}),
            ("POST", "/api/desktop/launch-game", {}),
            ("POST", "/api/official/settings", {"enabled": False, "background": "bg-2"}),
            ("POST", "/api/official/refresh", {}),
            ("POST", "/api/official/cache/clear", {}),
            ("POST", "/api/run", {}),
            ("POST", "/api/update/check", {}),
            ("POST", "/api/update/apply", {}),
            ("POST", "/api/update/install", {}),
            ("POST", "/api/update/install/cancel", {}),
            ("POST", "/api/daily-note/verification/start", {"account": "测试账号A"}),
            ("POST", "/api/daily-note/verification/complete", {"id": "x"}),
            ("POST", "/api/task-verification/complete", {"id": "x"}),
            ("POST", "/api/task-verification/cancel", {"id": "x"}),
            ("POST", "/api/device/import", {"text": ""}),
            ("POST", "/api/device/fp", {}),
            ("POST", "/api/device/reset", {"model": ""}),
            ("POST", "/api/login/start", {}),
            ("POST", "/api/login/captcha/send", {}),
            ("POST", "/api/login/captcha/verify", {}),
            ("POST", "/api/login/refresh", {}),
            ("POST", "/api/login/cancel", {}),
            ("POST", "/api/shop/exchange", {}),
            ("POST", "/api/auth/login", {"password": "whatever"}),
            ("POST", "/api/auth/setup", {"password": "whatever"}),
        ]
        with contextlib.ExitStack() as stack:
            # 安全网：万一回环校验失效，也避免真的启动游戏 / 访问网络 / 写配置。
            stack.enter_context(patch.object(web_mod.Handler, "_client_is_local", return_value=False))
            popen = stack.enter_context(patch.object(web_mod.subprocess, "Popen"))
            check_update = stack.enter_context(patch.object(self.app, "check_update"))
            run_now = stack.enter_context(patch.object(self.app.scheduler, "run_now", return_value=False))
            query_notes = stack.enter_context(patch.object(web_mod, "query_daily_notes"))
            stack.enter_context(patch.object(web_mod, "ApiClient"))
            stack.enter_context(patch.object(desktoplib, "detect_game_processes", return_value=[]))
            stack.enter_context(patch.object(self.app, "update_apply", return_value={}))
            stack.enter_context(patch.object(self.app, "start_update_install", return_value={"ok": True}))
            stack.enter_context(patch.object(self.app, "cancel_update_install", return_value={"ok": True}))
            stack.enter_context(patch.object(self.app, "start_login"))
            stack.enter_context(patch.object(self.app, "send_login_captcha", return_value={}))
            stack.enter_context(patch.object(self.app, "complete_login_captcha", return_value={}))
            stack.enter_context(patch.object(self.app, "refresh_login_qr"))
            stack.enter_context(patch.object(self.app, "cancel_login"))
            # 官方内容路由若本机校验失效，也不允许真的联网 / 清缓存
            stack.enter_context(patch.object(self.app.official, "feed", return_value={}))
            stack.enter_context(patch.object(self.app.official, "get_media", return_value=None))
            stack.enter_context(patch.object(self.app.official, "clear_cache"))
            for method, path, body in routes:
                with self.subTest(method=method, path=path, body=body):
                    status, payload = self.request(path, body, method=method)
                    self.assertEqual((status, payload), (403, {"ok": False, "error": "仅允许本机访问"}))
        popen.assert_not_called()
        check_update.assert_not_called()
        run_now.assert_not_called()
        query_notes.assert_not_called()
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")
        self.assertEqual(self.persisted()["game_path"], "")
        self.assertEqual(self.read_exm(self.release), EXM_CONFIG_WITH_PATH)
        self.assertEqual(self.app._note_verifications, {})
        self.assertEqual(self.app._note_challenges, {})
        self.assertIsNone(self.app.task_verification.pending_snapshot())
        self.assertNotIn("web", load_config(self.config_path))

    def test_non_local_post_with_json_body_is_403(self):
        """非回环 POST 带 JSON 请求体也必须稳定读到 403（拒绝前有界排空请求体，避免 RST）。"""
        payload = {
            "close_behavior": "exit",
            "game_path": str(self.exe),
            "exm_options": {"fpsvalue": 144, "hideuid": 1},
            "padding": "x" * 65536,
        }
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False), patch.object(
            web_mod.subprocess, "Popen"
        ) as popen:
            status, body = self.request("/api/desktop/settings", payload)
        self.assertEqual((status, body), (403, {"ok": False, "error": "仅允许本机访问"}))
        popen.assert_not_called()
        self.assertEqual(self.persisted()["close_behavior"], "minimize_to_taskbar")
        self.assertEqual(self.persisted()["game_path"], "")
        self.assertEqual(self.read_exm(self.release), EXM_CONFIG_WITH_PATH)

    def test_desktop_routes_require_post(self):
        status, body = self.request("/api/desktop/settings")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])
        status, body = self.request("/api/desktop/info", {})
        self.assertEqual((status, body), (404, {"ok": False, "error": "接口不存在"}))


class LocalOnlyAccessTests(_AppCase):
    """12242：独立浏览器 Web 控制台已移除——只允许回环访问，不再有密码/登录/会话。"""

    AUTH_ATTRS = (
        "need_auth",
        "password_is_set",
        "auth_setup",
        "auth_login",
        "auth_status",
        "_sessions",
        "_is_authenticated",
        "_ensure_password_hashed",
    )
    REMOVED_MODULE_NAMES = (
        "AUTH_COOKIE",
        "hash_password",
        "is_hashed_password",
        "check_password",
        "is_external_host",
        "web_console_url",
        "WebConsoleHTTPServer",
    )

    def test_password_auth_surface_is_fully_removed(self):
        for name in self.AUTH_ATTRS:
            self.assertFalse(hasattr(self.app, name), f"WebApp 实例不应再有 {name}")
            self.assertFalse(hasattr(WebApp, name), f"WebApp 类不应再有 {name}")
        for name in self.REMOVED_MODULE_NAMES:
            self.assertFalse(hasattr(web_mod, name), f"web 模块不应再有 {name}")
        self.assertTrue(hasattr(web_mod, "local_app_url"))
        self.assertTrue(hasattr(web_mod, "LocalHTTPServer"))

    def test_loopback_requests_need_no_login_and_auth_routes_return_404(self):
        self.start_server()
        for path, body in (
            ("/api/auth/setup", {"password": "qa-fictional-password-123"}),
            ("/api/auth/login", {"password": "qa-fictional-password-123"}),
        ):
            status, payload, headers = self._request(path, body)
            self.assertEqual((status, payload), (404, {"ok": False, "error": "接口不存在"}), path)
            self.assertIsNone(headers.get("Set-Cookie"), path)
        status, payload, headers = self._request("/api/auth/status")
        self.assertEqual((status, payload["ok"]), (404, False))
        self.assertNotIn("need_auth", payload)
        self.assertNotIn("password_set", payload)
        self.assertIsNone(headers.get("Set-Cookie"))
        # 本地回环直连即可读写；响应不再下发任何 Cookie，配置里也没有 web 段
        status, config, headers = self._request("/api/config")
        self.assertEqual((status, config["desktop"]["close_behavior"]), (200, "minimize_to_taskbar"))
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertNotIn("web", config)
        status, info, headers = self._request("/api/desktop/info")
        self.assertEqual((status, info["local"]), (200, True))
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertNotIn("web", load_config(self.config_path))

    def test_loopback_hosts_accepted_and_non_loopback_hosts_rejected_by_webapp(self):
        for host in ("127.0.0.1", "127.0.0.2", "localhost", "::1"):
            with self.subTest(host=host):
                self.assertEqual(WebApp(self.config_path, host=host, port=0).host, host)
        for host in ("0.0.0.0", "192.168.1.10", "10.0.0.5", "::", "example.com"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
                WebApp(self.config_path, host=host, port=0)

    def test_create_server_rejects_non_loopback_hosts(self):
        for host in ("0.0.0.0", "192.168.1.10", "::", "example.com"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
                web_mod.create_server(host, 0)

    def test_create_server_loopback_returns_local_http_server(self):
        server, port = web_mod.create_server("127.0.0.1", 0)
        self.addCleanup(server.server_close)
        self.assertIsInstance(server, web_mod.LocalHTTPServer)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        # port=0 时必须返回系统实际分配的端口，而不是候选值 0
        self.assertGreater(port, 0)
        self.assertEqual(port, server.server_address[1])

    def test_legacy_web_config_section_is_dropped(self):
        self.config_path.write_text(
            "web:\n"
            "  host: 0.0.0.0\n"
            "  port: 5890\n"
            "  password: qa-fictional-password-123\n",
            encoding="utf-8",
        )
        app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.assertNotIn("web", app.config)
        self.assertNotIn("web", load_config(self.config_path))
        # 旧的 web.host 不再能打开外网监听
        with self.assertRaisesRegex(ValueError, "仅支持本机回环监听"):
            WebApp(self.config_path, host="0.0.0.0", port=0)

    def test_local_app_url_targets_loopback_display_host(self):
        self.assertEqual(web_mod.local_app_url("127.0.0.1", 5890), "http://127.0.0.1:5890")
        self.assertEqual(web_mod.local_app_url("localhost", 5891), "http://localhost:5891")
        self.assertEqual(web_mod.local_app_url("::1", 5890), "http://[::1]:5890")
        self.assertEqual(web_mod.local_app_url("0.0.0.0", 5890), "http://127.0.0.1:5890")


class WebConfigRemovedTests(unittest.TestCase):
    """12242：DEFAULT_CONFIG 不再含 web，旧配置的 web 段会被 normalize 丢弃。"""

    def test_default_config_has_no_web_section(self):
        self.assertNotIn("web", DEFAULT_CONFIG)

    def test_normalize_config_drops_legacy_web_section(self):
        config = fresh_config()
        config["web"] = {"host": "0.0.0.0", "port": 5890, "password": "old"}
        normalize_config(config)
        self.assertNotIn("web", config)


if __name__ == "__main__":
    unittest.main(verbosity=2)
