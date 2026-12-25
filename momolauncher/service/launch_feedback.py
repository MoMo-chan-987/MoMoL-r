# -*- coding: utf-8 -*-
"""Ex_M 启动输出捕获：把隐藏控制台里的文本转换成应用内提醒所需的数据。

Ex_M 是控制台子系统程序。桌面端用隐藏的控制台/重定向把它的 stdout/stderr 写进
临时日志，再由本模块按需读取、容错解码、清理控制字符并限制展示体积；不新增
网络请求，也不把日志内容写入配置或长期数据目录。
"""

from __future__ import annotations

import codecs
import locale
import ntpath
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

MAX_LAUNCH_LOG_BYTES = 64 * 1024
MAX_LAUNCH_LINES = 24
MAX_LAUNCH_LINE_CHARS = 512

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])")
_ELLIPSIS = "…"


def build_exm_redirect_parameters(exe: Path, output_path: Path) -> str:
    """供已提升权限的 ``cmd.exe /c`` 使用的参数：隐藏并重定向 Ex_M 的 stdout/stderr。"""
    exe_text = str(exe)
    output_text = str(output_path)
    if '"' in exe_text or '"' in output_text:
        raise ValueError("启动路径包含不受支持的引号字符")
    return f'/d /s /c ""{exe_text}" > "{output_text}" 2>&1"'


def build_exm_launch_lines(game_path: str, cwd: Path | str) -> list[str]:
    """Ex_M 正常启动时会显示的基础信息；用于隐藏控制台未捕获到输出时的原生回退展示。"""
    exe_path = str(game_path or "").strip()
    folder = ntpath.dirname(exe_path).rstrip("\\/")
    if folder:
        folder += "\\"
    return [
        f"游戏目录：{folder}",
        f"游戏路径：{exe_path}",
        f"当前目录：{cwd}",
        "加载中...",
    ]


def _decode_utf8_prefix(data: bytes) -> str:
    """允许日志仍在写入时末尾截断一个 UTF-8 字符，其余非法序列照常抛错。"""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.reason == "unexpected end of data" and exc.start >= len(data) - 4:
            return data[: exc.start].decode("utf-8")
        raise


def decode_launch_output(data: bytes) -> str:
    """容错解码控制台输出：优先 UTF-8，其次 Windows ANSI / 本地代码页。"""
    raw = bytes(data or b"")
    if not raw:
        return ""
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", errors="replace")
    try:
        return _decode_utf8_prefix(raw)
    except UnicodeDecodeError:
        pass
    encodings: list[str] = []
    if os.name == "nt":
        encodings.append("mbcs")
    preferred = locale.getpreferredencoding(False)
    if preferred:
        encodings.append(preferred)
    encodings.extend(["gb18030", "latin-1"])
    for encoding in dict.fromkeys(encodings):
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _clean_control_chars(line: str) -> str:
    return "".join(
        char if char == "\t" or ord(char) >= 32 else " "
        for char in line.replace("\x00", "")
    ).strip()


def clean_launch_lines(
    text: str,
    *,
    max_lines: int = MAX_LAUNCH_LINES,
    max_chars: int = MAX_LAUNCH_LINE_CHARS,
) -> list[str]:
    """去掉 ANSI 控制序列/空行，限制单行长度与总行数；始终转义后才能进入 UI。"""
    cleaned: list[str] = []
    for raw_line in _ANSI_RE.sub("", str(text or "")).splitlines():
        line = _clean_control_chars(raw_line)
        if not line:
            continue
        if len(line) > max_chars:
            line = line[: max(1, max_chars - 1)] + _ELLIPSIS
        cleaned.append(line)
    if max_lines > 0 and len(cleaned) > max_lines:
        head = max(1, max_lines // 2)
        tail = max(1, max_lines - head - 1)
        cleaned = cleaned[:head] + [f"{_ELLIPSIS}（已省略部分输出）{_ELLIPSIS}"] + cleaned[-tail:]
    return cleaned


class LaunchCapture:
    """一次 Ex_M 启动的输出文件与只读快照。"""

    def __init__(
        self,
        *,
        backend: str = "exh",
        work_root: Path | None = None,
        fallback_lines: list[str] | None = None,
    ) -> None:
        self.backend = str(backend or "exh")
        root = Path(work_root) if work_root is not None else None
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
        self.workdir = Path(tempfile.mkdtemp(prefix="MoMoLauncher-launch-", dir=str(root) if root is not None else None))
        self.log_path = self.workdir / "launch.log"
        self.fallback_lines = clean_launch_lines("\n".join(str(line) for line in (fallback_lines or [])))

    def snapshot(self) -> dict[str, Any]:
        raw = b""
        try:
            with self.log_path.open("rb") as handle:
                raw = handle.read(MAX_LAUNCH_LOG_BYTES + 1)
        except OSError:
            raw = b""
        if len(raw) > MAX_LAUNCH_LOG_BYTES:
            raw = raw[-MAX_LAUNCH_LOG_BYTES:]
        captured = clean_launch_lines(decode_launch_output(raw))
        # 某些 Ex_M 版本可能不把可见的启动文字写进重定向后的 stdout；此时展示由已知路径
        # 生成的同内容回退行，避免界面一直停在“正在等待”。一旦抓到真实输出就优先用真实输出。
        lines = captured or list(self.fallback_lines)
        if not lines:
            state = "waiting"
        elif any("加载完成" in line for line in lines):
            state = "ready"
        else:
            state = "running"
        return {"backend": self.backend, "state": state, "lines": lines}

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)
