# -*- coding: utf-8 -*-
"""启动策略（launch policy）：GFU 备用启动后端的远程签名策略。

策略文件固定为 GitHub ``control`` 分支上的 ``launch-policy.json``，采用
Ed25519 签名信封。本模块只做本地校验与解析，不发起网络请求，也不包含私钥。
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .updater import UpdateError, normalize_version, parse_version

POLICY_URL = "https://raw.githubusercontent.com/MoMo-chan-987/MoMoL-r/control/launch-policy.json"
POLICY_BRANCH = "control"
POLICY_FILE_NAME = "launch-policy.json"
POLICY_FORMAT = "momo-launch-policy"
POLICY_SCHEMA = 1
POLICY_KEY_ID = "momo-launch-policy-2026-1"
# 只包含公钥；对应私钥仅保存在 GitHub Actions Secrets 与离线备份中。
POLICY_PUBLIC_KEY_B64 = "3/bXgalwV3XMyiFHeHurttqk/XNUlYOFnseuDWCPZ+Y="
MAX_POLICY_BYTES = 64 * 1024
MAX_RULES = 32
MAX_TEXT_LENGTH = 300
MAX_ID_LENGTH = 80
RESTORE_ACTIONS = ("restore_exm", "restore_exh")
ACTIONS = ("force_gfu", *RESTORE_ACTIONS)
BACKENDS = ("exh", "gfu")


class LaunchPolicyError(ValueError):
    """策略格式、签名或版本数据无效。"""


def _b64url_decode(value: Any, *, field: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > MAX_POLICY_BYTES:
        raise LaunchPolicyError(f"策略字段 {field} 无效")
    if any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value):
        raise LaunchPolicyError(f"策略字段 {field} 不是 base64url")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError) as exc:
        raise LaunchPolicyError(f"策略字段 {field} 不是 base64url") from exc


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def public_key_from_b64(value: str) -> Ed25519PublicKey:
    try:
        raw = base64.b64decode(str(value), validate=True)
        if len(raw) != 32:
            raise ValueError
        return Ed25519PublicKey.from_public_bytes(raw)
    except Exception as exc:  # noqa: BLE001 - 统一为策略错误
        raise LaunchPolicyError("启动策略公钥无效") from exc


def payload_bytes(payload: Mapping[str, Any]) -> bytes:
    """签名与验签使用的规范化 payload 字节（workflow 与客户端共用）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _clean_text(value: Any, *, field: str, required: bool = True) -> str:
    if not isinstance(value, str):
        raise LaunchPolicyError(f"策略字段 {field} 无效")
    text = value.strip()
    if (required and not text) or len(text) > MAX_TEXT_LENGTH:
        raise LaunchPolicyError(f"策略字段 {field} 无效")
    if any(ord(ch) < 0x20 and ch not in "\t\n" for ch in text):
        raise LaunchPolicyError(f"策略字段 {field} 含控制字符")
    return text


def _check_version(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LaunchPolicyError(f"策略字段 {field} 无效")
    try:
        normalized = normalize_version(value)
        parse_version(normalized)
    except (UpdateError, TypeError, ValueError) as exc:
        raise LaunchPolicyError(f"策略字段 {field} 版本号无效") from exc
    return normalized


def validate_policy_payload(payload: Any) -> dict[str, Any]:
    """严格校验已签名 payload 的结构；返回原 payload（便于调用方保持签名原文）。"""
    if not isinstance(payload, Mapping):
        raise LaunchPolicyError("启动策略 payload 格式无效")
    if set(payload) != {"schema", "revision", "issued_at", "rules"}:
        raise LaunchPolicyError("启动策略 payload 字段无效")
    if payload.get("schema") != POLICY_SCHEMA:
        raise LaunchPolicyError("不支持的启动策略 schema")
    revision = payload.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise LaunchPolicyError("启动策略 revision 无效")
    issued_at = payload.get("issued_at")
    if not isinstance(issued_at, str) or not issued_at.strip():
        raise LaunchPolicyError("启动策略 issued_at 无效")
    try:
        stamp = datetime.fromisoformat(issued_at.strip().replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError
    except ValueError as exc:
        raise LaunchPolicyError("启动策略 issued_at 无效") from exc
    rules = payload.get("rules")
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise LaunchPolicyError("启动策略 rules 无效")
    seen_ids: set[str] = set()
    for rule in rules:
        if not isinstance(rule, Mapping):
            raise LaunchPolicyError("启动策略规则格式无效")
        if set(rule) != {"id", "match", "action", "reason", "notice"}:
            raise LaunchPolicyError("启动策略规则字段无效")
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id.strip() or len(rule_id) > MAX_ID_LENGTH:
            raise LaunchPolicyError("启动策略规则 id 无效")
        if rule_id.strip() in seen_ids:
            raise LaunchPolicyError("启动策略规则 id 重复")
        seen_ids.add(rule_id.strip())
        action = rule.get("action")
        if action not in ACTIONS:
            raise LaunchPolicyError("启动策略规则 action 无效")
        match = rule.get("match")
        if not isinstance(match, Mapping) or set(match) - {"min_app_version", "max_app_version"}:
            raise LaunchPolicyError("启动策略规则 match 无效")
        min_v = _check_version(match["min_app_version"], field="min_app_version") if "min_app_version" in match else None
        max_v = _check_version(match["max_app_version"], field="max_app_version") if "max_app_version" in match else None
        if min_v is not None and max_v is not None and parse_version(min_v) > parse_version(max_v):
            raise LaunchPolicyError("启动策略规则版本区间无效")
        if action in RESTORE_ACTIONS and min_v is None:
            raise LaunchPolicyError("restore_exm 规则必须带 min_app_version")
        _clean_text(rule.get("reason"), field="reason")
        _clean_text(rule.get("notice"), field="notice")
    return dict(payload)


def verify_policy_document(
    document: bytes | str,
    *,
    public_key_b64: str = POLICY_PUBLIC_KEY_B64,
    key_id: str = POLICY_KEY_ID,
) -> dict[str, Any]:
    """校验签名信封并返回已验证的 payload 字典。"""
    raw = document.encode("utf-8") if isinstance(document, str) else bytes(document)
    if not raw or len(raw) > MAX_POLICY_BYTES:
        raise LaunchPolicyError("启动策略文件大小无效")
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LaunchPolicyError("启动策略文件不是有效 JSON") from exc
    if not isinstance(envelope, Mapping):
        raise LaunchPolicyError("启动策略信封格式无效")
    if set(envelope) != {"format", "schema", "key_id", "payload", "signature"}:
        raise LaunchPolicyError("启动策略信封字段无效")
    if envelope.get("format") != POLICY_FORMAT or envelope.get("schema") != POLICY_SCHEMA:
        raise LaunchPolicyError("启动策略信封格式不受支持")
    if envelope.get("key_id") != key_id:
        raise LaunchPolicyError("启动策略签名密钥不受信任")
    payload_raw = _b64url_decode(envelope.get("payload"), field="payload")
    signature = _b64url_decode(envelope.get("signature"), field="signature")
    if len(payload_raw) > MAX_POLICY_BYTES or len(signature) != 64:
        raise LaunchPolicyError("启动策略签名长度无效")
    public_key = public_key_from_b64(public_key_b64)
    try:
        public_key.verify(signature, payload_raw)
    except InvalidSignature as exc:
        raise LaunchPolicyError("启动策略签名校验失败") from exc
    try:
        payload = json.loads(payload_raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise LaunchPolicyError("启动策略 payload 不是有效 JSON") from exc
    validate_policy_payload(payload)
    return payload


def make_policy_envelope(
    payload: Mapping[str, Any],
    private_key_b64: str,
    *,
    key_id: str = POLICY_KEY_ID,
) -> str:
    """供发布脚本使用：生成 JSON 信封。客户端不调用此函数。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    validate_policy_payload(payload)
    try:
        raw_key = base64.b64decode(str(private_key_b64), validate=True)
        key = Ed25519PrivateKey.from_private_bytes(raw_key)
    except Exception as exc:  # noqa: BLE001
        raise LaunchPolicyError("启动策略签名私钥无效") from exc
    raw = payload_bytes(payload)
    signature = key.sign(raw)
    envelope = {
        "format": POLICY_FORMAT,
        "schema": POLICY_SCHEMA,
        "key_id": key_id,
        "payload": _b64url_encode(raw),
        "signature": _b64url_encode(signature),
    }
    return json.dumps(envelope, ensure_ascii=False, indent=2) + "\n"


def _normalize_preference(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in BACKENDS else "exh"


def _rule_matches(rule: Mapping[str, Any], app_version: str) -> bool:
    match = rule.get("match") or {}
    current = parse_version(normalize_version(app_version))
    if "min_app_version" in match and current < parse_version(match["min_app_version"]):
        return False
    if "max_app_version" in match and current > parse_version(match["max_app_version"]):
        return False
    return True


def match_rule(payload: Mapping[str, Any] | None, app_version: str) -> dict[str, Any] | None:
    if not isinstance(payload, Mapping):
        return None
    rules = payload.get("rules")
    if not isinstance(rules, list):
        return None
    for rule in rules:
        if isinstance(rule, Mapping) and _rule_matches(rule, app_version):
            return dict(rule)
    return None


def resolve_launch_policy(
    *,
    payload: Mapping[str, Any] | None,
    app_version: str,
    preference: Any = "exh",
    override_revision: Any = None,
    override_rule_id: Any = None,
) -> dict[str, Any]:
    """按“本地偏好 + 已验证策略 + revision 例外”解析本次启动后端。"""
    pref = _normalize_preference(preference)
    revision = payload.get("revision") if isinstance(payload, Mapping) else None
    rule = match_rule(payload, app_version) if payload is not None else None
    base = {
        "preference": pref,
        "revision": revision if isinstance(revision, int) and not isinstance(revision, bool) else None,
        "rule_id": None,
        "action": None,
        "forced": False,
        "override_active": False,
        "effective_backend": pref,
        "notice": "",
        "notice_key": "",
        "reason": "",
    }
    if rule is None:
        return base
    base.update(
        {
            "rule_id": rule["id"],
            "action": rule["action"],
            "notice": rule["notice"],
            "reason": rule["reason"],
            "notice_key": f"{revision}:{rule['id']}",
        }
    )
    if rule["action"] in RESTORE_ACTIONS:
        return base
    # force_gfu
    base["forced"] = True
    override_active = (
        pref == "exh"
        and isinstance(revision, int)
        and not isinstance(revision, bool)
        and override_revision == revision
        and str(override_rule_id or "") == rule["id"]
    )
    base["override_active"] = bool(override_active)
    base["effective_backend"] = "exh" if override_active else "gfu"
    return base
