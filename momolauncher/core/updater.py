# -*- coding: utf-8 -*-
"""GitHub Releases 更新检查（只做提示，不自动下载 / 安装）。

MoMoLauncher 的更新源是公开仓库 ``MoMo-chan-987/MoMoL-r`` 的 GitHub Release：

* 只读取 ``releases/latest``（GitHub 已排除 draft / prerelease）；
* 语义版本比较 ``vMAJOR.MINOR.PATCH``，``has_update = latest > current``；
* 检查结果交给 Web 控制台 / CLI 展示，用户自行前往 Release 页面下载安装包；
* 旧版的 git / GHCR / Docker 自更新、镜像加速与推送提醒已全部移除。

本模块不落盘、不修改任何文件，也不执行任何安装动作。
"""

from __future__ import annotations

import os
import re
import html
import xml.etree.ElementTree as ET
from typing import Any, Mapping

import httpx

from .. import __version__

GITHUB_OWNER = "MoMo-chan-987"
GITHUB_REPO_NAME = "MoMoL-r"
GITHUB_REPO = f"{GITHUB_OWNER}/{GITHUB_REPO_NAME}"
GITHUB_BRANCH = "main"
RELEASE_URL = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_ATOM_URL = f"https://github.com/{GITHUB_REPO}/releases.atom"

GITHUB_API_HEADERS = {
    "User-Agent": "MoMoLauncher-Updater",
    "Accept": "application/vnd.github+json",
}

# 检查 GitHub API 用短超时，网络不通时尽快失败，不阻塞页面
RELEASE_REQUEST_TIMEOUT = 10.0
RELEASE_CONNECT_TIMEOUT = 5.0

# Release 说明只保留纯文本的前若干字符
RELEASE_NOTES_MAX_CHARS = 1500

# 下载地址优先选安装包（文件名含这些关键字），否则任选一个 .exe，再没有就回落到 Release 页面
INSTALLER_NAME_HINTS = ("setup", "installer", "安装")

_VERSION_RE = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_VERSION_SEARCH_RE = re.compile(r"[vV]?(\d+)\.(\d+)\.(\d+)")
# 版本号采用「月日 + 当日修订序号」：例如 12241、12242（2026-12-24 的第 0/1 版）。
_DATE_VERSION_RE = re.compile(r"^[vV]?(\d{5,7})(?:[-+].*)?$")
_DATE_VERSION_SEARCH_RE = re.compile(r"[vV](\d{5,7})(?!\d)")


class UpdateError(RuntimeError):
    """检查更新失败（网络 / API / Release 数据异常）；message 可直接展示给用户。"""


def parse_version(value: Any) -> tuple[int, int, int]:
    """解析版本号：日期式 ``12241``（→ ``(12241, 0, 0)``）或旧式 ``v1.2.3``。

    无法识别时抛 :class:`UpdateError`。
    """

    text = str(value or "").strip()
    match = _VERSION_RE.match(text)
    if match:
        return int(match.group(1)), int(match.group(2)), int(match.group(3))
    date_match = _DATE_VERSION_RE.match(text)
    if date_match:
        return int(date_match.group(1)), 0, 0
    raise UpdateError(f"无法识别的版本号: {text or '（空）'}")


def normalize_version(value: Any) -> str:
    """把 ``v12241`` / ``12241`` 规整成 ``12241``，旧式 ``v0.2.0`` 规整成 ``0.2.0``；非法时仅去前缀展示。"""

    text = str(value or "").strip()
    match = _VERSION_RE.match(text)
    if match:
        return ".".join(match.groups())
    date_match = _DATE_VERSION_RE.match(text)
    if date_match:
        return date_match.group(1)
    return text.lstrip("vV")


def get_current_version() -> str:
    """当前应用版本，取 ``momolauncher.__version__``。"""

    return normalize_version(__version__)


def local_version_info() -> dict[str, str]:
    """``/api/update/status`` 的 local 字段：版本、运行模式（桌面壳 / 浏览器）与仓库。"""

    return {
        "version": get_current_version(),
        "mode": "desktop" if os.environ.get("MOMOLAUNCHER_DESKTOP") == "1" else "browser",
        "repo": GITHUB_REPO,
    }


def _extract_version(*candidates: Any) -> str:
    for value in candidates:
        text = str(value or "").strip()
        if not text:
            continue
        match = _VERSION_RE.match(text)
        if match:
            return normalize_version(text)
        date_match = _DATE_VERSION_RE.match(text)
        if date_match:
            return date_match.group(1)
        # 兼容 tag 不是纯版本号的情况，例如 name="MoMoLauncher v12242"
        search = _VERSION_SEARCH_RE.search(text)
        if search:
            return ".".join(search.groups())
        date_search = _DATE_VERSION_SEARCH_RE.search(text)
        if date_search:
            return date_search.group(1)
    return ""


def _plain_notes(body: Any) -> str:
    """Release body 取纯文本前若干字符；去掉首尾空白，超长截断并加省略号。"""

    text = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > RELEASE_NOTES_MAX_CHARS:
        return text[: RELEASE_NOTES_MAX_CHARS - 1].rstrip() + "…"
    return text


def _select_download_url(assets: Any, fallback: str) -> str:
    """从 Release assets 里选下载地址：优先安装包 .exe，其次任意 .exe，没有则回落 html_url。"""

    if not isinstance(assets, list):
        return fallback
    candidates: list[tuple[int, int, str]] = []
    for index, asset in enumerate(assets):
        if not isinstance(asset, Mapping):
            continue
        url = str(asset.get("browser_download_url") or asset.get("url") or "").strip()
        name = str(asset.get("name") or "").strip()
        if not url or not name.lower().endswith(".exe"):
            continue
        lowered = name.lower()
        priority = 0 if any(hint in lowered for hint in INSTALLER_NAME_HINTS) else 1
        candidates.append((priority, index, url))
    if not candidates:
        return fallback
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


def _select_checksum_url(assets: Any) -> str:
    """从 Release assets 里找 ``SHA256SUMS.txt``（一键更新必须用它校验安装包）。"""

    if not isinstance(assets, list):
        return ""
    for asset in assets:
        if not isinstance(asset, Mapping):
            continue
        name = str(asset.get("name") or "").strip()
        lowered = name.lower()
        if lowered not in {"sha256sums.txt", "sha256sums", "sha256sum.txt"} and not lowered.startswith("sha256sums"):
            continue
        url = str(asset.get("browser_download_url") or asset.get("url") or "").strip()
        if url:
            return url
    return ""


def parse_release(payload: Mapping[str, Any], current_version: str | None = None) -> dict[str, Any]:
    """把 GitHub ``releases/latest`` 响应整理成契约里的 ``check`` 结构。

    ``latest`` 为去掉 v 前缀的版本号；``published_at`` 保留 GitHub 返回的 ISO 字符串；
    ``published`` 表示该 Release 已正式发布（非 draft / prerelease）。
    """

    if not isinstance(payload, Mapping):
        raise UpdateError("检查更新失败：GitHub Release 数据格式异常")
    tag = str(payload.get("tag_name") or "").strip()
    name = str(payload.get("name") or "").strip()
    latest = _extract_version(tag, name)
    if not latest:
        raise UpdateError(f"无法识别最新 Release 的版本号: {tag or name or '（空）'}")
    current = normalize_version(current_version if current_version is not None else get_current_version())
    latest_tuple = parse_version(latest)
    current_tuple = parse_version(current)
    has_update = latest_tuple > current_tuple

    # 理论上 tag 总是存在；缺失时用版本号拼一个兜底链接
    fallback_url = f"https://github.com/{GITHUB_REPO}/releases/tag/{tag or f'v{latest}'}"
    html_url = str(payload.get("html_url") or "").strip() or fallback_url
    release_name = name or f"{GITHUB_REPO_NAME} v{latest}"
    download_url = _select_download_url(payload.get("assets"), html_url)
    checksum_url = _select_checksum_url(payload.get("assets"))
    draft = bool(payload.get("draft"))
    prerelease = bool(payload.get("prerelease"))
    published_at = str(payload.get("published_at") or payload.get("created_at") or "").strip()
    return {
        "has_update": has_update,
        "current": current,
        "latest": latest,
        "release_name": release_name,
        "published_at": published_at,
        "html_url": html_url,
        # 旧 UI 同时用 html_url / release_url，这里保持一致
        "release_url": html_url,
        "download_url": download_url,
        # 仅安装版一键更新使用；API 限流回退到 Atom 时为空（此时只能手动下载）
        "checksum_url": checksum_url,
        "notes": _plain_notes(payload.get("body")),
        "published": not draft and not prerelease,
    }


def fetch_latest_release(timeout: float | None = None) -> dict[str, Any]:
    """请求 GitHub ``releases/latest``；任何失败都转成带中文提示的 :class:`UpdateError`。"""

    effective_timeout = RELEASE_REQUEST_TIMEOUT if timeout is None else max(float(timeout), 1.0)
    try:
        response = httpx.get(
            LATEST_RELEASE_API,
            headers=dict(GITHUB_API_HEADERS),
            timeout=httpx.Timeout(
                effective_timeout,
                connect=min(RELEASE_CONNECT_TIMEOUT, effective_timeout),
            ),
            follow_redirects=True,
        )
    except httpx.TimeoutException as exc:
        raise UpdateError("检查更新超时：无法连接 GitHub，请检查网络后重试") from exc
    except httpx.HTTPError as exc:
        raise UpdateError(f"检查更新失败：无法连接 GitHub（{exc}）") from exc
    except OSError as exc:
        raise UpdateError(f"检查更新失败：无法连接 GitHub（{exc}）") from exc

    status = int(getattr(response, "status_code", 0) or 0)
    headers = getattr(response, "headers", None) or {}
    if status == 404:
        raise UpdateError("尚未找到已发布的 Release：仓库可能还没有发布正式版本")
    if status in (403, 429) and str(headers.get("x-ratelimit-remaining", "")).strip() == "0":
        # API 匿名限额很低；被限流时退回公开的 releases.atom（不消耗 API 配额）。
        try:
            return _fetch_latest_release_atom(effective_timeout)
        except UpdateError:
            raise UpdateError("GitHub API 访问频率受限，请稍后再试")
    if status == 429:
        try:
            return _fetch_latest_release_atom(effective_timeout)
        except UpdateError:
            raise UpdateError("GitHub API 请求过于频繁，请稍后再试")
    if status >= 400:
        raise UpdateError(f"检查更新失败：GitHub 返回 HTTP {status}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise UpdateError("检查更新失败：GitHub 返回的数据不是 JSON") from exc
    if not isinstance(payload, dict):
        raise UpdateError("检查更新失败：GitHub Release 数据格式异常")
    return payload


def _plain_atom_text(value: Any) -> str:
    """把 Atom entry 的 HTML 内容转为纯文本（仅用于更新说明展示）。"""

    text = str(value or "")
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h[1-6]>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    return html.unescape(text).strip()


def _parse_atom_release(xml_text: str) -> dict[str, Any]:
    """解析公开的 releases.atom，返回兼容 ``parse_release`` 的 payload。

    Atom 不提供 Release assets。由于本项目每个 Release 的资产名固定，这里按版本号补出
    同一 Release 的安装包与 ``SHA256SUMS.txt`` 地址（``github.com/.../releases/download/v<latest>/…``），
    使 GitHub API 被限流时安装版仍能一键更新；若资产实际缺失，下载会失败并退回手动下载。
    """

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise UpdateError("检查更新失败：GitHub Release feed 格式异常") from exc
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("a:entry", ns):
        title = entry.findtext("a:title", default="", namespaces=ns)
        updated = entry.findtext("a:updated", default="", namespaces=ns)
        content = entry.findtext("a:content", default="", namespaces=ns)
        link_el = entry.find("a:link", ns)
        href = str(link_el.get("href") if link_el is not None else "").strip()
        tag = ""
        if "/releases/tag/" in href:
            tag = href.rsplit("/releases/tag/", 1)[-1].strip("/")
        version = _extract_version(tag, title)
        if not version:
            continue
        tag_name = tag or f"v{version}"
        asset_base = f"https://github.com/{GITHUB_REPO}/releases/download/v{version}/"
        assets = [
            {
                "name": f"MoMoLauncher-Setup-{version}.exe",
                "browser_download_url": asset_base + f"MoMoLauncher-Setup-{version}.exe",
            },
            {"name": "SHA256SUMS.txt", "browser_download_url": asset_base + "SHA256SUMS.txt"},
        ]
        return {
            "tag_name": tag_name,
            "name": html.unescape(title).strip(),
            "html_url": href or f"https://github.com/{GITHUB_REPO}/releases/tag/{tag}",
            "body": _plain_atom_text(content),
            "published_at": updated,
            "assets": assets,
            "draft": False,
            "prerelease": False,
        }
    raise UpdateError("尚未找到已发布的 Release：仓库可能还没有发布正式版本")


def _fetch_latest_release_atom(timeout: float) -> dict[str, Any]:
    try:
        response = httpx.get(
            RELEASES_ATOM_URL,
            headers={"User-Agent": "MoMoLauncher-Updater", "Accept": "application/atom+xml"},
            timeout=httpx.Timeout(timeout, connect=min(RELEASE_CONNECT_TIMEOUT, timeout)),
            follow_redirects=True,
        )
    except httpx.TimeoutException as exc:
        raise UpdateError("检查更新超时：无法连接 GitHub，请检查网络后重试") from exc
    except (httpx.HTTPError, OSError) as exc:
        raise UpdateError(f"检查更新失败：无法连接 GitHub（{exc}）") from exc
    status = int(getattr(response, "status_code", 0) or 0)
    if status >= 400:
        raise UpdateError(f"检查更新失败：GitHub Release feed 返回 HTTP {status}")
    try:
        return _parse_atom_release(getattr(response, "text", ""))
    except UpdateError:
        raise


def check_for_updates(current_version: str | None = None) -> dict[str, Any]:
    """检查新仓库最新 Release，返回 ``check`` 结构（不联网以外无副作用）。"""

    payload = fetch_latest_release()
    return parse_release(payload, current_version=current_version)


def format_check_message(check: Mapping[str, Any]) -> str:
    """生成状态栏里的一句话：``发现新版本 v12242`` / ``当前已是最新版本``。"""

    if check.get("has_update"):
        return f"发现新版本 v{check.get('latest')}"
    return "当前已是最新版本"


def build_manual_update_guide(check: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``POST /api/update/apply`` 的返回：不安装、不重启，只给出 Release / 下载地址。"""

    release_url = RELEASE_URL
    download_url = RELEASE_URL
    if isinstance(check, Mapping):
        release_url = str(check.get("release_url") or check.get("html_url") or RELEASE_URL) or RELEASE_URL
        download_url = str(check.get("download_url") or release_url) or release_url
    return {
        "manual": True,
        "release_url": release_url,
        "download_url": download_url,
        "message": "请前往 GitHub Release 下载新版本",
    }
