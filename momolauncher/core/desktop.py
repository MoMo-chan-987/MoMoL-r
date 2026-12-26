# -*- coding: utf-8 -*-
"""桌面版后端辅助：Ex_M 目录 / 配置读写、原神路径校验、开机自启注册表与本机判定。

桌面本地接口（``/api/desktop/*``）与 Lead 的桌面壳共用这里的逻辑：

* Ex_M 目录解析：``MOMOLAUNCHER_EXM_DIR`` → 打包态 exe 旁 ``ex_m/Release``（及 ``ex_m``）
  → 开发态项目根 ``ex_m/Release``（及 ``ex_m``），以 ``loader.release.exe`` 是否存在为准；
* Ex_M ``config``：``key=value`` 文本，读写 ``gamepath`` 与 ``fpsvalue`` / ``ndither`` / ``hideuid``；
  写入时只改指定行、保留其它行、注释与换行风格；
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
import tempfile
from typing import Any, Mapping

from .updater import GITHUB_REPO, RELEASE_URL, get_current_version

EXM_LOADER_NAME = "loader.release.exe"
EXM_CONFIG_NAME = "config"
# 桌面设置中暴露的 Ex_M 启动选项（原样写入 Release/config）。
EXM_OPTION_KEYS = ("fpsvalue", "ndither", "hideuid")
EXM_FLAG_KEYS = ("ndither", "hideuid")
EXM_FPS_MIN = 1
EXM_FPS_MAX = 1000
EXM_FPS_ERROR = f"帧率上限 fpsvalue 必须是 {EXM_FPS_MIN}–{EXM_FPS_MAX} 的整数"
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

# 检测到游戏进程已启动后，MoMoLauncher 自身窗口的行为。
POST_LAUNCH_BEHAVIOR_DEFAULT = "minimize_to_taskbar"
POST_LAUNCH_BEHAVIOR_OPTIONS: tuple[dict[str, str], ...] = (
    {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
    {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
    {"value": "stay_open", "label": "保持窗口显示"},
)
POST_LAUNCH_BEHAVIOR_VALUES: tuple[str, ...] = tuple(item["value"] for item in POST_LAUNCH_BEHAVIOR_OPTIONS)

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


def _parse_exm_fps(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError(EXM_FPS_ERROR)
    text = str(value if value is not None else "").strip()
    if not re.fullmatch(r"[+-]?\d+", text):
        raise ValueError(EXM_FPS_ERROR)
    number = int(text)
    if number < EXM_FPS_MIN or number > EXM_FPS_MAX:
        raise ValueError(EXM_FPS_ERROR)
    return number


def _parse_exm_flag(key: str, value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    text = str(value if value is not None else "").strip()
    if text in ("0", "1"):
        return int(text)
    raise ValueError(f"Ex_M 选项 {key} 只能是 0 或 1")


def validate_exm_options(values: Mapping[str, Any]) -> dict[str, int]:
    """校验桌面设置提交的 Ex_M 选项子集，返回规范化为 int 的字典。

    只接受 ``fpsvalue`` / ``ndither`` / ``hideuid`` 三项；未提交的键保持不动。
    ``fpsvalue`` 必须是 1–1000 的整数，两个开关只能是 0 或 1。
    """

    if not isinstance(values, Mapping):
        raise ValueError("Ex_M 选项必须是 JSON 对象")
    normalized: dict[str, int] = {}
    for raw_key, raw_value in values.items():
        key = str(raw_key).strip().lower()
        if key not in EXM_OPTION_KEYS:
            raise ValueError(f"不支持的 Ex_M 选项: {raw_key}")
        if key == "fpsvalue":
            normalized[key] = _parse_exm_fps(raw_value)
        else:
            normalized[key] = _parse_exm_flag(key, raw_value)
    return normalized


def read_exm_options(release_dir: str | pathlib.Path | None = None) -> dict[str, int | None]:
    """读取 Ex_M 的三项启动选项；缺失、无法解析或文件不存在时对应值为 ``None``。"""

    result: dict[str, int | None] = {key: None for key in EXM_OPTION_KEYS}
    path = exm_config_path(release_dir)
    if path is None:
        return result
    try:
        if not path.is_file():
            return result
        raw = _read_exm_text(path)
    except OSError:
        return result
    seen: set[str] = set()
    for line in raw.splitlines():
        key, sep, value = line.partition("=")
        name = key.strip().lower()
        if not sep or name not in result or name in seen:
            continue
        seen.add(name)
        try:
            if name == "fpsvalue":
                result[name] = _parse_exm_fps(value)
            else:
                result[name] = _parse_exm_flag(name, value)
        except ValueError:
            result[name] = None
    return result


def _format_exm_value(key: str, value: Any) -> str:
    if key == "gamepath":
        return str(value if value is not None else "")
    if key == "fpsvalue":
        return str(_parse_exm_fps(value))
    if key in EXM_FLAG_KEYS:
        return str(_parse_exm_flag(key, value))
    raise ValueError(f"不支持的 Ex_M 选项: {key}")


def write_exm_config(
    release_dir: str | pathlib.Path,
    updates: Mapping[str, Any],
) -> pathlib.Path:
    """一次写入多个 Ex_M 配置键，保留其它行、注释、重复行折叠与换行风格。

    ``updates`` 只允许 ``gamepath``、``fpsvalue``、``ndither``、``hideuid``。
    已有键只替换首次出现的位置（同名的后续重复行删除）；缺失键追加到末尾。
    """

    release = pathlib.Path(release_dir)
    path = release / EXM_CONFIG_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Ex_M 配置文件不存在: {path}")
    canonical: dict[str, str] = {}
    for raw_key, raw_value in updates.items():
        key = str(raw_key).strip().lower()
        if key not in ("gamepath", *EXM_OPTION_KEYS):
            raise ValueError(f"不支持的 Ex_M 配置项: {raw_key}")
        canonical[key] = _format_exm_value(key, raw_value)
    if not canonical:
        return path

    raw = _read_exm_text(path)
    newline = "\r\n" if "\r\n" in raw else "\n"
    has_final_newline = raw.endswith(("\n", "\r"))
    lines = raw.splitlines(keepends=True)
    out: list[str] = []
    replaced: set[str] = set()
    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        key, sep, _value = body.partition("=")
        name = key.strip().lower()
        if sep and name in canonical:
            if name in replaced:
                continue
            out.append(f"{name}={canonical[name]}{ending}")
            replaced.add(name)
        else:
            out.append(line)
    missing = [key for key in canonical if key not in replaced]
    if missing:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] = out[-1] + newline
        for index, key in enumerate(missing):
            last = index == len(missing) - 1
            ending = newline if (not last or has_final_newline or not raw) else ""
            out.append(f"{key}={canonical[key]}{ending}")
    # 先写同目录临时文件再原子替换：写一半失败/断电时不会留下被截断的 Ex_M config。
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
            file.write("".join(out))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return path


def write_exm_options(
    release_dir: str | pathlib.Path,
    values: Mapping[str, Any],
) -> pathlib.Path:
    """写入 ``fpsvalue`` / ``ndither`` / ``hideuid`` 中的任意子集，保留其它配置。"""

    return write_exm_config(release_dir, validate_exm_options(values))


def write_exm_gamepath(release_dir: str | pathlib.Path, game_path: str) -> pathlib.Path:
    """把 ``gamepath=`` 写入 Ex_M config，保留其它行、注释与换行风格。

    * 已有 ``gamepath`` 行：只替换该行（重复的 gamepath 行会被合并成第一条），保留原行尾；
    * 没有该行：追加到末尾；原文件末尾没有换行时，新行也不强行加末尾换行；
    * 目录或 config 文件不存在：抛 ``FileNotFoundError``（调用方转成 400）。
    """

    return write_exm_config(release_dir, {"gamepath": game_path})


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


def reconcile_exm_gamepath(config: Mapping[str, Any], release_dir: str | pathlib.Path | None = None) -> bool:
    """升级兼容：把 config.yaml 中有效的桌面游戏路径补回 Ex_M 的 ``Release/config``。

    内置更新会用安装包覆盖 ``ex_m/Release/config``。安装器现在会保留已有的
    config；这里再处理已经被旧安装器清空、但 ``desktop.game_path`` 仍然有效的
    情况，避免用户升级后需要重新填写路径。只写有效的配置路径，且只替换
    ``gamepath`` 行，保留 fpsvalue / ndither / hideuid 等其它内容。
    """

    configured = configured_game_path(config)
    if not configured or not is_valid_game_exe(configured):
        return False
    release = pathlib.Path(release_dir) if release_dir is not None else find_exm_release_dir()
    if release is None or not (release / EXM_CONFIG_NAME).is_file():
        return False
    if read_exm_gamepath(release) == configured:
        return False
    write_exm_gamepath(release, configured)
    return True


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
    config_exists = bool(release_dir is not None and (release_dir / EXM_CONFIG_NAME).is_file())
    exm_options: dict[str, int | None] | None = None
    if config_exists:
        try:
            exm_options = read_exm_options(release_dir)
        except OSError:
            config_exists = False
    desktop = config.get("desktop") if isinstance(config, Mapping) else None
    close_behavior = str(desktop.get("close_behavior") or "") if isinstance(desktop, Mapping) else ""
    if close_behavior not in CLOSE_BEHAVIOR_VALUES:
        close_behavior = CLOSE_BEHAVIOR_DEFAULT
    post_launch_behavior = str(desktop.get("post_launch_behavior") or "") if isinstance(desktop, Mapping) else ""
    if post_launch_behavior not in POST_LAUNCH_BEHAVIOR_VALUES:
        post_launch_behavior = POST_LAUNCH_BEHAVIOR_DEFAULT
    game_path = effective_game_path(config)
    return {
        "local": bool(local),
        "desktop_mode": desktop_mode(),
        "version": get_current_version(),
        "repo": GITHUB_REPO,
        "release_url": RELEASE_URL,
        "close_behavior": close_behavior,
        "close_behavior_options": [dict(item) for item in CLOSE_BEHAVIOR_OPTIONS],
        "post_launch_behavior": post_launch_behavior,
        "post_launch_behavior_options": [dict(item) for item in POST_LAUNCH_BEHAVIOR_OPTIONS],
        "autostart": autostart_enabled(config),
        "autostart_supported": autostart_supported(),
        "game_path": game_path,
        "game_path_valid": is_valid_game_exe(game_path),
        "exm_available": release_dir is not None,
        "exm_loader": EXM_LOADER_NAME,
        "exm_config_available": config_exists,
        "exm_options": exm_options,
    }
