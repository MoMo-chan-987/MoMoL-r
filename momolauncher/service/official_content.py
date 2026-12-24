# -*- coding: utf-8 -*-
"""官方启动器内容（仅原神）：背景、活动横幅与官方资讯的公开接口拉取与缓存。

只读取米哈游官方启动器的公开内容接口，不携带账号 Cookie / 登录态；不涉及任何账号数据。
图片不落原始 CDN 地址到公开 feed：公开 feed 只给出本机 ``/api/official/media/<media_id>``，
原始地址保存在缓存目录内的私有登记表里，下载时按需校验并缓存。

安全边界：
* 只允许 https，且主机为 ``mihoyo.com`` / ``miyoushe.com`` 或其子域名；
* 不盲目跟随跳转：手动校验每一跳 Location，非官方目标直接拒绝；
* 只接受 image/webp、image/png、image/jpeg，内容类型、URL 扩展名与文件 magic 必须一致；
* 单张图片 ≤ 8 MiB，整个图片缓存 ≤ 64 MiB（按最近访问时间 LRU 淘汰，feed 更新后清理未引用图片）；
* 媒体 id 固定为 ``sha256(原始 URL)[:16]``，只允许 ``[0-9a-f]{16}``，不存在路径穿越。

缓存目录：``<data_dir>/official-content/``
* ``feed.json``：公开 feed 数据（原样可重建公开响应）+ ``media`` 私有登记表（media_id -> url/ext/content_type）；
* ``images/<media_id>.<ext>``：按需下载的图片，原子写入。
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.parse import urljoin, urlsplit

import httpx

from ..core.config import normalize_official_background, parse_bool, resolve_storage_path

# 官方接口：原神（国服）固定 launcher_id / game_id / language
LAUNCHER_ID = "jGHBHlcOq1"
GAME_ID = "1Z8W5NHUQb"
LANGUAGE = "zh-cn"
NEWS_URL = "https://ys.mihoyo.com/main/news"
BACKGROUNDS_URL = (
    "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getAllGameBasicInfo"
    f"?launcher_id={LAUNCHER_ID}&language={LANGUAGE}&game_id={GAME_ID}"
)
CONTENT_URL = (
    "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameContent"
    f"?launcher_id={LAUNCHER_ID}&game_id={GAME_ID}&language={LANGUAGE}"
)

# 普通浏览器 UA；不携带任何 Cookie。官方接口没有 token / 鉴权参数。
OFFICIAL_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
OFFICIAL_TIMEOUT_SECONDS = 8.0

FEED_TTL_SECONDS = 30 * 60
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_BANNERS = 5
MAX_POSTS_PER_TYPE = 4

CACHE_DIR_NAME = "official-content"
FEED_FILE_NAME = "feed.json"
IMAGE_DIR_NAME = "images"
MEDIA_ID_PATTERN = re.compile(r"[0-9a-f]{16}")
IMAGE_FILE_PATTERN = re.compile(r"([0-9a-f]{16})\.(webp|png|jpg)")

OFFICIAL_HOST_SUFFIXES = ("mihoyo.com", "miyoushe.com")
REDIRECT_STATUSES = (301, 302, 303, 307, 308)

# 只允许三种位图；扩展名一律规整成 webp / png / jpg（.jpeg 归入 jpg）
EXT_TO_CONTENT_TYPE = {"webp": "image/webp", "png": "image/png", "jpg": "image/jpeg"}
CONTENT_TYPE_TO_EXT = {"image/webp": "webp", "image/png": "png", "image/jpeg": "jpg"}
ALLOWED_URL_SUFFIXES = ("webp", "png", "jpg", "jpeg")

POST_TYPE_MAP = {
    "POST_TYPE_ACTIVITY": "activity",
    "POST_TYPE_ANNOUNCE": "announce",
    "POST_TYPE_INFO": "info",
}
POST_CATEGORIES = ("activity", "announce", "info")


class OfficialContentError(RuntimeError):
    """官方内容拉取 / 校验失败（消息中不带 URL，可直接写入日志）。"""


def media_id_for_url(url: str) -> str:
    """官方图片 URL 对应的稳定 media id：sha256(url)[:16]。"""
    return hashlib.sha256(str(url).encode("utf-8")).hexdigest()[:16]


def media_url(media_id: str) -> str:
    """公开 feed 使用的本机媒体地址（永不暴露原始 CDN 地址）。"""
    return f"/api/official/media/{media_id}"


def validate_official_url(url: Any) -> str:
    """校验官方内容地址：必须是 https、无账号信息、默认端口、mihoyo/miyoushe 官方域名。"""
    if not isinstance(url, str):
        raise OfficialContentError("官方地址格式无效")
    text = url.strip()
    if not text or len(text) > 4096:
        raise OfficialContentError("官方地址格式无效")
    if any(ord(ch) < 0x20 or ch.isspace() for ch in text) or "\\" in text:
        raise OfficialContentError("官方地址格式无效")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise OfficialContentError("官方地址格式无效") from exc
    if parts.scheme.lower() != "https":
        raise OfficialContentError("官方地址必须使用 https")
    if parts.username is not None or parts.password is not None:
        raise OfficialContentError("官方地址不能携带账号信息")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host or port not in (None, 443):
        raise OfficialContentError("官方地址格式无效")
    if not any(host == suffix or host.endswith("." + suffix) for suffix in OFFICIAL_HOST_SUFFIXES):
        raise OfficialContentError("仅允许访问米哈游官方域名")
    return text


def url_image_suffix(url: str) -> str:
    """URL 路径最后一段的扩展名（小写、不含点）；没有扩展名返回空串。"""
    try:
        path = urlsplit(url).path
    except ValueError:
        return ""
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1].strip().lower()


def validate_media_url(url: Any) -> str:
    """媒体地址校验：官方 https 地址 + 允许的位图扩展名（无扩展名留给 Content-Type 判定）。"""
    text = validate_official_url(url)
    suffix = url_image_suffix(text)
    if suffix and suffix not in ALLOWED_URL_SUFFIXES:
        raise OfficialContentError("不支持的官方图片格式")
    return text


def official_link(value: Any) -> str:
    """活动/新闻跳转链接：只接受官方 https 地址；缺失或非官方链接一律留空。"""
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        return validate_official_url(value)
    except OfficialContentError:
        return ""


def _normalize_content_type(value: Any) -> str:
    return str(value or "").split(";", 1)[0].strip().lower()


def _normalize_ext(value: Any) -> str:
    text = str(value or "").strip().lower().lstrip(".")
    if text == "jpeg":
        return "jpg"
    return text if text in EXT_TO_CONTENT_TYPE else ""


def detect_image_kind(data: bytes) -> str:
    """按文件头判断图片格式，返回 webp / png / jpg（不认识的返回空串）。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def _media_registry_entry(url: str) -> dict[str, str]:
    """私有媒体登记表条目；URL 没有可用扩展名时先留空，下载校验后回填。"""
    ext = _normalize_ext(url_image_suffix(url))
    return {
        "url": url,
        "ext": ext,
        "content_type": EXT_TO_CONTENT_TYPE.get(ext, ""),
    }


def _iso_utc(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: pathlib.Path, data: bytes) -> None:
    """同目录临时文件 + os.replace：写一半失败不会留下截断文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            try:
                os.fsync(file.fileno())
            except OSError:
                pass
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


class OfficialContent:
    """官方内容服务：feed 缓存、强制刷新、按需图片下载与缓存清理。

    ``config_provider`` 每次调用返回当前完整配置（WebApp 在 ``self.lock`` 下深拷贝）；
    ``client`` / ``clock`` 可注入，便于测试（默认 httpx.Client + time.time）。
    """

    def __init__(
        self,
        config_path: str | pathlib.Path,
        config_provider: Callable[[], Mapping[str, Any]],
        *,
        log: Callable[[str], None] | None = None,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
        ttl_seconds: float = FEED_TTL_SECONDS,
        max_cache_bytes: int = MAX_CACHE_BYTES,
        max_image_bytes: int = MAX_IMAGE_BYTES,
        timeout_seconds: float = OFFICIAL_TIMEOUT_SECONDS,
    ) -> None:
        self.config_path = pathlib.Path(config_path)
        self._config_provider = config_provider
        self._logger = log
        self._client = client
        self._transport = transport
        self._owned_client: httpx.Client | None = None
        self._clock = clock or time.time
        self.ttl_seconds = float(ttl_seconds)
        self.max_cache_bytes = int(max_cache_bytes)
        self.max_image_bytes = int(max_image_bytes)
        self.timeout_seconds = float(timeout_seconds)
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------
    def feed(self, *, force: bool = False) -> dict[str, Any]:
        """返回公开 feed。TTL 内直接用缓存；过期/强制时刷新，失败保留旧缓存。"""
        with self._lock:
            config = self._config_snapshot()
            enabled, selected = self._official_settings(config)
            if not enabled:
                # 禁用时既不读缓存也不联网
                return self._empty_payload(enabled=False, selected=selected)
            cache_dir = self._cache_dir(config)
            cache = self._read_cache(cache_dir)
            now = float(self._clock())
            if (
                cache is not None
                and not force
                and self._is_fresh(cache, now)
                and self._cache_has_banner_links(cache)
            ):
                return self._public_payload(cache, status="fresh", selected=selected)
            try:
                cache = self._refresh_locked(cache_dir)
                return self._public_payload(cache, status="fresh", selected=selected)
            except Exception as exc:  # noqa: BLE001 - 网络/解析/磁盘失败都不应让 feed 路由 500
                reason = self._describe_error(exc)
                if cache is not None:
                    self._log(f"stale: 官方内容刷新失败，继续使用缓存（{reason}）")
                    return self._public_payload(cache, status="stale", selected=selected)
                self._log(f"unavailable: 官方内容获取失败，且没有可用缓存（{reason}）")
                return self._empty_payload(enabled=True, selected=selected)

    def refresh(self) -> dict[str, Any]:
        """强制刷新（绕过 TTL）；失败时保留旧缓存并返回 stale。"""
        return self.feed(force=True)

    def get_media(self, media_id: str) -> tuple[bytes, str] | None:
        """按 media_id 读取图片；缓存未命中时按需下载。找不到/校验失败返回 None。"""
        if not isinstance(media_id, str) or not MEDIA_ID_PATTERN.fullmatch(media_id):
            return None
        with self._lock:
            config = self._config_snapshot()
            enabled, _selected = self._official_settings(config)
            if not enabled:
                return None
            cache_dir = self._cache_dir(config)
            cache = self._read_cache(cache_dir)
            if cache is None:
                return None
            registry = cache.get("media")
            if not isinstance(registry, dict):
                return None
            entry = registry.get(media_id)
            if not isinstance(entry, dict):
                return None
            try:
                return self._load_or_download_locked(cache_dir, cache, media_id, entry)
            except Exception:  # noqa: BLE001 - 图片不可用统一按 404 处理，不破坏缓存
                return None

    def clear_cache(self) -> None:
        """删除整个 official-content 缓存目录（feed + images），不改配置。"""
        with self._lock:
            config = self._config_snapshot()
            cache_dir = self._cache_dir(config)
            try:
                shutil.rmtree(cache_dir)
            except FileNotFoundError:
                pass

    def close(self) -> None:
        """关闭自己创建的 httpx 客户端（注入的客户端由调用方负责）。"""
        with self._lock:
            client, self._owned_client = self._owned_client, None
        if client is not None:
            client.close()

    # ------------------------------------------------------------------
    # 配置 / 路径
    # ------------------------------------------------------------------
    def _config_snapshot(self) -> Mapping[str, Any]:
        try:
            raw = self._config_provider()
        except Exception:  # noqa: BLE001
            return {}
        return raw if isinstance(raw, Mapping) else {}

    @staticmethod
    def _official_settings(config: Mapping[str, Any]) -> tuple[bool, str]:
        official = config.get("official")
        if not isinstance(official, Mapping):
            official = {}
        enabled = parse_bool(official.get("enabled", True))
        background = normalize_official_background(official.get("background", "auto"))
        return enabled, background

    def _cache_dir(self, config: Mapping[str, Any]) -> pathlib.Path:
        storage = config.get("storage")
        raw_data_dir = storage.get("data_dir") if isinstance(storage, Mapping) else None
        data_dir = str(raw_data_dir or "data")
        return resolve_storage_path(self.config_path, data_dir) / CACHE_DIR_NAME

    def _log(self, message: str) -> None:
        if self._logger is None:
            return
        try:
            self._logger(message)
        except Exception:  # noqa: BLE001 - 日志失败不能影响 feed
            pass

    @staticmethod
    def _describe_error(exc: Exception) -> str:
        if isinstance(exc, OfficialContentError):
            return str(exc) or "官方内容不可用"
        # 其它异常可能把 URL 写进 str(exc)，只记录类型，避免把地址带进日志
        return type(exc).__name__

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    def _get_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        if self._owned_client is None:
            kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(self.timeout_seconds),
                "follow_redirects": False,
                "headers": {"User-Agent": OFFICIAL_USER_AGENT},
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._owned_client = httpx.Client(**kwargs)
        return self._owned_client

    def _request_headers(self, accept: str) -> dict[str, str]:
        # 不设置 Cookie / Authorization，保证只读公开内容
        return {"User-Agent": OFFICIAL_USER_AGENT, "Accept": accept}

    def _redirect_target(self, current: str, response: httpx.Response, hop: int) -> str:
        if hop >= MAX_REDIRECTS:
            raise OfficialContentError("官方内容地址跳转次数过多")
        location = response.headers.get("location")
        if not location:
            raise OfficialContentError("官方内容地址跳转缺少目标")
        # 每一跳都重新校验：只允许跳到 https 官方域名，拒绝跳到第三方
        return validate_official_url(urljoin(current, location))

    def _fetch_json(self, url: str) -> dict[str, Any]:
        current = validate_official_url(url)
        client = self._get_client()
        headers = self._request_headers("application/json, text/plain, */*")
        for hop in range(MAX_REDIRECTS + 1):
            try:
                response = client.get(
                    current,
                    headers=headers,
                    follow_redirects=False,
                    timeout=self.timeout_seconds,
                )
            except httpx.HTTPError as exc:
                raise OfficialContentError("官方内容接口请求失败") from exc
            if response.status_code in REDIRECT_STATUSES:
                current = self._redirect_target(current, response, hop)
                continue
            if response.status_code != 200:
                raise OfficialContentError(f"官方内容接口返回异常（HTTP {response.status_code}）")
            if len(response.content) > MAX_JSON_BYTES:
                raise OfficialContentError("官方内容接口返回内容过大")
            try:
                payload = response.json()
            except ValueError as exc:
                raise OfficialContentError("官方内容接口返回的不是有效 JSON") from exc
            if not isinstance(payload, dict):
                raise OfficialContentError("官方内容接口返回格式异常")
            retcode = payload.get("retcode")
            if retcode is not None:
                try:
                    ok = int(retcode) == 0
                except (TypeError, ValueError):
                    ok = False
                if not ok:
                    raise OfficialContentError(f"官方内容接口返回错误（retcode={retcode}）")
            return payload
        raise OfficialContentError("官方内容接口跳转次数过多")

    def _download_image(self, url: str) -> tuple[bytes, str, str]:
        """下载并校验一张官方图片，返回 (bytes, ext, content_type)。"""
        current = validate_media_url(url)
        client = self._get_client()
        headers = self._request_headers("image/webp,image/png,image/jpeg;q=0.9,*/*;q=0.1")
        data = b""
        content_type = ""
        final_url = current
        for hop in range(MAX_REDIRECTS + 1):
            try:
                with client.stream(
                    "GET",
                    current,
                    headers=headers,
                    follow_redirects=False,
                    timeout=self.timeout_seconds,
                ) as response:
                    if response.status_code in REDIRECT_STATUSES:
                        current = self._redirect_target(current, response, hop)
                        continue
                    if response.status_code != 200:
                        raise OfficialContentError(f"官方图片请求异常（HTTP {response.status_code}）")
                    header_type = _normalize_content_type(response.headers.get("content-type"))
                    if header_type not in CONTENT_TYPE_TO_EXT:
                        raise OfficialContentError("不支持的官方图片类型")
                    raw_length = response.headers.get("content-length")
                    if raw_length:
                        try:
                            declared_length = int(raw_length)
                        except (TypeError, ValueError):
                            declared_length = 0
                        if declared_length > self.max_image_bytes:
                            raise OfficialContentError("官方图片超过大小限制")
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > self.max_image_bytes:
                            raise OfficialContentError("官方图片超过大小限制")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    content_type = header_type
                    final_url = current
                    break
            except httpx.HTTPError as exc:
                raise OfficialContentError("官方图片下载失败") from exc
        else:
            raise OfficialContentError("官方图片跳转次数过多")
        if not data:
            raise OfficialContentError("官方图片为空")
        detected = detect_image_kind(data)
        if not detected or detected != CONTENT_TYPE_TO_EXT.get(content_type):
            raise OfficialContentError("官方图片内容与类型不符")
        suffix = url_image_suffix(final_url)
        if suffix and _normalize_ext(suffix) != detected:
            raise OfficialContentError("官方图片扩展名与内容不符")
        return data, detected, content_type

    # ------------------------------------------------------------------
    # 解析官方响应
    # ------------------------------------------------------------------
    def _parse_backgrounds(self, payload: Mapping[str, Any]) -> tuple[list[dict[str, str]], dict[str, dict[str, str]]]:
        data = payload.get("data")
        if not isinstance(data, Mapping):
            raise OfficialContentError("官方背景数据格式异常")
        game_info_list = data.get("game_info_list")
        if not isinstance(game_info_list, list):
            raise OfficialContentError("官方背景数据格式异常")
        backgrounds: list[dict[str, str]] = []
        media: dict[str, dict[str, str]] = {}
        seen_ids: set[str] = set()
        for game_info in game_info_list:
            if not isinstance(game_info, Mapping):
                continue
            game = game_info.get("game")
            game_id = game.get("id") if isinstance(game, Mapping) else None
            # 只取原神条目；响应里缺少 game 信息时按请求已限定 game_id 处理
            if game_id not in (None, "", GAME_ID):
                continue
            raw_backgrounds = game_info.get("backgrounds")
            if not isinstance(raw_backgrounds, list):
                continue
            for raw in raw_backgrounds:
                if not isinstance(raw, Mapping):
                    continue
                # 只使用 background.url（视频背景这里也是封面图地址）；绝不使用 video.url
                background = raw.get("background")
                raw_url = background.get("url") if isinstance(background, Mapping) else None
                if not isinstance(raw_url, str) or not raw_url.strip():
                    continue
                try:
                    url = validate_media_url(raw_url.strip())
                except OfficialContentError:
                    continue
                media_id = media_id_for_url(url)
                background_id = str(raw.get("id") or "").strip() or media_id
                if background_id in seen_ids:
                    continue
                seen_ids.add(background_id)
                backgrounds.append({"id": background_id, "media_id": media_id})
                media[media_id] = _media_registry_entry(url)
        return backgrounds, media

    def _parse_content(
        self, payload: Mapping[str, Any]
    ) -> tuple[list[dict[str, str]], dict[str, dict[str, str]], dict[str, list[dict[str, str]]]]:
        data = payload.get("data")
        if not isinstance(data, Mapping):
            raise OfficialContentError("官方资讯数据格式异常")
        content = data.get("content")
        if not isinstance(content, Mapping):
            raise OfficialContentError("官方资讯数据格式异常")
        game = content.get("game")
        if isinstance(game, Mapping):
            game_id = game.get("id")
            if game_id not in (None, "", GAME_ID):
                raise OfficialContentError("官方资讯不是原神内容")
        raw_banners = content.get("banners", [])
        raw_posts = content.get("posts", [])
        if not isinstance(raw_banners, list) or not isinstance(raw_posts, list):
            raise OfficialContentError("官方资讯数据格式异常")

        banners: list[dict[str, str]] = []
        media: dict[str, dict[str, str]] = {}
        seen_banner_ids: set[str] = set()
        for raw in raw_banners:
            if len(banners) >= MAX_BANNERS:
                break
            if not isinstance(raw, Mapping):
                continue
            image = raw.get("image")
            raw_url = image.get("url") if isinstance(image, Mapping) else None
            if not isinstance(raw_url, str) or not raw_url.strip():
                continue
            try:
                url = validate_media_url(raw_url.strip())
            except OfficialContentError:
                continue
            raw_link = image.get("link") if isinstance(image, Mapping) else None
            link = official_link(raw_link)
            media_id = media_id_for_url(url)
            banner_id = str(raw.get("id") or "").strip() or media_id
            if banner_id in seen_banner_ids:
                continue
            seen_banner_ids.add(banner_id)
            banners.append({"id": banner_id, "media_id": media_id, "link": link})
            media[media_id] = _media_registry_entry(url)

        posts: dict[str, list[dict[str, str]]] = {key: [] for key in POST_CATEGORIES}
        for raw in raw_posts:
            if not isinstance(raw, Mapping):
                continue
            category = POST_TYPE_MAP.get(str(raw.get("type") or "").strip().upper())
            if category is None or len(posts[category]) >= MAX_POSTS_PER_TYPE:
                continue
            posts[category].append(
                {
                    "id": str(raw.get("id") or ""),
                    "title": str(raw.get("title") or ""),
                    "date": str(raw.get("date") or ""),
                    "link": official_link(raw.get("link")),
                }
            )
        return banners, media, posts

    def _refresh_locked(self, cache_dir: pathlib.Path) -> dict[str, Any]:
        backgrounds_payload = self._fetch_json(BACKGROUNDS_URL)
        content_payload = self._fetch_json(CONTENT_URL)
        backgrounds, background_media = self._parse_backgrounds(backgrounds_payload)
        banners, banner_media, posts = self._parse_content(content_payload)
        media = {**background_media, **banner_media}
        now = float(self._clock())
        cache: dict[str, Any] = {
            "version": 1,
            "fetched_at": _iso_utc(now),
            "fetched_at_ts": now,
            "backgrounds": backgrounds,
            "banners": banners,
            "posts": posts,
            "media": media,
        }
        try:
            self._write_feed_file(cache_dir, cache)
        except OSError as exc:
            raise OfficialContentError("官方内容缓存写入失败") from exc
        # feed 原子替换成功后再清理旧图；清理失败不影响本次刷新结果
        try:
            self._prune_images_locked(cache_dir, self._referenced_media_ids(cache))
        except OSError:
            pass
        self._log(
            f"refreshed: 背景 {len(backgrounds)}，横幅 {len(banners)}，"
            f"帖子 {sum(len(items) for items in posts.values())}"
        )
        return cache

    # ------------------------------------------------------------------
    # 缓存读取 / 写入
    # ------------------------------------------------------------------
    def _read_cache(self, cache_dir: pathlib.Path) -> dict[str, Any] | None:
        path = cache_dir / FEED_FILE_NAME
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(loaded, dict):
            return None
        if not isinstance(loaded.get("backgrounds"), list):
            return None
        if not isinstance(loaded.get("banners"), list):
            return None
        if not isinstance(loaded.get("posts"), dict):
            return None
        if not isinstance(loaded.get("media"), dict):
            return None
        return loaded

    def _write_feed_file(self, cache_dir: pathlib.Path, cache: Mapping[str, Any]) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / IMAGE_DIR_NAME).mkdir(parents=True, exist_ok=True)
        raw = json.dumps(cache, ensure_ascii=False, indent=2).encode("utf-8")
        _atomic_write(cache_dir / FEED_FILE_NAME, raw)

    def _is_fresh(self, cache: Mapping[str, Any], now: float) -> bool:
        timestamp = cache.get("fetched_at_ts")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            return False
        return (now - float(timestamp)) < self.ttl_seconds

    @staticmethod
    def _cache_has_banner_links(cache: Mapping[str, Any]) -> bool:
        """旧版缓存不含横幅跳转链接；即使仍在 TTL 内也刷新一次，失败再回落为 stale。"""
        banners = cache.get("banners") or []
        return all(isinstance(item, Mapping) and "link" in item for item in banners)

    @staticmethod
    def _referenced_media_ids(cache: Mapping[str, Any]) -> set[str]:
        referenced: set[str] = set()
        for key in ("backgrounds", "banners"):
            items = cache.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, Mapping):
                    media_id = str(item.get("media_id") or "")
                    if media_id:
                        referenced.add(media_id)
        return referenced

    # ------------------------------------------------------------------
    # 公开 feed 组装
    # ------------------------------------------------------------------
    def _empty_payload(self, *, enabled: bool, selected: str) -> dict[str, Any]:
        return {
            "ok": True,
            "enabled": bool(enabled),
            "status": "unavailable",
            "fetched_at": None,
            "backgrounds": [],
            "banners": [],
            "posts": {key: [] for key in POST_CATEGORIES},
            "selected_background": selected,
            "effective_background": None,
            "background_missing": False,
            "news_url": NEWS_URL,
        }

    def _public_payload(self, cache: Mapping[str, Any], *, status: str, selected: str) -> dict[str, Any]:
        backgrounds: list[dict[str, str]] = []
        for item in cache.get("backgrounds") or []:
            if not isinstance(item, Mapping):
                continue
            media_id = str(item.get("media_id") or "")
            background_id = str(item.get("id") or media_id)
            if not MEDIA_ID_PATTERN.fullmatch(media_id) or not background_id:
                continue
            backgrounds.append({"id": background_id, "media_id": media_id, "url": media_url(media_id)})

        banners: list[dict[str, str]] = []
        for item in cache.get("banners") or []:
            if not isinstance(item, Mapping):
                continue
            media_id = str(item.get("media_id") or "")
            banner_id = str(item.get("id") or media_id)
            if not MEDIA_ID_PATTERN.fullmatch(media_id) or not banner_id:
                continue
            banners.append(
                {
                    "id": banner_id,
                    "media_id": media_id,
                    "url": media_url(media_id),
                    "link": official_link(item.get("link")),
                }
            )

        raw_posts = cache.get("posts") if isinstance(cache.get("posts"), Mapping) else {}
        posts: dict[str, list[dict[str, str]]] = {}
        for key in POST_CATEGORIES:
            raw_items = raw_posts.get(key) if isinstance(raw_posts, Mapping) else []
            items: list[dict[str, str]] = []
            if isinstance(raw_items, list):
                for raw in raw_items:
                    if not isinstance(raw, Mapping):
                        continue
                    items.append(
                        {
                            "id": str(raw.get("id") or ""),
                            "title": str(raw.get("title") or ""),
                            "date": str(raw.get("date") or ""),
                            "link": official_link(raw.get("link")),
                        }
                    )
            posts[key] = items

        background_ids = [item["id"] for item in backgrounds]
        background_missing = False
        if selected != "auto" and selected in background_ids:
            effective_background: str | None = selected
        elif background_ids:
            effective_background = background_ids[0]
            # 只有真的回退到了最新背景（列表非空且所选 id 不在其中）才算 missing
            background_missing = selected != "auto"
        else:
            effective_background = None

        fetched_at = cache.get("fetched_at")
        if not isinstance(fetched_at, str) or not fetched_at:
            timestamp = cache.get("fetched_at_ts")
            if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
                fetched_at = _iso_utc(float(timestamp))
            else:
                fetched_at = None

        return {
            "ok": True,
            "enabled": True,
            "status": status,
            "fetched_at": fetched_at,
            "backgrounds": backgrounds,
            "banners": banners,
            "posts": posts,
            "selected_background": selected,
            "effective_background": effective_background,
            "background_missing": background_missing,
            "news_url": NEWS_URL,
        }

    # ------------------------------------------------------------------
    # 图片缓存（按需下载 / 校验 / LRU）
    # ------------------------------------------------------------------
    def _load_or_download_locked(
        self,
        cache_dir: pathlib.Path,
        cache: dict[str, Any],
        media_id: str,
        entry: dict[str, Any],
    ) -> tuple[bytes, str] | None:
        images_dir = cache_dir / IMAGE_DIR_NAME
        cached = self._find_cached_image(images_dir, media_id, entry)
        if cached is not None:
            path, ext, registry_mismatch = cached
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            if data and len(data) <= self.max_image_bytes and detect_image_kind(data) == ext:
                if registry_mismatch:
                    entry["ext"] = ext
                    entry["content_type"] = EXT_TO_CONTENT_TYPE[ext]
                    try:
                        self._write_feed_file(cache_dir, cache)
                    except OSError:
                        pass
                self._touch(path)
                self._enforce_cache_limit_locked(cache_dir)
                return data, EXT_TO_CONTENT_TYPE[ext]
            # 缓存文件损坏/超限：丢弃后重新下载
            try:
                path.unlink()
            except OSError:
                pass

        raw_url = entry.get("url")
        if not isinstance(raw_url, str) or not raw_url:
            return None
        try:
            data, ext, content_type = self._download_image(raw_url)
        except Exception:  # noqa: BLE001 - 下载/校验失败按不可用处理，不写坏缓存
            return None
        path = images_dir / f"{media_id}.{ext}"
        try:
            _atomic_write(path, data)
        except OSError:
            return None
        self._touch(path)
        entry["ext"] = ext
        entry["content_type"] = content_type
        try:
            self._write_feed_file(cache_dir, cache)
        except OSError:
            # 图片本身已写好；登记表回填失败下次会按文件重新识别，不影响本次返回
            pass
        try:
            self._enforce_cache_limit_locked(cache_dir)
        except OSError:
            pass
        return data, content_type

    def _find_cached_image(
        self,
        images_dir: pathlib.Path,
        media_id: str,
        entry: Mapping[str, Any],
    ) -> tuple[pathlib.Path, str, bool] | None:
        registry_ext = _normalize_ext(entry.get("ext"))
        candidates = [registry_ext] if registry_ext else []
        candidates.extend(ext for ext in ("webp", "png", "jpg") if ext not in candidates)
        for ext in candidates:
            path = images_dir / f"{media_id}.{ext}"
            try:
                if path.is_file():
                    return path, ext, ext != registry_ext
            except OSError:
                continue
        return None

    def _touch(self, path: pathlib.Path) -> None:
        """把访问时间写入 mtime，作为 LRU 依据（测试注入时钟时也保持确定性）。"""
        stamp = float(self._clock())
        try:
            os.utime(path, (stamp, stamp))
        except OSError:
            pass

    def _image_entries(self, images_dir: pathlib.Path) -> list[tuple[pathlib.Path, int, float]]:
        entries: list[tuple[pathlib.Path, int, float]] = []
        try:
            children = list(images_dir.iterdir())
        except OSError:
            return entries
        for path in children:
            if not IMAGE_FILE_PATTERN.fullmatch(path.name):
                continue
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except OSError:
                continue
            entries.append((path, int(stat.st_size), float(stat.st_mtime)))
        return entries

    def _evict_lru(self, entries: list[tuple[pathlib.Path, int, float]]) -> None:
        total = sum(size for _path, size, _mtime in entries)
        if total <= self.max_cache_bytes:
            return
        # 最近访问时间最早的最先淘汰；mtime 相同按文件名稳定排序
        entries.sort(key=lambda item: (item[2], item[0].name))
        for path, size, _mtime in entries:
            if total <= self.max_cache_bytes:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total -= size

    def _enforce_cache_limit_locked(self, cache_dir: pathlib.Path) -> None:
        self._evict_lru(self._image_entries(cache_dir / IMAGE_DIR_NAME))

    def _prune_images_locked(self, cache_dir: pathlib.Path, referenced_ids: set[str]) -> None:
        """feed 更新后：删掉不再引用的图片、残留临时文件，并执行 64 MiB LRU 上限。"""
        images_dir = cache_dir / IMAGE_DIR_NAME
        if not images_dir.is_dir():
            return
        for path in list(images_dir.iterdir()):
            try:
                if not path.is_file():
                    continue
                name = path.name
                if name.startswith(".") and name.endswith(".tmp"):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue
                match = IMAGE_FILE_PATTERN.fullmatch(name)
                # 缓存目录归官方内容独占：不在新 feed 引用里的文件（含旧版本残留）一并清掉
                if not match or match.group(1) not in referenced_ids:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            except OSError:
                continue
        self._enforce_cache_limit_locked(cache_dir)
