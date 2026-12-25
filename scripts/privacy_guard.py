#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MoMoLauncher 账号数据防泄漏守卫（提交 / 推送 / 发布前强制检查）。

目标：账号配置、凭证、日志、WebView 数据、登录二维码、运行状态以及构建产物
永远不进入 Git、GitHub 历史或 Release 资产。发现命中只打印文件/规则，不打印
任何可能敏感的匹配内容。

用法（在项目根目录）：
    python scripts/privacy_guard.py --staged        # pre-commit：检查暂存内容
    python scripts/privacy_guard.py --all           # 已跟踪 + 未忽略的新文件
    python scripts/privacy_guard.py --tracked       # HEAD 中已提交的文件
    python scripts/privacy_guard.py --history       # 全部可达提交历史
    python scripts/privacy_guard.py --git-range A..B  # pre-push：检查新增提交
    python scripts/privacy_guard.py --release       # 发布前：Release 资产白名单与仓库检查
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
MAX_TEXT_BYTES = 2 * 1024 * 1024

# ---------------------------------------------------------------------------
# 运行数据路径规则
# ---------------------------------------------------------------------------
PATH_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("运行配置 config.yaml", re.compile(r"(?:^|/)config(?:\.local|-[^/]+)?\.ya?ml$", re.I)),
    ("账号数据/日志/备份目录", re.compile(r"(?:^|/)(?:data|logs|backups?|exports?)(?:/|$)", re.I)),
    ("桌面运行状态", re.compile(r"(?:^|/)(?:desktop-state|desktop-ipc)\.json$", re.I)),
    ("登录二维码", re.compile(r"(?:^|/)qrcode\.png$", re.I)),
    ("凭证/Cookie 文件", re.compile(r"(?:^|/)(?:credentials?|cookies?|tokens?)(?:[._-][^/]*)?\.(?:ya?ml|json|txt|dat)$", re.I)),
    ("敏感导出文件", re.compile(r"\.(?:har|cookie|dmp|sqlite3?|db)$", re.I)),
    ("环境变量文件", re.compile(r"(?:^|/)\.env(?:\.[^/]+)?$", re.I)),
    ("构建/第三方/临时目录", re.compile(r"^(?:ex_m|gfu|release|dist|build|work|installer/output)(?:/|$)")),
]
# 模板和守卫自身允许保留；模板中不得填真实值。
ALLOWED_PATHS = {"config.example.yaml"}

# ---------------------------------------------------------------------------
# 文本内容规则（针对被误放进源码/文档/测试的真实凭证）
# 只使用足够长的真实凭据形状，避免误伤现有假数据测试。
# ---------------------------------------------------------------------------
CONTENT_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub 令牌", re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("私钥", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    (
        "Cookie / Token 值",
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])(?:ltoken(?:_v2)?|ltuid(?:_v2)?|cookie_token(?:_v2)?|account_mid(?:_v2)?|stoken)"
            r"(?![A-Za-z0-9_])"
            r"\s*[=:]\s*[\"']?[A-Za-z0-9_%+./=\-]{24,}"
        ),
    ),
    (
        "账号 UID",
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])[\"']?(?:stuid|ltuid(?:_v2)?|account_mid(?:_v2)?|stuid_v2)[\"']?\s*[:=]\s*[\"']?(\d{6,})"
        ),
    ),
    (
        "Cookie 头",
        re.compile(
            r"(?i)(?<![A-Za-z0-9_])[\"']?cookie[\"']?\s*[:=]\s*[\"'][^\"'\n]*(?:ltuid|ltoken|stoken|cookie_token)[^\"'\n]{24,}[\"']"
        ),
    ),
]


def normalize_path(path: str) -> str:
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def check_path(path: str) -> list[str]:
    """返回路径命中的规则名；空列表表示允许。"""
    normalized = normalize_path(path)
    if normalized in ALLOWED_PATHS:
        return []
    hits: list[str] = []
    for label, pattern in PATH_RULES:
        if pattern.search(normalized):
            hits.append(label)
    return hits


def scan_text_content(text: str) -> list[tuple[int, str]]:
    """扫描文本，返回 (行号, 规则名)；绝不返回匹配到的值。"""
    findings: list[tuple[int, str]] = []
    for label, pattern in CONTENT_RULES:
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            findings.append((line_no, label))
    findings.sort()
    return findings


def scan_blob(path: str, raw: bytes) -> list[str]:
    """扫描单个文件原始内容；返回可展示的问题描述（不含敏感值）。"""
    findings: list[str] = []
    for label in check_path(path):
        findings.append(f"{path}: 路径命中「{label}」")
    if b"\x00" in raw[:4096] or len(raw) > MAX_TEXT_BYTES:
        return findings
    text = raw.decode("utf-8", errors="replace")
    for line_no, label in scan_text_content(text):
        findings.append(f"{path}:{line_no}: 内容命中「{label}」")
    return findings


def _git(*args: str, input_bytes: bytes | None = None) -> bytes:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} 失败: {completed.stderr.decode('utf-8', errors='replace').strip()}"
        )
    return completed.stdout


def _git_blob(spec: str) -> bytes:
    return _git("show", spec)


def _scan_disk_paths(paths: Iterable[str]) -> list[str]:
    findings: list[str] = []
    for rel in paths:
        rel = normalize_path(rel)
        if not rel:
            continue
        local = ROOT / rel
        if not local.is_file():
            continue
        findings.extend(scan_blob(rel, local.read_bytes()))
    return findings


def _scan_commit(commit: str) -> list[str]:
    """扫描某次提交新增/修改的每个文件（含根提交）。"""
    raw = _git(
        "diff-tree", "--root", "--no-commit-id", "--name-only", "-r",
        "--diff-filter=ACMR", "-z", commit,
    )
    findings: list[str] = []
    for rel in raw.decode("utf-8", errors="replace").split("\0"):
        rel = normalize_path(rel)
        if not rel:
            continue
        for label in check_path(rel):
            findings.append(f"{commit[:8]} {rel}: 路径命中「{label}」")
        try:
            blob = _git_blob(f"{commit}:{rel}")
        except RuntimeError:
            continue
        for label in check_path(rel):
            # 路径问题已经记录，避免重复
            pass
        if b"\x00" in blob[:4096] or len(blob) > MAX_TEXT_BYTES:
            continue
        text = blob.decode("utf-8", errors="replace")
        for line_no, label in scan_text_content(text):
            findings.append(f"{commit[:8]} {rel}:{line_no}: 内容命中「{label}」")
    return findings


def scan_staged() -> list[str]:
    raw = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    findings: list[str] = []
    for rel in raw.decode("utf-8", errors="replace").split("\0"):
        rel = normalize_path(rel)
        if not rel:
            continue
        for label in check_path(rel):
            findings.append(f"{rel}: 路径命中「{label}」")
        try:
            blob = _git_blob(f":{rel}")
        except RuntimeError:
            local = ROOT / rel
            blob = local.read_bytes() if local.is_file() else b""
        if b"\x00" in blob[:4096] or len(blob) > MAX_TEXT_BYTES:
            continue
        for line_no, label in scan_text_content(blob.decode("utf-8", errors="replace")):
            findings.append(f"{rel}:{line_no}: 内容命中「{label}」")
    return findings


def scan_worktree() -> list[str]:
    raw = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = [p for p in raw.decode("utf-8", errors="replace").split("\0") if p]
    return _scan_disk_paths(paths)


def scan_tracked() -> list[str]:
    raw = _git("ls-tree", "-r", "-z", "--name-only", "HEAD")
    paths = [p for p in raw.decode("utf-8", errors="replace").split("\0") if p]
    findings: list[str] = []
    for rel in paths:
        rel = normalize_path(rel)
        for label in check_path(rel):
            findings.append(f"{rel}: 路径命中「{label}」")
        try:
            blob = _git_blob(f"HEAD:{rel}")
        except RuntimeError:
            continue
        if b"\x00" in blob[:4096] or len(blob) > MAX_TEXT_BYTES:
            continue
        for line_no, label in scan_text_content(blob.decode("utf-8", errors="replace")):
            findings.append(f"{rel}:{line_no}: 内容命中「{label}」")
    return findings


def scan_range(rev_range: str) -> list[str]:
    """扫描 ``A..B`` 中新增的提交；A 为空时扫描 B 的全部可达提交。"""
    if ".." in rev_range:
        base, head = rev_range.split("..", 1)
    else:
        base, head = "", rev_range
    rev_args = ["rev-list", "--reverse", f"{base}..{head}" if base else head]
    commits = [c for c in _git(*rev_args).decode().splitlines() if c]
    findings: list[str] = []
    for commit in commits:
        findings.extend(_scan_commit(commit))
    return findings


def scan_history() -> list[str]:
    commits = [c for c in _git("rev-list", "--reverse", "--all").decode().splitlines() if c]
    findings: list[str] = []
    for commit in commits:
        findings.extend(_scan_commit(commit))
    return findings


# ---------------------------------------------------------------------------
# 发布前检查
# ---------------------------------------------------------------------------
RELEASE_ALLOWED = re.compile(r"^(?:MoMoLauncher-Setup-\d+\.exe|SHA256SUMS\.txt)$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_dist_no_runtime_data(dist: Path) -> list[str]:
    """构建目录中绝不能有运行配置、账号数据、日志、二维码等。"""
    findings: list[str] = []
    if not dist.exists():
        return findings
    blocked_root = {"config.yaml", "desktop-state.json", "desktop-ipc.json", "qrcode.png"}
    for name in ("data", "logs", "backups", "exports", "credentials.yaml", "credentials.yml"):
        if (dist / name).exists():
            findings.append(f"{dist}: 存在运行数据目录/文件 {name}")
    for path in dist.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(dist).as_posix()
        name = path.name.lower()
        if name in blocked_root or name.endswith((".log", ".har", ".cookie", ".dmp")) or name.startswith("credentials"):
            findings.append(f"{dist}: 发现运行数据 {rel}")
        if "data" in path.parts or "logs" in path.parts:
            # 只在顶层或 ex_m 之外出现时报警；WebView 等运行数据只在运行后才生成
            findings.append(f"{dist}: 发现运行数据目录 {rel}")
    return findings


def check_release() -> list[str]:
    findings: list[str] = []
    release_dir = ROOT / "release"
    if not release_dir.is_dir():
        return ["release/ 目录不存在"]
    files = sorted(p.name for p in release_dir.iterdir() if p.is_file())
    for name in files:
        if not RELEASE_ALLOWED.match(name):
            findings.append(f"release/{name}: 不在发布白名单（只允许 MoMoLauncher-Setup-<版本>.exe 与 SHA256SUMS.txt）")
    installers = [name for name in files if name.startswith("MoMoLauncher-Setup-") and name.endswith(".exe")]
    if len(installers) != 1:
        findings.append(f"release/ 应有且仅有 1 个安装包，实际 {len(installers)} 个")
    sums = release_dir / "SHA256SUMS.txt"
    if not sums.exists():
        findings.append("缺少 release/SHA256SUMS.txt")
    elif len(installers) == 1:
        expected = f"{_sha256(release_dir / installers[0])}  {installers[0]}"
        actual = sums.read_text(encoding="utf-8", errors="replace").strip()
        if actual != expected:
            findings.append("SHA256SUMS.txt 与安装包哈希不一致（或含多余行）")
    findings.extend(check_dist_no_runtime_data(ROOT / "dist" / "MoMoLauncher"))
    # 发布只能来自干净的已提交状态。
    status = _git("status", "--porcelain").decode("utf-8", errors="replace").strip()
    if status:
        findings.append("工作区不干净：发布前必须先提交，避免未审查内容进入版本")
    return findings


def _report(title: str, findings: list[str]) -> int:
    if findings:
        print(f"[隐私守卫] {title}：发现 {len(findings)} 个问题，已阻止。", file=sys.stderr)
        for item in findings[:40]:
            print("  -", item, file=sys.stderr)
        if len(findings) > 40:
            print(f"  … 另有 {len(findings) - 40} 项", file=sys.stderr)
        print(
            "如为误报，请先人工确认不包含真实账号数据；不要用 --no-verify 或 git add -f 绕过。",
            file=sys.stderr,
        )
        return 1
    print(f"[隐私守卫] {title}：通过，未发现账号数据/凭证进入 Git 或 Release。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MoMoLauncher 账号数据防泄漏守卫")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true", help="检查暂存区（pre-commit）")
    group.add_argument("--all", action="store_true", help="检查已跟踪与未忽略的新文件")
    group.add_argument("--tracked", action="store_true", help="检查 HEAD 已提交文件")
    group.add_argument("--history", action="store_true", help="检查全部可达提交历史")
    group.add_argument("--git-range", metavar="A..B", help="检查新增提交区间（pre-push）")
    group.add_argument("--release", action="store_true", help="发布前仓库与 Release 资产检查")
    args = parser.parse_args(argv)

    findings: list[str] = []
    title = ""
    if args.staged:
        title = "暂存区"
        findings = scan_staged()
    elif args.all:
        title = "工作区可提交文件"
        findings = scan_worktree()
    elif args.tracked:
        title = "HEAD 已跟踪文件"
        findings = scan_tracked()
    elif args.history:
        title = "提交历史"
        findings = scan_history()
    elif args.git_range:
        title = f"推送区间 {args.git_range}"
        findings = scan_range(args.git_range)
    elif args.release:
        title = "发布检查"
        findings = scan_history() + check_release() + scan_worktree()
    return _report(title, findings)


if __name__ == "__main__":
    raise SystemExit(main())
