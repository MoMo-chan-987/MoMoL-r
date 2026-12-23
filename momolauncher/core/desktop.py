# -*- coding: utf-8 -*-
"""桌面版后端辅助：Ex_M 目录 / 配置读写、原神路径校验、开机自启注册表与本机判定。

Web 控制台的桌面接口（``/api/desktop/*``）与 Lead 的桌面壳共用这里的逻辑：

* Ex_M 目录解析：``MOMOLAUNCHER_EXM_DIR`` → 打包态 exe 旁 ``ex_m/Release``（及 ``ex_m``）
  → 开发态项目根 ``ex_m/Release``（及 ``ex_m``），以 ``loader.release.exe`` 是否存在为准；
* Ex_M ``config``：``key=value`` 文本，改 ``gamepath`` 时只动这一行、保留其它行与换行风格；
* 开机自启：仅 Windows 打包版可用，写 HKCU ``...\\Run`` 下的 ``MoMoLauncher``，
  值为 ``"<sys.executable>" --autostart``；开发模式只读配置里的开关；
* 本机判定：只信任回环客户端地址（127.0.0.1 / ::1 / ::ffff:127.0.0.1），用于限制桌面设置与启动游戏。
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
from typing import Any, Mapping

from .updater import GITHUB_REPO, RELEASE_URL, get_current_version

EXM_LOADER_NAME = "loader.release.exe"
EXM_CONFIG_NAME = "config"
# 原神启动后可能出现的进程名（不同启动器/版本可能用其一）
GAME_PROCESS_NAMES = ("yuanshen.exe", "genshinimpact.exe")
# 原神启动器可执行文件名（仅用于错误提示，不强制限制用户必须叫这个名字）
GAME_EXE_HINT = "YuanShen.exe"
GAME_PATH_ERROR = f"原神游戏路径无效，请选择 {GAME_EXE_HINT}"
GAME_PATH_UNSET_ERROR = "原神游戏路径无效或未设置，请先在桌面设置中设置游戏路径"

CLOSE_BEHAVIOR_DEFAULT = "minimize_to_taskbar"
CLOSE_BEHAVIOR_OPTIONS: tuple[dict[str, str], ...] = (
    {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
    {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
    {"value": "exit", "label": "直接退出程序"},
)
CLOSE_BEHAVIOR_VALUES: tuple[str, ...] = tuple(item["value"] for item in CLOSE_BEHAVIOR_OPTIONS)

AUTOSTART_REG_NAME = "MoMoLauncher"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

LOOPBACK_ADDRESSES = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}


# ---------------------------------------------------------------------------
# Ex_M 目录与配置
# ---------------------------------------------------------------------------
def project_root() -> pathlib.Path:
    """项目根目录（momolauncher/core/desktop.py → 上两级之上）。"""

    return pathlib.Path(__file__).resolve().parents[2]


def _clean_path_text(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def _env_exm_dir() -> pathlib.Path | None:
    raw = _clean_path_text(os.environ.get("MOMOLAUNCHER_EXM_DIR", ""))
    if not raw:
        return None
    return pathlib.Path(raw).expanduser()


def exm_candidates() -> list[pathlib.Path]:
    """按契约顺序列出可能的 Ex_M Release 目录（已去重）。"""

    candidates: list[pathlib.Path] = []
    env_dir = _env_exm_dir()
    if env_dir is not None:
        candidates.extend([env_dir, env_dir / "Release"])
    if getattr(sys, "frozen", False):
        base = pathlib.Path(sys.executable).resolve().parent
        candidates.extend([base / "ex_m" / "Release", base / "ex_m"])
    else:
        base = project_root()
        candidates.extend([base / "ex_m" / "Release", base / "ex_m"])
    unique: list[pathlib.Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def find_exm_release_dir() -> pathlib.Path | None:
    """解析 Ex_M Release 目录：第一个含 ``loader.release.exe`` 的候选目录。"""

    for candidate in exm_candidates():
        try:
            if (candidate / EXM_LOADER_NAME).is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def exm_dir() -> pathlib.Path | None:
    """``find_exm_release_dir`` 的别名（供桌面壳/测试引用）。"""

    return find_exm_release_dir()


def exm_available() -> bool:
    return find_exm_release_dir() is not None


def exm_config_path(release_dir: str | pathlib.Path | None = None) -> pathlib.Path | None:
    """Ex_M ``config`` 文件路径；解析不到目录时返回 None。"""

    directory = pathlib.Path(release_dir) if release_dir is not None else find_exm_release_dir()
    if directory is None:
        return None
    return directory / EXM_CONFIG_NAME


def _read_exm_text(path: pathlib.Path) -> str:
    # newline="" 保留原文件的 CRLF / LF，写回时其它行才能原样保留
    with path.open("r", encoding="utf-8", errors="replace", newline="") as file:
        return file.read()


def read_exm_gamepath(release_dir: str | pathlib.Path | None = None) -> str:
    """读取 Ex_M config 里的 ``gamepath``（第一条），缺失/不可读返回空串。"""

    path = exm_config_path(release_dir)
    if path is None:
        return ""
    try:
        if not path.is_file():
            return ""
        raw = _read_exm_text(path)
    except OSError:
        return ""
    for line in raw.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "gamepath":
            return _clean_path_text(value)
    return ""


def write_exm_gamepath(release_dir: str | pathlib.Path, game_path: str) -> pathlib.Path:
    """把 ``gamepath=`` 写入 Ex_M config，保留其它行、注释与换行风格。

    * 已有 ``gamepath`` 行：只替换该行（重复的 gamepath 行会被合并成第一条），保留原行尾；
    * 没有该行：追加到末尾；原文件末尾没有换行时，新行也不强行加末尾换行；
    * 目录或 config 文件不存在：抛 ``FileNotFoundError``（调用方转成 400）。
    """

    release = pathlib.Path(release_dir)
    path = release / EXM_CONFIG_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Ex_M 配置文件不存在: {path}")
    raw = _read_exm_text(path)
    newline = "\r\n" if "\r\n" in raw else "\n"
    has_final_newline = raw.endswith(("\n", "\r"))
    lines = raw.splitlines(keepends=True)
    out: list[str] = []
    replaced = False
    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        key, sep, _value = body.partition("=")
        if sep and key.strip().lower() == "gamepath":
            if replaced:
                continue
            out.append(f"gamepath={game_path}{ending}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] = out[-1] + newline
        trailer = newline if (has_final_newline or not raw) else ""
        out.append(f"gamepath={game_path}{trailer}")
    with path.open("w", encoding="utf-8", newline="") as file:
        file.write("".join(out))
    return path


def strip_game_path(value: Any) -> str:
    """去掉首尾空白与成对引号（用户在资源管理器里「复制文件地址」常带引号）。"""

    return _clean_path_text(value)


def validate_game_exe(value: Any) -> str:
    """校验原神游戏路径：必须是存在的 ``.exe`` 文件；返回规整后的绝对路径，否则抛 ValueError。"""

    text = strip_game_path(value)
    if not text:
        raise ValueError(GAME_PATH_ERROR)
    try:
        path = pathlib.Path(text).expanduser()
        if not path.is_absolute():
            path = path.resolve()
        valid = path.is_file() and path.suffix.lower() == ".exe"
    except OSError as exc:
        raise ValueError(GAME_PATH_ERROR) from exc
    if not valid:
        raise ValueError(GAME_PATH_ERROR)
    return str(path)


def is_valid_game_exe(value: Any) -> bool:
    try:
        validate_game_exe(value)
    except ValueError:
        return False
    return True


def configured_game_path(config: Mapping[str, Any]) -> str:
    desktop = config.get("desktop") if isinstance(config, Mapping) else None
    if not isinstance(desktop, Mapping):
        return ""
    return strip_game_path(desktop.get("game_path"))


def effective_game_path(config: Mapping[str, Any]) -> str:
    """``config.desktop.game_path`` 优先，否则读 Ex_M config 的 ``gamepath``；可能为空。"""

    configured = configured_game_path(config)
    if configured:
        return configured
    return read_exm_gamepath()


# ---------------------------------------------------------------------------
# 原神进程检测（点击启动后由前端轮询，用于自动最小化到任务栏）
# ---------------------------------------------------------------------------
def detect_game_processes() -> list[str]:
    """返回当前正在运行的游戏进程映像名（Windows ``tasklist``）。"""

    if os.name != "nt":
        return []
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            timeout=5,
            creationflags=flags,
        )
    except Exception:
        return []
    found: list[str] = []
    for line in str(getattr(completed, "stdout", "") or "").splitlines():
        match = re.match(r'^\s*"([^"]+)"', line)
        if not match:
            continue
        name = match.group(1).strip()
        if name.lower() in GAME_PROCESS_NAMES and name not in found:
            found.append(name)
    return sorted(found)


def game_process_running() -> bool:
    """当前是否有游戏进程在运行（用于「启动后自动最小化窗口」）。"""

    return bool(detect_game_processes())


# ---------------------------------------------------------------------------
# 本机 / 桌面模式判定
# ---------------------------------------------------------------------------
def loopback_client(address: Any) -> bool:
    """客户端地址是否为回环（127.0.0.0/8、::1、IPv4-mapped ::ffff:127.x.x.x）。"""

    text = str(address or "").strip().strip("[]").lower()
    if not text:
        return False
    if text in LOOPBACK_ADDRESSES:
        return True
    if text.startswith("::ffff:"):
        text = text[len("::ffff:"):]
    return text.startswith("127.")


def desktop_mode() -> bool:
    """桌面壳（Lead 的 pywebview 入口）会设置 ``MOMOLAUNCHER_DESKTOP=1``。"""

    return os.environ.get("MOMOLAUNCHER_DESKTOP") == "1"


# ---------------------------------------------------------------------------
# 开机自启（仅安装版 / Windows 打包 exe）
# ---------------------------------------------------------------------------
def autostart_supported() -> bool:
    """开机自启只在 Windows 且冻结打包（``sys.frozen``）的安装版里可用。"""

    return os.name == "nt" and bool(getattr(sys, "frozen", False))


def _winreg_module() -> Any:
    import winreg  # type: ignore[import-not-found]  # 仅 Windows 有

    return winreg


def autostart_command() -> str:
    """写入 HKCU Run 的命令：``"<sys.executable>" --autostart``。"""

    return f'"{sys.executable}" --autostart'


def autostart_registry_installed() -> bool:
    """HKCU Run 下是否存在 ``MoMoLauncher`` 值（缺失 → False）。"""

    winreg = _winreg_module()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, AUTOSTART_REG_NAME)
    except FileNotFoundError:
        return False
    return bool(str(value or "").strip())


def set_autostart_registry(enabled: bool) -> None:
    """写入 / 删除 HKCU Run 的 ``MoMoLauncher`` 值（仅安装版调用）。"""

    winreg = _winreg_module()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        AUTOSTART_REG_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        if enabled:
            winreg.SetValueEx(key, AUTOSTART_REG_NAME, 0, winreg.REG_SZ, autostart_command())
            return
        try:
            winreg.DeleteValue(key, AUTOSTART_REG_NAME)
        except FileNotFoundError:
            pass


def autostart_enabled(config: Mapping[str, Any]) -> bool:
    """``/api/desktop/info`` 的 autostart：安装版读注册表（读失败回退配置），开发模式读配置。"""

    desktop = config.get("desktop") if isinstance(config, Mapping) else None
    configured = bool(desktop.get("autostart", False)) if isinstance(desktop, Mapping) else False
    if autostart_supported():
        try:
            return autostart_registry_installed()
        except OSError:
            return configured
    return configured


# ---------------------------------------------------------------------------
# 供 /api/desktop/info 与 /api/desktop/settings 复用
# ---------------------------------------------------------------------------
def build_desktop_info(config: Mapping[str, Any], *, local: bool) -> dict[str, Any]:
    """组装 ``GET /api/desktop/info`` 的响应（``ok`` 由路由按需附加）。"""

    release_dir = find_exm_release_dir()
    desktop = config.get("desktop") if isinstance(config, Mapping) else None
    close_behavior = str(desktop.get("close_behavior") or "") if isinstance(desktop, Mapping) else ""
    if close_behavior not in CLOSE_BEHAVIOR_VALUES:
        close_behavior = CLOSE_BEHAVIOR_DEFAULT
    return {
        "local": bool(local),
        "desktop_mode": desktop_mode(),
        "version": get_current_version(),
        "repo": GITHUB_REPO,
        "release_url": RELEASE_URL,
        "close_behavior": close_behavior,
        "close_behavior_options": [dict(item) for item in CLOSE_BEHAVIOR_OPTIONS],
        "autostart": autostart_enabled(config),
        "autostart_supported": autostart_supported(),
        "game_path": effective_game_path(config),
        "exm_available": release_dir is not None,
        "exm_loader": EXM_LOADER_NAME,
    }
