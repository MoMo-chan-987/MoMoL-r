# -*- coding: utf-8 -*-
"""安装版一键更新：下载 Release 安装包 → 校验 SHA-256 → 静默安装 → 自动重启。

安全边界（不可放宽）：
- 只支持已安装的冻结版（exe 目录存在 unins000.exe）；源码 / 非安装版不提供；
- 只接受 GitHub Release 的下载 / 校验地址（https + 固定主机白名单）；
- 必须下载同名 ``SHA256SUMS.txt`` 并校验安装包哈希后才允许执行；
- 只调用 PowerShell 运行本模块生成的固定辅助脚本，安装目录固定为当前 exe 目录；
- 更新状态和错误只含版本/进度/提示，不含账号数据或凭证。

一键更新不会上传任何数据：只会 GET 安装包与校验文件，然后在用户点击后启动安装程序。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import unquote, urlparse

import httpx

TRUSTED_UPDATE_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
}
MAX_INSTALLER_BYTES = 300 * 1024 * 1024
MAX_CHECKSUM_BYTES = 256 * 1024
_CHUNK_SIZE = 256 * 1024
_ACTIVE_STATUSES = {"downloading", "cancelling", "verifying", "installing", "restarting"}


class UpdateInstallError(RuntimeError):
    """一键更新失败；消息可直接展示给用户。"""


class UpdateInstallBusy(UpdateInstallError):
    """已有更新流程正在进行。"""


class UpdateInstallNotCancellable(UpdateInstallError):
    """当前不在可取消的下载阶段。"""


class _UpdateCancelled(Exception):
    """后台下载收到取消请求；只用于线程内部流转。"""


def default_installer() -> "UpdateInstaller":
    return UpdateInstaller()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _make_update_tempdir() -> Path:
    """创建仅含安装包/校验文件的临时更新目录（不写账号数据）。"""
    return Path(tempfile.mkdtemp(prefix="MoMoLauncher-update-"))


def parse_sha256sums(text: str, filename: str) -> str:
    """从 ``SHA256SUMS.txt`` 里取指定安装包的 SHA-256；找不到/格式异常抛错。"""
    wanted = str(filename or "").strip()
    if not wanted:
        raise UpdateInstallError("无法确定安装包文件名")
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not match:
            continue
        digest, name = match.group(1).lower(), match.group(2).strip()
        if name == wanted:
            return digest
    raise UpdateInstallError("校验文件 SHA256SUMS.txt 中没有找到当前安装包的校验值")


def validate_github_release_url(url: str, *, purpose: str = "更新") -> str:
    """只允许 GitHub Release 资产使用的 https 地址。"""
    raw = str(url or "").strip()
    if not raw or any(char.isspace() or ord(char) < 32 for char in raw):
        raise UpdateInstallError(f"{purpose}下载地址无效")
    try:
        parsed = urlparse(raw)
    except ValueError as exc:
        raise UpdateInstallError(f"{purpose}下载地址无效") from exc
    if parsed.scheme != "https" or not parsed.hostname:
        raise UpdateInstallError(f"{purpose}下载地址必须是 https")
    if parsed.hostname.lower() not in TRUSTED_UPDATE_HOSTS:
        raise UpdateInstallError(f"{purpose}下载地址不在 GitHub 信任域名内")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise UpdateInstallError(f"{purpose}下载地址格式不受信任")
    return parsed.geturl()


def installer_filename_from_url(url: str) -> str:
    name = unquote(Path(urlparse(str(url or "")).path).name).strip()
    if not name.lower().endswith(".exe"):
        raise UpdateInstallError("Release 下载地址不是 .exe 安装包")
    if not re.match(r"^[A-Za-z0-9._+\- ]+\.exe$", name, re.I):
        raise UpdateInstallError("安装包文件名含有不受信任的字符")
    return name


def _ps_single_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_update_helper_script(installer_path: Path, install_dir: Path, exe_path: Path, log_path: Path) -> str:
    """生成断开的更新辅助脚本：等主程序退出 → 静默安装到原目录 → 重启；失败弹窗并尽量重启旧版。"""

    installer = _ps_single_quote(str(installer_path))
    install_dir_q = _ps_single_quote(str(install_dir))
    exe_q = _ps_single_quote(str(exe_path))
    log_q = _ps_single_quote(str(log_path))
    return f"""# MoMoLauncher 一键更新辅助脚本（由应用生成，固定内容）
$ErrorActionPreference = 'Stop'
$installer = {installer}
$installDir = {install_dir_q}
$exe = {exe_q}
$log = {log_q}
Start-Sleep -Milliseconds 2000
try {{
    if (-not (Test-Path -LiteralPath $installer)) {{ throw '找不到已下载的更新安装包' }}
    $argLine = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="' + $installDir + '" /LOG="' + $log + '"'
    # 直接 CreateProcess 启动安装器（UseShellExecute=false），避免 Attachment Manager 对未签名
    # 安装包弹出“打开文件 - 安全警告”而卡住一键更新；不经过 ShellExecute，也不会触发 UAC。
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $installer
    $psi.Arguments = $argLine
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    if (-not $proc.WaitForExit(300000)) {{
        try {{ $proc.Kill() }} catch {{}}
        throw '安装程序等待超时（5 分钟）'
    }}
    if ($proc.ExitCode -ne 0) {{ throw ('安装程序退出码 ' + $proc.ExitCode) }}
    if (-not (Test-Path -LiteralPath $exe)) {{ throw '更新完成后未找到程序文件' }}
    Start-Process -FilePath $exe
    Start-Sleep -Milliseconds 900
    Remove-Item -LiteralPath (Split-Path -Parent $installer) -Recurse -Force -ErrorAction SilentlyContinue
}} catch {{
    $msg = $_.Exception.Message
    try {{ Add-Content -LiteralPath $log -Value ('UPDATE ERROR: ' + $msg) -Encoding UTF8 }} catch {{}}
    try {{
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show(
            ('MoMoLauncher 自动更新失败：' + "`n" + $msg + "`n`n" + '请前往 GitHub Release 手动下载安装。' + "`n" + '日志：' + $log),
            'MoMoLauncher 更新失败',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    }} catch {{}}
    if (Test-Path -LiteralPath $exe) {{
        try {{ Start-Process -FilePath $exe }} catch {{}}
    }}
}}
"""


class UpdateInstaller:
    """安装版一键更新的状态机与后台工作线程。"""

    def __init__(
        self,
        *,
        exe_path: Path | None = None,
        app_dir: Path | None = None,
        log: Callable[[str], None] | None = None,
        quit_callback: Callable[[], None] | None = None,
        installed: bool | None = None,
        popen: Callable[..., Any] | None = None,
        work_root: Path | None = None,
    ) -> None:
        self.exe_path = Path(exe_path) if exe_path else Path(sys.executable).resolve()
        self.app_dir = Path(app_dir) if app_dir else self.exe_path.parent
        self._log = log or (lambda message: None)
        self._quit_callback = quit_callback
        self._popen = popen or subprocess.Popen
        self._work_root = Path(work_root) if work_root else None
        if installed is None:
            installed = (
                os.name == "nt"
                and bool(getattr(sys, "frozen", False))
                and (self.app_dir / "unins000.exe").is_file()
            )
        self.supported = bool(installed)
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._active_response: Any | None = None
        self._state: dict[str, Any] = self._idle_state()

    @staticmethod
    def _idle_state() -> dict[str, Any]:
        return {
            "status": "idle",
            "latest": "",
            "progress": 0,
            "downloaded": 0,
            "total": 0,
            "message": "",
            "error": "",
        }

    # ---- 对外状态 ---------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def is_busy(self) -> bool:
        with self._lock:
            return self._state.get("status") in _ACTIVE_STATUSES

    def _set_state(self, **changes: Any) -> None:
        with self._lock:
            self._state.update(changes)

    def _log_line(self, message: str) -> None:
        try:
            self._log(str(message))
        except Exception:
            pass

    def _raise_if_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise _UpdateCancelled()

    def _attach_response(self, response: Any) -> None:
        """登记正在读取的响应；取消线程可据此关闭连接、唤醒阻塞的读取。"""
        with self._lock:
            if self._cancel_event.is_set() or self._state.get("status") != "downloading":
                raise _UpdateCancelled()
            self._active_response = response

    def _detach_response(self, response: Any) -> None:
        with self._lock:
            if self._active_response is response:
                self._active_response = None

    def _advance_downloading(self, status: str, **changes: Any) -> None:
        """原子地修改下载阶段状态；取消请求一旦落定，后台线程不得再推进安装。"""
        with self._lock:
            if self._cancel_event.is_set():
                raise _UpdateCancelled()
            self._state.update({"status": status, **changes})

    # ---- 启动 -------------------------------------------------------------
    def start(self, check: Mapping[str, Any]) -> dict[str, Any]:
        """校验 check 数据并后台开始一键更新；立即返回状态快照。

        任何不满足安全条件的情况都在启动线程前直接抛 :class:`UpdateInstallError`。
        """
        with self._lock:
            if self._state.get("status") in _ACTIVE_STATUSES:
                raise UpdateInstallBusy("更新正在进行中，请稍候")
            if not self.supported:
                raise UpdateInstallError("只有安装版支持一键更新；请前往 GitHub Release 下载安装包")
            if not isinstance(check, Mapping) or not check.get("has_update"):
                raise UpdateInstallError("当前没有可安装的新版本，请先点击「检查更新」")
            latest = str(check.get("latest") or "").strip()
            current = str(check.get("current") or "").strip()
            if not latest:
                raise UpdateInstallError("更新信息缺少版本号，请重新检查更新")
            try:
                from ..core import updater as updaterlib

                if updaterlib.parse_version(latest) <= updaterlib.parse_version(current):
                    raise UpdateInstallError("当前已是最新版本，无需更新")
            except UpdateInstallError:
                raise
            except Exception as exc:
                raise UpdateInstallError(f"版本号校验失败：{exc}") from exc

            checksum_url = str(check.get("checksum_url") or "").strip()
            if not checksum_url:
                raise UpdateInstallError(
                    "当前 Release 缺少 SHA256SUMS.txt 校验文件，无法安全地一键更新；请前往下载页手动更新"
                )
            download_url = validate_github_release_url(str(check.get("download_url") or ""), purpose="安装包")
            validate_github_release_url(checksum_url, purpose="校验文件")
            filename = installer_filename_from_url(download_url)
            if not filename.lower().startswith("momolauncher-setup-"):
                raise UpdateInstallError("Release 安装包文件名不符合预期，已取消一键更新")

            self._state = self._idle_state()
            self._cancel_event = threading.Event()
            self._active_response = None
            self._state.update(
                {
                    "status": "downloading",
                    "latest": latest,
                    "progress": 0,
                    "downloaded": 0,
                    "total": 0,
                    "message": f"正在准备更新到 v{latest}…",
                    "error": "",
                }
            )
            payload = {
                "latest": latest,
                "current": current,
                "download_url": download_url,
                "checksum_url": checksum_url,
                "filename": filename,
            }
            self._thread = threading.Thread(
                target=self._worker, args=(payload,), name="momolauncher-update-install", daemon=True
            )
            self._thread.start()
            return dict(self._state)

    def cancel(self) -> dict[str, Any]:
        """取消正在下载（含获取校验信息）的更新；校验/安装阶段不再允许取消。

        状态先进入 ``cancelling``，后台读取线程退出并清理临时目录后再变为 ``cancelled``。
        重复调用幂等，取消成功后返回当前状态快照。
        """
        with self._lock:
            status = str(self._state.get("status") or "idle")
            if status in {"cancelling", "cancelled"}:
                return dict(self._state)
            if status != "downloading":
                if status in {"verifying", "installing", "restarting"}:
                    raise UpdateInstallNotCancellable("更新包已下载完成，无法取消下载")
                raise UpdateInstallNotCancellable("当前没有正在下载的更新包")
            self._cancel_event.set()
            self._state.update({"status": "cancelling", "message": "正在取消下载…", "error": ""})
            response = self._active_response
            self._active_response = None
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        return self.status()

    # ---- 工作线程 ---------------------------------------------------------
    def _worker(self, check: Mapping[str, Any]) -> None:
        workdir: Path | None = None
        try:
            if self._work_root is not None:
                self._work_root.mkdir(parents=True, exist_ok=True)
                workdir = Path(tempfile.mkdtemp(prefix="MoMoLauncher-update-", dir=str(self._work_root)))
            else:
                workdir = _make_update_tempdir()
            installer = self._download_and_verify(check, workdir)
            self._advance_downloading(
                "installing",
                progress=100,
                message="正在安装更新，应用即将退出并重启…",
            )
            self._log_line(f"更新包 v{check['latest']} 下载并通过 SHA-256 校验，准备静默安装")
            self._launch_helper(installer, workdir)
            self._set_state(status="restarting", message="正在安装更新，应用即将退出并重启…")
            self._request_quit()
        except _UpdateCancelled:
            with self._lock:
                self._state.update({"status": "cancelled", "message": "已取消下载更新包", "error": ""})
            self._log_line("已取消下载更新包")
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)
        except Exception as exc:
            message = str(exc) or "一键更新失败，请稍后重试或前往下载页手动更新"
            with self._lock:
                self._state.update({"status": "error", "error": message, "message": message})
            self._log_line(f"一键更新失败：{message}")
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)

    def _on_progress(self, downloaded: int, total: int) -> None:
        percent = int(min(99, max(0, downloaded * 100 // total))) if total > 0 else 0
        with self._lock:
            if self._state.get("status") != "downloading":
                return
            self._state.update(
                {
                    "downloaded": int(downloaded),
                    "total": int(total),
                    "progress": percent,
                }
            )
            total_text = f" / {total / 1024 / 1024:.1f} MB" if total > 0 else ""
            self._state["message"] = (
                f"正在下载更新包… {percent}%（{downloaded / 1024 / 1024:.1f} MB{total_text}）"
            )

    def _download_and_verify(self, check: Mapping[str, Any], workdir: Path) -> Path:
        """下载 SHA256SUMS.txt 与安装包，校验文件名和 SHA-256；失败抛错。"""
        self._raise_if_cancelled()
        filename = str(check["filename"])
        self._advance_downloading("downloading", message="正在获取校验信息…")
        checksum_text = self._fetch_checksum(str(check["checksum_url"]))
        self._raise_if_cancelled()
        expected = parse_sha256sums(checksum_text, filename)
        dest = workdir / filename
        self._advance_downloading("downloading", message="正在下载更新包…", progress=0, downloaded=0, total=0)
        digest = self._stream_download(str(check["download_url"]), dest, self._on_progress)
        self._advance_downloading("verifying", message="正在校验更新包 SHA-256…")
        if not hmac.compare_digest(digest.lower(), expected.lower()):
            raise UpdateInstallError("更新包 SHA-256 校验失败，已取消安装；请重试或前往下载页手动更新")
        if not dest.is_file() or dest.stat().st_size < 1024 * 1024:
            raise UpdateInstallError("下载的更新包不完整，已取消安装")
        return dest

    def _check_final_url(self, response: Any, purpose: str) -> None:
        final_url = str(getattr(response, "url", "") or "")
        if final_url:
            validate_github_release_url(final_url, purpose=purpose)

    def _fetch_checksum(self, url: str) -> str:
        try:
            with httpx.stream(
                "GET",
                url,
                follow_redirects=True,
                timeout=httpx.Timeout(30.0, connect=10.0),
                headers={"User-Agent": "MoMoLauncher-Updater"},
            ) as response:
                self._attach_response(response)
                try:
                    self._check_final_url(response, "校验文件")
                    response.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes(65536):
                        self._raise_if_cancelled()
                        total += len(chunk)
                        if total > MAX_CHECKSUM_BYTES:
                            raise UpdateInstallError("校验文件过大，已取消一键更新")
                        chunks.append(chunk)
                    self._raise_if_cancelled()
                    return b"".join(chunks).decode("utf-8", errors="replace")
                finally:
                    self._detach_response(response)
        except _UpdateCancelled:
            raise
        except UpdateInstallError:
            self._raise_if_cancelled()
            raise
        except Exception as exc:
            self._raise_if_cancelled()
            raise UpdateInstallError(f"无法下载校验文件：{exc}") from exc

    def _stream_download(self, url: str, dest: Path, on_progress: Callable[[int, int], None]) -> str:
        hasher = hashlib.sha256()
        downloaded = 0
        self._raise_if_cancelled()
        try:
            with httpx.stream(
                "GET",
                url,
                follow_redirects=True,
                timeout=httpx.Timeout(120.0, connect=15.0),
                headers={"User-Agent": "MoMoLauncher-Updater"},
            ) as response:
                self._attach_response(response)
                try:
                    self._check_final_url(response, "安装包")
                    response.raise_for_status()
                    try:
                        total = int(response.headers.get("content-length") or 0)
                    except (TypeError, ValueError):
                        total = 0
                    if total > MAX_INSTALLER_BYTES:
                        raise UpdateInstallError("更新包异常过大，已取消一键更新")
                    with dest.open("wb") as handle:
                        for chunk in response.iter_bytes(_CHUNK_SIZE):
                            self._raise_if_cancelled()
                            if not chunk:
                                continue
                            downloaded += len(chunk)
                            if downloaded > MAX_INSTALLER_BYTES:
                                raise UpdateInstallError("更新包超过大小上限，已取消一键更新")
                            handle.write(chunk)
                            hasher.update(chunk)
                            on_progress(downloaded, total)
                    self._raise_if_cancelled()
                    if total > 0 and downloaded != total:
                        raise UpdateInstallError("更新包下载不完整，请重试")
                finally:
                    self._detach_response(response)
            return hasher.hexdigest()
        except _UpdateCancelled:
            raise
        except UpdateInstallError:
            self._raise_if_cancelled()
            raise
        except Exception as exc:
            self._raise_if_cancelled()
            raise UpdateInstallError(f"下载更新包失败：{exc}") from exc

    # ---- 辅助脚本 / 退出 --------------------------------------------------
    def _powershell(self) -> str:
        found = shutil.which("powershell.exe") or shutil.which("powershell")
        if found:
            return found
        fallback = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if fallback.is_file():
            return str(fallback)
        raise UpdateInstallError("找不到 PowerShell，无法执行一键更新；请前往下载页手动更新")

    def _launch_helper(self, installer: Path, workdir: Path) -> None:
        helper = workdir / "run_update.ps1"
        log_path = workdir / "install.log"
        helper.write_text(
            build_update_helper_script(installer, self.app_dir, self.exe_path, log_path),
            encoding="utf-8-sig",
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self._popen(
                [
                    self._powershell(),
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(helper),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
        except Exception as exc:
            raise UpdateInstallError(f"无法启动更新辅助程序：{exc}") from exc

    def _request_quit(self) -> None:
        """让主程序退出，腾出文件锁给安装器；桌面壳会走正常关闭流程并退出服务。"""
        callback = self._quit_callback
        if callable(callback):
            try:
                callback()
                return
            except Exception as exc:
                self._log_line(f"退出应用失败：{exc}")
        threading.Timer(1.0, lambda: os._exit(0)).start()


def wait_for_update_installer(installer: UpdateInstaller, timeout: float = 10.0) -> dict[str, Any]:
    """测试/诊断辅助：等待后台线程结束并返回状态。"""
    thread = installer._thread  # noqa: SLF001
    if thread is not None:
        thread.join(timeout=timeout)
    return installer.status()
