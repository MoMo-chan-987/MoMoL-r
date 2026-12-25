# -*- coding: utf-8 -*-
"""安装版一键更新：URL 校验、SHA256、下载/校验、状态机、辅助脚本。"""

from __future__ import annotations

import hashlib
import pathlib
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from momolauncher.service import update_installer as ui
from momolauncher.service.update_installer import (
    UpdateInstallBusy,
    UpdateInstallError,
    UpdateInstallNotCancellable,
    UpdateInstaller,
    build_update_helper_script,
    installer_filename_from_url,
    parse_sha256sums,
    validate_github_release_url,
    wait_for_update_installer,
)

HASH_A = "a" * 64
GOOD_DL = "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12243/MoMoLauncher-Setup-12243.exe"
GOOD_SUM = "https://github.com/MoMo-chan-987/MoMoL-r/releases/download/v12243/SHA256SUMS.txt"


def fake_check(**overrides):
    data = {
        "has_update": True,
        "current": "12242",
        "latest": "12243",
        "download_url": GOOD_DL,
        "checksum_url": GOOD_SUM,
    }
    data.update(overrides)
    return data


class FakeResponse:
    def __init__(self, body: bytes, url: str = GOOD_DL, total: int | None = None, chunk: int = 64 * 1024):
        self._body = body
        self.url = url
        self.headers = {"content-length": str(len(body) if total is None else total)}
        self._chunk = chunk
        self.status_code = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_bytes(self, size=None):
        step = size or self._chunk
        for i in range(0, len(self._body), step):
            yield self._body[i : i + step]


class BlockingDownloadResponse(FakeResponse):
    """模拟连接仍在读取：取消时应由 close() 唤醒阻塞的读取。"""

    def __init__(self, body: bytes, **kwargs):
        super().__init__(body, **kwargs)
        self.closed = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False

    def close(self):
        self.closed.set()

    def iter_bytes(self, size=None):
        yield self._body[: min(len(self._body), 64 * 1024)]
        if not self.closed.wait(timeout=5):
            raise AssertionError("test stream was not closed")
        raise RuntimeError("response closed")


class ShaAndUrlTests(unittest.TestCase):
    def test_parse_sha256sums_and_errors(self):
        text = f"{HASH_A}  MoMoLauncher-Setup-12243.exe\n{'b' * 64} *SHA256SUMS.txt\n"
        self.assertEqual(parse_sha256sums(text, "MoMoLauncher-Setup-12243.exe"), HASH_A)
        for bad, filename in ((text, "MoMoLauncher-Setup-12244.exe"), ("", "x.exe"), ("garbage\n", "x.exe")):
            with self.assertRaises(UpdateInstallError):
                parse_sha256sums(bad, filename)

    def test_only_trusted_github_https_urls(self):
        for url in (GOOD_DL, GOOD_SUM, "https://objects.githubusercontent.com/a.exe", "https://release-assets.githubusercontent.com/b.exe"):
            self.assertTrue(validate_github_release_url(url))
        for url in (
            "http://github.com/a.exe",
            "https://github.com.evil.example/a.exe",
            "https://evil.example/github.com/a.exe",
            "https://user:pass@github.com/a.exe",
            "https://github.com:8443/a.exe",
            "file:///C:/a.exe",
            "https://github.com/a.exe\nhttps://evil.example",
            "",
        ):
            with self.subTest(url=url), self.assertRaises(UpdateInstallError):
                validate_github_release_url(url)

    def test_installer_filename(self):
        self.assertEqual(installer_filename_from_url(GOOD_DL), "MoMoLauncher-Setup-12243.exe")
        for url in (
            "https://github.com/x/y/releases/download/v1/SHA256SUMS.txt",
            "https://github.com/x/y/releases/download/v1/..%2Fevil.exe",
            GOOD_DL + "?x=1",  # 查询参数不影响文件名
        ):
            if url == GOOD_DL + "?x=1":
                self.assertEqual(installer_filename_from_url(url), "MoMoLauncher-Setup-12243.exe")
                continue
            with self.subTest(url=url), self.assertRaises(UpdateInstallError):
                installer_filename_from_url(url)


class HelperScriptTests(unittest.TestCase):
    def test_script_runs_silent_install_to_same_dir_and_restarts(self):
        script = build_update_helper_script(
            pathlib.Path(r"C:\Temp\MoMoLauncher-update-x\MoMoLauncher-Setup-12243.exe"),
            pathlib.Path(r"D:\Softwares\MoMo's Launcher"),
            pathlib.Path(r"D:\Softwares\MoMo's Launcher\MoMoLauncher.exe"),
            pathlib.Path(r"C:\Temp\MoMoLauncher-update-x\install.log"),
        )
        for needle in (
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/DIR=\"' + $installDir + '\"",
            "System.Diagnostics.ProcessStartInfo",
            "UseShellExecute = $false",
            "CreateNoWindow = $true",
            "$proc.WaitForExit(300000)",
            "$proc.ExitCode",
            "Start-Process -FilePath $exe",
            "Start-Sleep -Milliseconds 2000",
            "自动更新失败",
            "MoMo''s Launcher",
        ):
            self.assertIn(needle, script, needle)


class UpdateInstallerStartTests(unittest.TestCase):
    def _installer(self, tmp: pathlib.Path, **kwargs) -> UpdateInstaller:
        exe = tmp / "MoMoLauncher.exe"
        exe.write_bytes(b"MZ fake")
        return UpdateInstaller(
            exe_path=exe,
            app_dir=tmp,
            installed=kwargs.pop("installed", True),
            log=lambda m: None,
            work_root=tmp / "update-work",
            **kwargs,
        )

    def test_unsupported_source_mode_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst = self._installer(pathlib.Path(tmp), installed=False)
            self.assertFalse(inst.supported)
            with self.assertRaises(UpdateInstallError) as ctx:
                inst.start(fake_check())
            self.assertIn("只有安装版", str(ctx.exception))
            self.assertEqual(inst.status()["status"], "idle")

    def test_validation_rejects_missing_checksum_no_update_and_untrusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst = self._installer(pathlib.Path(tmp))
            cases = [
                (fake_check(checksum_url=""), "SHA256SUMS.txt"),
                (fake_check(has_update=False), "没有可安装的新版本"),
                (fake_check(current="12243"), "最新版本"),
                (fake_check(download_url="https://evil.example/MoMoLauncher-Setup-12243.exe"), "信任域名"),
                (fake_check(download_url="https://github.com/x/y/Setup.exe"), "文件名"),
            ]
            for check, expected in cases:
                with self.subTest(expected=expected), self.assertRaises(UpdateInstallError) as ctx:
                    inst.start(check)
                self.assertIn(expected, str(ctx.exception), str(ctx.exception))
            self.assertEqual(inst.status()["status"], "idle")

    def test_successful_state_machine_calls_helper_then_quit(self):
        calls: list[str] = []
        workdirs: list[pathlib.Path] = []

        class Fake(UpdateInstaller):
            def _download_and_verify(self, check, workdir):
                calls.append("download")
                target = workdir / check["filename"]
                target.write_bytes(b"MZ" + b"x" * 2048)
                return target

            def _launch_helper(self, installer, workdir):
                calls.append("helper")
                workdirs.append(workdir)

            def _request_quit(self):
                calls.append("quit")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = root / "MoMoLauncher.exe"
            exe.write_bytes(b"MZ fake")
            inst = Fake(exe_path=exe, app_dir=root, installed=True, log=lambda m: None, work_root=root / "update-work")
            started = inst.start(fake_check())
            self.assertEqual(started["status"], "downloading")
            self.assertEqual(started["latest"], "12243")
            final = wait_for_update_installer(inst)
            self.assertEqual(final["status"], "restarting")
            self.assertEqual(final["progress"], 100)
            self.assertEqual(final["error"], "")
            self.assertEqual(calls, ["download", "helper", "quit"])
            for workdir in workdirs:
                shutil.rmtree(workdir, ignore_errors=True)

    def test_busy_while_running_and_failure_allows_retry(self):
        import threading

        gate = threading.Event()
        state = {"fail": True}
        workdirs: list[pathlib.Path] = []

        class Fake(UpdateInstaller):
            def _download_and_verify(self, check, workdir):
                gate.wait(timeout=5)
                if state["fail"]:
                    raise UpdateInstallError("更新包 SHA-256 校验失败")
                target = workdir / check["filename"]
                target.write_bytes(b"MZ" + b"x" * 2048)
                return target

            def _launch_helper(self, installer, workdir):
                workdirs.append(workdir)

            def _request_quit(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = root / "MoMoLauncher.exe"
            exe.write_bytes(b"MZ fake")
            inst = Fake(exe_path=exe, app_dir=root, installed=True, log=lambda m: None, work_root=root / "update-work")
            inst.start(fake_check())
            with self.assertRaises(UpdateInstallBusy):
                inst.start(fake_check())
            gate.set()
            final = wait_for_update_installer(inst)
            self.assertEqual(final["status"], "error")
            self.assertIn("SHA-256", final["error"])
            state["fail"] = False
            inst.start(fake_check(current="12242", latest="12243"))
            final = wait_for_update_installer(inst)
            self.assertEqual(final["status"], "restarting")
            for workdir in workdirs:
                shutil.rmtree(workdir, ignore_errors=True)

    def test_launch_helper_spawns_powershell_with_generated_script(self):
        captured = {}

        def fake_popen(args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return object()

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = root / "MoMoLauncher.exe"
            exe.write_bytes(b"MZ fake")
            inst = UpdateInstaller(exe_path=exe, app_dir=root, installed=True, log=lambda m: None, popen=fake_popen)
            workdir = root / "work"
            workdir.mkdir()
            installer = workdir / "MoMoLauncher-Setup-12243.exe"
            installer.write_bytes(b"MZ")
            inst._launch_helper(installer, workdir)
            self.assertIn("-File", captured["args"])
            script_path = pathlib.Path(captured["args"][captured["args"].index("-File") + 1])
            self.assertTrue(script_path.is_file())
            text = script_path.read_text(encoding="utf-8-sig")
            self.assertIn("/VERYSILENT", text)
            self.assertIn(str(root), text)
            self.assertEqual(captured["kwargs"]["stdin"], __import__("subprocess").DEVNULL)


class UpdateInstallerCancelTests(unittest.TestCase):
    def _installer(self, root: pathlib.Path, calls: list[str] | None = None) -> UpdateInstaller:
        exe = root / "MoMoLauncher.exe"
        exe.write_bytes(b"MZ fake")
        calls = calls if calls is not None else []

        def fake_popen(*args, **kwargs):
            calls.append("popen")
            return object()

        return UpdateInstaller(
            exe_path=exe,
            app_dir=root,
            installed=True,
            log=lambda message: calls.append(("log", message)),
            popen=fake_popen,
            quit_callback=lambda: calls.append("quit"),
            work_root=root / "update-work",
        )

    def test_cancel_during_download_closes_stream_cleans_temp_and_allows_retry(self):
        payload = b"MZ" + b"x" * (1024 * 1024 + 100)
        digest = hashlib.sha256(payload).hexdigest()
        sums = f"{digest}  MoMoLauncher-Setup-12243.exe\n".encode()
        blocking_used = threading.Event()
        calls: list = []

        def stream(method, url, **kwargs):
            if url == GOOD_SUM:
                return FakeResponse(sums, url=GOOD_SUM)
            if not blocking_used.is_set():
                blocking_used.set()
                return BlockingDownloadResponse(payload, url=GOOD_DL)
            return FakeResponse(payload, url=GOOD_DL)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            inst = self._installer(root, calls)
            with patch.object(ui.httpx, "stream", side_effect=stream):
                inst.start(fake_check())
                deadline = time.monotonic() + 5
                snapshot = inst.status()
                while time.monotonic() < deadline and snapshot["progress"] == 0:
                    time.sleep(0.01)
                    snapshot = inst.status()
                self.assertGreater(snapshot["progress"], 0, snapshot)

                cancel_state = inst.cancel()
                self.assertIn(cancel_state["status"], {"cancelling", "cancelled"})
                self.assertEqual(cancel_state["error"], "")
                final = wait_for_update_installer(inst, timeout=5)
                self.assertEqual(final["status"], "cancelled")
                self.assertEqual(final["message"], "已取消下载更新包")
                self.assertEqual(final["error"], "")
                self.assertFalse(inst.is_busy())
                self.assertEqual([call for call in calls if call in {"popen", "quit"}], [])
                self.assertEqual(list((root / "update-work").iterdir()), [])

                # 取消是终态但不是错误：重复取消幂等，且可以重新开始下载。
                self.assertEqual(inst.cancel()["status"], "cancelled")
                self.assertEqual(inst.start(fake_check())["status"], "downloading")
                final = wait_for_update_installer(inst, timeout=10)
                self.assertEqual(final["status"], "restarting")
                self.assertIn("popen", calls)
                self.assertIn("quit", calls)

    def test_cancel_is_rejected_after_download_phase_or_when_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst = self._installer(pathlib.Path(tmp))
            with self.assertRaises(UpdateInstallNotCancellable) as ctx:
                inst.cancel()
            self.assertIn("没有正在下载", str(ctx.exception))
            for status in ("verifying", "installing", "restarting", "error"):
                with self.subTest(status=status):
                    inst._state.update({"status": status, "message": "test"})
                    with self.assertRaises(UpdateInstallNotCancellable) as ctx:
                        inst.cancel()
                    expected = "已下载完成" if status in {"verifying", "installing", "restarting"} else "没有正在下载"
                    self.assertIn(expected, str(ctx.exception))
                    self.assertEqual(inst.status()["status"], status)

    def test_cancel_after_download_phase_keeps_install_running(self):
        gate = threading.Event()
        entered = threading.Event()
        calls: list = []

        class GatedInstaller(UpdateInstaller):
            def _download_and_verify(self, check, workdir):
                entered.set()
                self._advance_downloading("verifying", message="正在校验更新包 SHA-256…")
                gate.wait(timeout=5)
                target = workdir / check["filename"]
                target.write_bytes(b"MZ" + b"x" * 2048)
                return target

            def _launch_helper(self, installer, workdir):
                calls.append("helper")

            def _request_quit(self):
                calls.append("quit")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = root / "MoMoLauncher.exe"
            exe.write_bytes(b"MZ fake")
            inst = GatedInstaller(
                exe_path=exe,
                app_dir=root,
                installed=True,
                log=lambda message: None,
                work_root=root / "update-work",
            )
            inst.start(fake_check())
            self.assertTrue(entered.wait(timeout=5))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and inst.status()["status"] != "verifying":
                time.sleep(0.01)
            self.assertEqual(inst.status()["status"], "verifying")
            with self.assertRaises(UpdateInstallNotCancellable):
                inst.cancel()  # 已进入校验：取消请求被拒绝，不打断后续安装。
            gate.set()
            final = wait_for_update_installer(inst, timeout=5)
            self.assertEqual(final["status"], "restarting")
            self.assertEqual(calls, ["helper", "quit"])


class DownloadAndVerifyTests(unittest.TestCase):
    def _installer(self, root: pathlib.Path) -> UpdateInstaller:
        exe = root / "MoMoLauncher.exe"
        exe.write_bytes(b"MZ fake")
        return UpdateInstaller(exe_path=exe, app_dir=root, installed=True, log=lambda m: None)

    def test_download_stream_progress_and_verify(self):
        payload = b"MZ" + b"x" * (1024 * 1024 + 100)
        digest = hashlib.sha256(payload).hexdigest()
        sums = f"{digest}  MoMoLauncher-Setup-12243.exe\n".encode()

        def stream(method, url, **kwargs):
            if url == GOOD_SUM:
                return FakeResponse(sums, url=GOOD_SUM)
            return FakeResponse(payload, url="https://release-assets.githubusercontent.com/release.exe", chunk=128 * 1024)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            inst = self._installer(root)
            with patch.object(ui.httpx, "stream", side_effect=stream):
                target = inst._download_and_verify(fake_check(filename="MoMoLauncher-Setup-12243.exe"), root)
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_size, len(payload))
            self.assertEqual(inst.status()["status"], "verifying")  # worker 会继续推进状态

    def test_hash_mismatch_is_rejected_and_file_not_installed(self):
        payload = b"MZ" + b"x" * (1024 * 1024 + 100)
        wrong = f"{'0' * 64}  MoMoLauncher-Setup-12243.exe\n".encode()

        def stream(method, url, **kwargs):
            if url == GOOD_SUM:
                return FakeResponse(wrong, url=GOOD_SUM)
            return FakeResponse(payload)

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            inst = self._installer(root)
            with patch.object(ui.httpx, "stream", side_effect=stream):
                with self.assertRaises(UpdateInstallError) as ctx:
                    inst._download_and_verify(fake_check(filename="MoMoLauncher-Setup-12243.exe"), root)
            self.assertIn("SHA-256", str(ctx.exception))
            self.assertEqual(inst.status()["status"], "verifying")

    def test_untrusted_final_redirect_is_rejected(self):
        payload = b"MZ" + b"x" * (1024 * 1024 + 100)
        digest = hashlib.sha256(payload).hexdigest()
        sums = f"{digest}  MoMoLauncher-Setup-12243.exe\n".encode()

        def stream(method, url, **kwargs):
            if url == GOOD_SUM:
                return FakeResponse(sums, url=GOOD_SUM)
            return FakeResponse(payload, url="https://evil.example/redirected.exe")

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            inst = self._installer(root)
            with patch.object(ui.httpx, "stream", side_effect=stream):
                with self.assertRaises(UpdateInstallError) as ctx:
                    inst._download_and_verify(fake_check(filename="MoMoLauncher-Setup-12243.exe"), root)
            self.assertIn("信任域名", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
