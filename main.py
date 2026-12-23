# -*- coding: utf-8 -*-
"""MoMoLauncher 统一入口。

- 无参数、``desktop``、``--desktop`` 或 ``--autostart``：启动 WebView2 桌面窗口；
- ``serve``、``note``、``run``、``login`` 等参数：沿用命令行 / 浏览器控制台模式；
- 打包态从 exe 所在目录解析默认 ``config.yaml``、``data/``、``logs/``（便携模式）。

打包为 windowed exe 时，命令行子命令会尝试附加到父控制台，便于在终端使用 CLI。
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _app_dir() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _attach_parent_console() -> bool:
    """windowed exe 从终端运行时，附加到父控制台让 print 可见。"""
    if os.name != "nt":
        return False
    try:
        if not ctypes.windll.kernel32.AttachConsole(-1):
            return False
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        try:
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        except OSError:
            pass
        return True
    except Exception:
        return False


def _ensure_std_streams() -> None:
    """没有控制台/重定向时给 print 一个安全的空输出，避免 CLI 崩溃。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    app_dir = _app_dir()
    frozen = _is_frozen()
    if frozen:
        # 便携数据：配置、data、logs、桌面状态都相对 exe 目录。
        try:
            os.chdir(app_dir)
        except OSError:
            pass

    desktop_requested = len(raw_args) == 0 or raw_args[0] in ("desktop", "--desktop", "--autostart")
    if desktop_requested:
        autostart = "--autostart" in raw_args
        from momolauncher.desktop.app import run_desktop

        return run_desktop(autostart=autostart)

    args = raw_args
    if frozen:
        _attach_parent_console()
        _ensure_std_streams()
        if not any(arg in ("-c", "--config") for arg in args) and "--version" not in args and "-v" not in args:
            args = ["-c", str(app_dir / "config.yaml"), *args]

    from momolauncher.cli import main as cli_main

    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
