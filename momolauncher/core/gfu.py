# -*- coding: utf-8 -*-
"""随包 GFU（genshin-fps-unlock）备用启动后端的路径与配置适配。"""

from __future__ import annotations

import json
import os
import pathlib
import tempfile
from typing import Any, Mapping

GFU_DIR_NAME = "gfu"
GFU_LOADER_NAME = "unlockfps_nc.exe"
GFU_VERSION = "3.6.1"
GFU_FPS_DEFAULT = 120
GFU_FPS_MIN = 1
GFU_FPS_MAX = 1000
GFU_CONFIG_NAME = "fps_config.json"
GFU_LICENSE_NAME = "LICENSE"
GFU_PROVENANCE_NAME = "PROVENANCE.txt"
# 上游 3.6.1 会每 7 天请求 ys.ex-m.net 的版本检查并弹窗提示更新；由 MoMoLauncher
# 固定版本管理，写一个远期的 LastVersionNotify 避免游戏启动时弹出无关更新框。
GFU_SUPPRESS_VERSION_NOTIFY_UNTIL = 4102444800

_GFU_DEFAULTS: dict[str, Any] = {
    "GamePath": "",
    "AutoStart": False,
    "AutoClose": False,
    "PopupWindow": False,
    "Fullscreen": True,
    "UseCustomRes": False,
    "IsExclusiveFullscreen": False,
    "StartMinimized": False,
    "UsePowerSave": False,
    "SuspendLoad": False,
    "UseMobileUI": False,
    "UseHDR": False,
    "FPSTarget": GFU_FPS_DEFAULT,
    "CustomResX": 1920,
    "CustomResY": 1080,
    "MonitorNum": 1,
    "Priority": 3,
    "AdditionalCommandLine": "",
    "LastVersionNotify": 0,
    "DllList": [],
}


def _project_root() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parents[2]


def _env_gfu_dir() -> pathlib.Path | None:
    raw = str(os.environ.get("MOMOLAUNCHER_GFU_DIR") or "").strip()
    if not raw:
        return None
    base = pathlib.Path(raw).expanduser()
    for candidate in (base, base / GFU_DIR_NAME):
        if (candidate / GFU_LOADER_NAME).is_file():
            return candidate
    return None


def find_gfu_dir() -> pathlib.Path | None:
    """按契约解析随包 GFU 目录：环境变量覆盖 → 冻结态 exe 旁 gfu → 项目根 gfu。"""

    env_dir = _env_gfu_dir()
    if env_dir is not None:
        return env_dir
    candidates: list[pathlib.Path] = []
    if getattr(os, "frozen", False) or bool(getattr(__import__("sys"), "frozen", False)):
        candidates.append(pathlib.Path(__import__("sys").executable).resolve().parent / GFU_DIR_NAME)
    candidates.append(_project_root() / GFU_DIR_NAME)
    for candidate in candidates:
        if (candidate / GFU_LOADER_NAME).is_file():
            return candidate
    return None


def gfu_available() -> bool:
    return find_gfu_dir() is not None


def validate_gfu_fps(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"GFU 帧率上限必须是 {GFU_FPS_MIN}–{GFU_FPS_MAX} 的整数")
    number = int(value)
    if number != value or number < GFU_FPS_MIN or number > GFU_FPS_MAX:
        raise ValueError(f"GFU 帧率上限必须是 {GFU_FPS_MIN}–{GFU_FPS_MAX} 的整数")
    return number


def _read_gfu_file(path: pathlib.Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return dict(_GFU_DEFAULTS)
    if not isinstance(loaded, dict):
        return dict(_GFU_DEFAULTS)
    config = dict(_GFU_DEFAULTS)
    config.update(loaded)
    if not isinstance(config.get("DllList"), list):
        config["DllList"] = []
    return config


def prepare_gfu_config(gfu_dir: pathlib.Path, *, game_path: str, fps: int) -> pathlib.Path:
    """写入 GFU 配置（保留其它字段），返回配置路径。

    每次启动前同步 ``GamePath`` / ``AutoStart`` / ``FPSTarget``；不修改用户本地
    其它 GFU 目录。GFU 的版本检查弹窗由远期 ``LastVersionNotify`` 抑制。
    """

    fps = validate_gfu_fps(fps)
    gfu_dir = pathlib.Path(gfu_dir)
    path = gfu_dir / GFU_CONFIG_NAME
    config = _read_gfu_file(path)
    config.update(
        {
            "GamePath": str(game_path or ""),
            "AutoStart": True,
            "FPSTarget": fps,
            "LastVersionNotify": max(int(config.get("LastVersionNotify") or 0), GFU_SUPPRESS_VERSION_NOTIFY_UNTIL),
        }
    )
    config.setdefault("AutoClose", False)
    config.setdefault("PopupWindow", False)
    config.setdefault("Fullscreen", True)
    config.setdefault("DllList", [])
    raw = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".fps_config-", suffix=".tmp", dir=str(gfu_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(raw)
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
    return path


def gfu_launch_info(config: Mapping[str, Any], *, local: bool = True) -> dict[str, Any]:
    """``/api/desktop/info`` 的 GFU 字段。"""

    desktop = config.get("desktop") if isinstance(config, Mapping) else None
    raw_fps = desktop.get("gfu_fps", GFU_FPS_DEFAULT) if isinstance(desktop, Mapping) else GFU_FPS_DEFAULT
    try:
        fps = validate_gfu_fps(raw_fps)
    except ValueError:
        fps = GFU_FPS_DEFAULT
    directory = find_gfu_dir()
    return {
        "gfu_available": directory is not None,
        "gfu_loader": GFU_LOADER_NAME,
        "gfu_version": GFU_VERSION,
        "gfu_fps": fps,
    }
