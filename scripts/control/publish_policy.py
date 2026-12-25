#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成并签名 MoMoLauncher 启动策略（GitHub Actions 手动发布使用）。

环境变量:
  CONTROL_SIGNING_KEY   base64 编码的 Ed25519 原始 32 字节私钥（GitHub Actions Secret）
  POLICY_OPERATION      force_gfu / restore_exm（bootstrap_normal 仅用于初始化；历史 restore_exh 接受并归一为 restore_exm）
  POLICY_REASON         内部原因（审计/设置页）
  POLICY_NOTICE         可选用户通知
  POLICY_RELEASE_VERSION restore_exm 必填；对应已发布的 GitHub Release v<version>
  GITHUB_TOKEN / GITHUB_REPOSITORY  工作流中自动提供，用于校验恢复版本是否已发布
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from momolauncher.core import launch_policy as lp  # noqa: E402
from momolauncher.core.updater import normalize_version, parse_version  # noqa: E402

DEFAULT_FORCE_NOTICE = "Ex_M与当前游戏版本存在兼容问题，已临时切换到备用启动器GFU。"
DEFAULT_RESTORE_NOTICE = "新版 Ex_M 已适配当前游戏版本，已切回 Ex_M 启动。"
DEFAULT_REASON = "维护者手动发布启动策略"


def _release_is_published(version: str) -> None:
    repo = str(os.environ.get("GITHUB_REPOSITORY") or "").strip()
    token = str(os.environ.get("GITHUB_TOKEN") or "").strip()
    if not repo or not token:
        raise SystemExit("restore_exm 需要 GITHUB_REPOSITORY 与 GITHUB_TOKEN 来校验 Release 是否存在")
    url = f"https://api.github.com/repos/{repo}/releases/tags/v{version}"
    request = urllib.request.Request(
        url,
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "MoMoLauncher-Control"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Release v{version} 不存在或不可读取（HTTP {exc.code}）；请先发布新 Release") from exc
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"无法验证 Release v{version}: {exc}") from exc
    if payload.get("draft") or payload.get("prerelease"):
        raise SystemExit(f"Release v{version} 仍是 draft/prerelease，不能用于恢复云控")
    names = {str(item.get("name") or "") for item in payload.get("assets") or [] if isinstance(item, dict)}
    expected = {f"MoMoLauncher-Setup-{version}.exe", "SHA256SUMS.txt"}
    if not expected.issubset(names):
        raise SystemExit(f"Release v{version} 缺少所需资产：{sorted(expected - names)}")


def _read_current(path: pathlib.Path | None) -> dict | None:
    if path is None or not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    return lp.verify_policy_document(text)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--current", type=pathlib.Path, help="现有 launch-policy.json（bootstrap 时可省略）")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()

    operation = str(os.environ.get("POLICY_OPERATION") or "").strip()
    if operation == "restore_exh":
        operation = "restore_exm"
    if operation not in ("force_gfu", "restore_exm", "bootstrap_normal"):
        raise SystemExit("POLICY_OPERATION 必须是 force_gfu / restore_exm")
    reason = str(os.environ.get("POLICY_REASON") or DEFAULT_REASON).strip()[:300] or DEFAULT_REASON
    notice = str(os.environ.get("POLICY_NOTICE") or "").strip()[:300]
    version = str(os.environ.get("POLICY_RELEASE_VERSION") or "").strip()
    signing_key = str(os.environ.get("CONTROL_SIGNING_KEY") or "").strip()
    if not signing_key:
        raise SystemExit("缺少 CONTROL_SIGNING_KEY（GitHub Actions Secret）")
    try:
        base64.b64decode(signing_key, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit("CONTROL_SIGNING_KEY 不是有效的 base64 私钥") from exc

    current = _read_current(args.current)
    if operation == "bootstrap_normal":
        if current is not None:
            raise SystemExit("已存在 launch-policy.json，不能重复 bootstrap")
        payload = {"schema": 1, "revision": 1, "issued_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "rules": []}
    else:
        if current is None:
            raise SystemExit("缺少可用的现有 launch-policy.json；请先初始化 control 分支")
        revision = int(current["revision"]) + 1
        issued_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if operation == "force_gfu":
            rules = [
                {
                    "id": f"force-{revision}",
                    "match": {},
                    "action": "force_gfu",
                    "reason": reason,
                    "notice": notice or DEFAULT_FORCE_NOTICE,
                }
            ]
        else:
            if not version:
                raise SystemExit("restore_exm 必须填写 release_version")
            try:
                normalized_version = normalize_version(version)
                parse_version(normalized_version)
            except Exception as exc:  # noqa: BLE001
                raise SystemExit(f"release_version 无效：{version}") from exc
            _release_is_published(normalized_version)
            old_force = [rule for rule in current.get("rules") or [] if rule.get("action") == "force_gfu"]
            if not old_force:
                raise SystemExit("当前策略没有 force_gfu 规则，无需执行 restore_exm")
            rules = [
                {
                    "id": f"restore-{normalized_version}-{revision}",
                    "match": {"min_app_version": normalized_version},
                    "action": "restore_exm",
                    "reason": reason,
                    "notice": notice or DEFAULT_RESTORE_NOTICE,
                },
                *old_force,
            ]
        payload = {"schema": 1, "revision": revision, "issued_at": issued_at, "rules": rules}

    lp.validate_policy_payload(payload)
    text = lp.make_policy_envelope(payload, signing_key)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8", newline="\n")
    print(f"REVISION={payload['revision']}")
    print(f"OPERATION={operation}")
    print(f"OUTPUT={args.output}")
    print(f"RULES={len(payload['rules'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
