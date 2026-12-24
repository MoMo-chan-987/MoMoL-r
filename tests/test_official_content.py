# -*- coding: utf-8 -*-
"""Gate B 官方内容后端测试：配置 / feed 缓存 / 图片校验 / 本机路由 / game_path_valid。

全部离线：``httpx.MockTransport`` 模拟官方接口与 CDN 图片，不访问真实网络。
"""

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import os
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import yaml

from momolauncher.core import desktop as desktoplib
from momolauncher.core.config import (
    DEFAULT_CONFIG,
    load_config,
    normalize_config,
    preserve_official_settings,
    save_config,
    validate_official_background,
)
from momolauncher.service import official_content as oc
from momolauncher.service import web as web_mod
from momolauncher.service.official_content import OfficialContent
from momolauncher.service.web import WebApp

ROOT = pathlib.Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
WEBP_MAGIC = b"RIFF\x24\x00\x00\x00WEBP"
JPG_MAGIC = b"\xff\xd8\xff\xe0"
WEBP_BYTES = WEBP_MAGIC + b"official-webp-payload"
PNG_BYTES = PNG_MAGIC + b"official-png-payload"
JPG_BYTES = JPG_MAGIC + b"official-jpeg-payload"

BG_URLS = [
    "https://launcher-webstatic.mihoyo.com/launcher-public/2026/12/24/bg-one.webp",
    "https://launcher-webstatic.mihoyo.com/launcher-public/2026/12/23/bg-two.webp",
    "https://webstatic.mihoyo.com/ys/event/bg-three.png",
    "https://launcher-webstatic.miyoushe.com/launcher-public/bg-four.jpg",
]
BG_IDS = ["bg-1", "bg-2", "bg-3", "bg-4"]
BN_URLS = [
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-one.webp",
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-two.webp",
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-three.png",
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-four.jpg",
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-five.png",
    "https://launcher-webstatic.mihoyo.com/launcher-public/banners/banner-six.webp",
]
BN_IDS = ["bn-1", "bn-2", "bn-3", "bn-4", "bn-5"]
IMAGE_BY_URL = {
    BG_URLS[0]: (WEBP_BYTES, "image/webp"),
    BG_URLS[1]: (WEBP_BYTES, "image/webp"),
    BG_URLS[2]: (PNG_BYTES, "image/png"),
    BG_URLS[3]: (JPG_BYTES, "image/jpeg"),
    BN_URLS[0]: (WEBP_BYTES, "image/webp"),
    BN_URLS[1]: (WEBP_BYTES, "image/webp"),
    BN_URLS[2]: (PNG_BYTES, "image/png"),
    BN_URLS[3]: (JPG_BYTES, "image/jpeg"),
    BN_URLS[4]: (PNG_BYTES, "image/png"),
    BN_URLS[5]: (WEBP_BYTES, "image/webp"),
}

FAILURE_MODES = (
    "backgrounds-http-503",
    "content-http-404",
    "retcode-nonzero",
    "content-invalid-json",
    "backgrounds-bad-shape",
    "content-bad-shape",
    "connect-error",
    "redirect-to-foreign",
)


def iso_utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


def media_id_for(url: str) -> str:
    return oc.media_id_for_url(url)


def backgrounds_payload(urls=None, *, ids=None, with_invalid: bool = True) -> dict:
    urls = list(BG_URLS if urls is None else urls)
    ids = list(ids) if ids is not None else [f"bg-{index + 1}" for index in range(len(urls))]
    entries = []
    for index, (background_id, url) in enumerate(zip(ids, urls)):
        entries.append(
            {
                "id": background_id,
                # 视频背景的 background.url 是封面图；video.url 是 .webm，绝不能被当成图片
                "background": {"url": url, "link": "", "login_state_in_link": False},
                "icon": {"url": "https://launcher-webstatic.mihoyo.com/launcher-public/icon-only.png"},
                "video": {"url": "https://launcher-webstatic.mihoyo.com/launcher-public/video-only.webm"},
                "type": "BACKGROUND_TYPE_VIDEO" if index == 0 else "BACKGROUND_TYPE_UNSPECIFIED",
            }
        )
    games = [{"game": {"id": oc.GAME_ID, "biz": "hk4e_cn"}, "backgrounds": entries}]
    if with_invalid:
        games[0]["backgrounds"].extend(
            [
                {"id": "bad-http", "background": {"url": "http://launcher-webstatic.mihoyo.com/bad.webp"}},
                {"id": "bad-host", "background": {"url": "https://evil.example/bad.webp"}},
                {"id": "bad-suffix", "background": {"url": "https://launcher-webstatic.mihoyo.com/bad.webp.evil"}},
                {"id": "bad-lookalike", "background": {"url": "https://mihoyo.com.evil.example/bad.webp"}},
                {"id": "bad-svg", "background": {"url": "https://launcher-webstatic.mihoyo.com/bad.svg"}},
                {"id": "bad-missing", "background": {"url": ""}},
            ]
        )
        games.append(
            {
                "game": {"id": "OTHERGAME", "biz": "other"},
                "backgrounds": [
                    {"id": "other-game", "background": {"url": "https://launcher-webstatic.mihoyo.com/other.webp"}}
                ],
            }
        )
    return {"retcode": 0, "message": "OK", "data": {"game_info_list": games}}


def content_payload() -> dict:
    banners = []
    for banner_id, url in [
        ("bn-1", BN_URLS[0]),
        ("bn-bad", "http://launcher-webstatic.mihoyo.com/banners/http-only.webp"),
        ("bn-2", BN_URLS[1]),
        ("bn-3", BN_URLS[2]),
        ("bn-4", BN_URLS[3]),
        ("bn-5", BN_URLS[4]),
        ("bn-6", BN_URLS[5]),
        ("bn-svg", "https://launcher-webstatic.mihoyo.com/banners/svg.svg"),
    ]:
        banners.append(
            {
                "id": banner_id,
                "image": {
                    "url": url,
                    "link": "https://www.miyoushe.com/ys/article/1",
                    "login_state_in_link": False,
                },
                "i18n_identifier": "",
            }
        )
    posts = []
    for index in range(1, 6):
        posts.append(
            {
                "id": f"act-{index}",
                "type": "POST_TYPE_ACTIVITY",
                "title": f"活动标题{index}",
                "link": f"https://www.miyoushe.com/ys/article/8100000{index}",
                "date": f"12/{index:02d}",
                "login_state_in_link": False,
                "i18n_identifier": "",
            }
        )
        if index <= 4:
            posts.append(
                {
                    "id": f"ann-{index}",
                    "type": "POST_TYPE_ANNOUNCE",
                    "title": f"公告标题{index}",
                    "link": f"https://www.miyoushe.com/ys/article/8200000{index}",
                    "date": f"12/{index:02d}",
                    "login_state_in_link": False,
                    "i18n_identifier": "",
                }
            )
        posts.append(
            {
                "id": f"info-{index}",
                "type": "POST_TYPE_INFO",
                "title": f"资讯标题{index}",
                "link": f"https://www.miyoushe.com/ys/article/8300000{index}",
                "date": f"12/{index:02d}",
                "login_state_in_link": False,
                "i18n_identifier": "",
            }
        )
    posts.append({"id": "unknown-1", "type": "POST_TYPE_OTHER", "title": "未知类型", "link": "", "date": ""})
    posts.append("not-a-dict")
    return {
        "retcode": 0,
        "message": "OK",
        "data": {
            "content": {
                "game": {"id": oc.GAME_ID, "biz": "hk4e_cn"},
                "language": "zh-cn",
                "banners": banners,
                "posts": posts,
                "social_media_list": [],
            }
        },
    }


class FakeOfficialServer:
    """按 URL 路由的官方接口/图片替身；记录每个请求供断言。"""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.backgrounds = backgrounds_payload()
        self.content = content_payload()
        self.images = dict(IMAGE_BY_URL)
        self.backgrounds_override: object = None
        self.content_override: object = None
        self.image_overrides: dict[str, object] = {}
        self.redirects: dict[str, str] = {}

    def api_request_count(self) -> int:
        return sum(str(request.url) in (oc.BACKGROUNDS_URL, oc.CONTENT_URL) for request in self.requests)

    def image_request_count(self) -> int:
        return sum(str(request.url) not in (oc.BACKGROUNDS_URL, oc.CONTENT_URL) for request in self.requests)

    @staticmethod
    def _resolve(override: object, default: httpx.Response) -> httpx.Response:
        if override is None:
            return default
        if isinstance(override, Exception):
            raise override
        if isinstance(override, httpx.Response):
            return override
        if isinstance(override, dict):
            return httpx.Response(200, json=override)
        if callable(override):
            return override()
        raise TypeError(f"不支持的 mock 响应: {override!r}")

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.redirects:
            return httpx.Response(302, headers={"Location": self.redirects[url]})
        if url == oc.BACKGROUNDS_URL:
            return self._resolve(self.backgrounds_override, httpx.Response(200, json=self.backgrounds))
        if url == oc.CONTENT_URL:
            return self._resolve(self.content_override, httpx.Response(200, json=self.content))
        if url in self.image_overrides:
            return self._resolve(self.image_overrides[url], httpx.Response(404))
        if url in self.images:
            data, content_type = self.images[url]
            return httpx.Response(200, content=data, headers={"Content-Type": content_type})
        return httpx.Response(404)


def reset_failure(server: FakeOfficialServer) -> None:
    server.backgrounds_override = None
    server.content_override = None
    server.image_overrides.clear()
    server.redirects.clear()


def apply_failure(server: FakeOfficialServer, mode: str) -> None:
    reset_failure(server)
    if mode == "backgrounds-http-503":
        server.backgrounds_override = httpx.Response(503)
    elif mode == "content-http-404":
        server.content_override = httpx.Response(404)
    elif mode == "retcode-nonzero":
        server.backgrounds_override = {"retcode": -1, "message": "bad"}
    elif mode == "content-invalid-json":
        server.content_override = httpx.Response(
            200, content=b"{not-json", headers={"Content-Type": "application/json"}
        )
    elif mode == "backgrounds-bad-shape":
        server.backgrounds_override = {"retcode": 0, "data": {"game_info_list": "not-a-list"}}
    elif mode == "content-bad-shape":
        server.content_override = {"retcode": 0, "data": {"content": []}}
    elif mode == "connect-error":
        server.backgrounds_override = httpx.ConnectError("boom")
    elif mode == "redirect-to-foreign":
        server.redirects[oc.BACKGROUNDS_URL] = "https://evil.example/feed.json"
    else:  # pragma: no cover - 测试自身防呆
        raise AssertionError(mode)


# ---------------------------------------------------------------------------
# 配置：默认值 / 规整 / 严格校验 / 示例文件
# ---------------------------------------------------------------------------
class OfficialConfigTests(unittest.TestCase):
    def test_default_config_has_official(self):
        self.assertEqual(DEFAULT_CONFIG["official"], {"enabled": True, "background": "auto"})
        cfg: dict = {}
        normalize_config(cfg)
        self.assertEqual(cfg["official"], {"enabled": True, "background": "auto"})

    def test_normalize_official_enabled_uses_parse_bool(self):
        cases = [
            ({}, True),
            ({"enabled": True}, True),
            ({"enabled": False}, False),
            ({"enabled": "true"}, True),
            ({"enabled": "1"}, True),
            ({"enabled": "false"}, False),
            ({"enabled": "0"}, False),
            ({"enabled": "off"}, False),
            ({"enabled": "no"}, False),
            ({"enabled": ""}, False),
        ]
        for section, expected in cases:
            with self.subTest(section=section):
                cfg = {"official": section}
                normalize_config(cfg)
                self.assertIs(cfg["official"]["enabled"], expected)

    def test_normalize_official_background_falls_back_to_auto(self):
        for raw in ("", "  ", "bad id", "a" * 65, "背景", "a.b", "auto!", "https://x"):
            with self.subTest(raw=raw):
                cfg = {"official": {"background": raw}}
                normalize_config(cfg)
                self.assertEqual(cfg["official"]["background"], "auto")
        for raw, expected in (
            ("auto", "auto"),
            (" auto ", "auto"),
            ("bg_1", "bg_1"),
            ("bg-2", "bg-2"),
            ("A" * 64, "A" * 64),
            (" 3citmgCMOP ", "3citmgCMOP"),
        ):
            with self.subTest(raw=raw):
                cfg = {"official": {"background": raw}}
                normalize_config(cfg)
                self.assertEqual(cfg["official"]["background"], expected)

    def test_normalize_official_drops_unknown_fields_and_handles_non_dict(self):
        cfg = {"official": {"enabled": "0", "background": "bg_1", "extra": True}}
        normalize_config(cfg)
        self.assertEqual(cfg["official"], {"enabled": False, "background": "bg_1"})
        for raw in ("bad", [], 3, None):
            with self.subTest(raw=raw):
                cfg = {"official": raw}
                normalize_config(cfg)
                self.assertEqual(cfg["official"], {"enabled": True, "background": "auto"})

    def test_validate_official_background_is_strict(self):
        self.assertEqual(validate_official_background("auto"), "auto")
        self.assertEqual(validate_official_background(" bg-2 "), "bg-2")
        self.assertEqual(validate_official_background("A" * 64), "A" * 64)
        for bad in ("", "   ", "bad id", "a" * 65, "a.b", "背景", None, 123, {"id": "x"}, "auto!"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "背景"):
                    validate_official_background(bad)

    def test_preserve_official_settings_copies_server_value(self):
        old = {"official": {"enabled": False, "background": "bg-7"}, "enable": True}
        new = {"official": {"enabled": True, "background": "hacked"}, "enable": False}
        preserve_official_settings(old, new)
        self.assertEqual(new["official"], {"enabled": False, "background": "bg-7"})
        self.assertIs(new["enable"], False)
        new2 = {"official": {"enabled": False, "background": "auto"}}
        preserve_official_settings({}, new2)
        self.assertEqual(new2["official"], {"enabled": True, "background": "auto"})
        # 旧值本身不合法时按 normalize 规则收敛
        new3 = {}
        preserve_official_settings({"official": {"enabled": "0", "background": "bad id"}}, new3)
        self.assertEqual(new3["official"], {"enabled": False, "background": "auto"})

    def test_config_example_has_official_section(self):
        text = (ROOT / "config.example.yaml").read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        self.assertEqual(data["official"], DEFAULT_CONFIG["official"])
        self.assertIn("official:", text)
        self.assertIn("background: auto", text)
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "config.yaml"
            path.write_text(text, encoding="utf-8")
            loaded = load_config(path)
        self.assertEqual(loaded["official"], {"enabled": True, "background": "auto"})


# ---------------------------------------------------------------------------
# 纯函数：地址白名单 / magic / 常量
# ---------------------------------------------------------------------------
class OfficialUrlTests(unittest.TestCase):
    def test_official_url_allowlist(self):
        allowed = [
            "https://mihoyo.com/a.webp",
            "https://launcher-webstatic.mihoyo.com/a.webp",
            "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/x",
            "https://www.miyoushe.com/ys/a.png",
            "https://sub.miyoushe.com/a.jpg",
            "https://launcher-webstatic.mihoyo.com:443/a.webp",
        ]
        for url in allowed:
            with self.subTest(url=url):
                self.assertEqual(oc.validate_official_url(url), url)
        rejected = [
            "http://launcher-webstatic.mihoyo.com/a.webp",
            "https://evil.example/a.webp",
            "https://mihoyo.com.evil.example/a.webp",
            "https://evil-mihoyo.com/a.webp",
            "https://notmihoyo.com/a.webp",
            "https://launcher-webstatic.mihoyo.com@evil.example/a.webp",
            "https://user:pass@launcher-webstatic.mihoyo.com/a.webp",
            "https://launcher-webstatic.mihoyo.com:8443/a.webp",
            "javascript:alert(1)",
            "//launcher-webstatic.mihoyo.com/a.webp",
            "https:///a.webp",
            "https://[::1]/a.webp",
            "ftp://launcher-webstatic.mihoyo.com/a.webp",
            "",
            "   ",
        ]
        for url in rejected:
            with self.subTest(url=url):
                with self.assertRaises(oc.OfficialContentError):
                    oc.validate_official_url(url)

    def test_media_url_extension_allowlist(self):
        for url in (
            "https://launcher-webstatic.mihoyo.com/a.webp",
            "https://launcher-webstatic.mihoyo.com/a.png",
            "https://launcher-webstatic.mihoyo.com/a.jpg",
            "https://launcher-webstatic.mihoyo.com/a.jpeg",
            "https://launcher-webstatic.mihoyo.com/a.webp?x=1",
            "https://launcher-webstatic.mihoyo.com/cover-without-extension",
        ):
            with self.subTest(url=url):
                self.assertEqual(oc.validate_media_url(url), url)
        for url in (
            "https://launcher-webstatic.mihoyo.com/a.svg",
            "https://launcher-webstatic.mihoyo.com/a.gif",
            "https://launcher-webstatic.mihoyo.com/a.html",
            "https://launcher-webstatic.mihoyo.com/a.webp.evil",
            "https://evil.example/a.webp",
            "http://launcher-webstatic.mihoyo.com/a.webp",
        ):
            with self.subTest(url=url):
                with self.assertRaises(oc.OfficialContentError):
                    oc.validate_media_url(url)

    def test_image_magic_detection(self):
        self.assertEqual(oc.detect_image_kind(PNG_BYTES), "png")
        self.assertEqual(oc.detect_image_kind(JPG_BYTES), "jpg")
        self.assertEqual(oc.detect_image_kind(WEBP_BYTES), "webp")
        self.assertEqual(oc.detect_image_kind(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"), "")
        self.assertEqual(oc.detect_image_kind(b"GIF89a" + b"x" * 16), "")
        self.assertEqual(oc.detect_image_kind(b"RIFF\x00\x00\x00\x00WAVEfmt "), "")
        self.assertEqual(oc.detect_image_kind(b""), "")

    def test_endpoint_constants_and_limits(self):
        self.assertEqual(oc.NEWS_URL, "https://ys.mihoyo.com/main/news")
        self.assertIn("hyp-api.mihoyo.com/hyp/hyp-connect/api/getAllGameBasicInfo", oc.BACKGROUNDS_URL)
        self.assertIn("hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameContent", oc.CONTENT_URL)
        for url in (oc.BACKGROUNDS_URL, oc.CONTENT_URL):
            self.assertIn("launcher_id=jGHBHlcOq1", url)
            self.assertIn("game_id=1Z8W5NHUQb", url)
            self.assertIn("language=zh-cn", url)
        self.assertEqual(oc.FEED_TTL_SECONDS, 30 * 60)
        self.assertEqual(oc.MAX_CACHE_BYTES, 64 * 1024 * 1024)
        self.assertEqual(oc.MAX_IMAGE_BYTES, 8 * 1024 * 1024)
        self.assertEqual(media_id_for(BG_URLS[0]), hashlib.sha256(BG_URLS[0].encode("utf-8")).hexdigest()[:16])
        self.assertEqual(len(media_id_for(BG_URLS[0])), 16)


# ---------------------------------------------------------------------------
# feed / 缓存 / 媒体：使用 MockTransport 的离线用例
# ---------------------------------------------------------------------------
class _OfficialCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["update"]["check_on_start"] = False
        self.config["storage"]["data_dir"] = "data"
        normalize_config(self.config)
        save_config(self.config_path, self.config)
        self.server = FakeOfficialServer()
        self.client = httpx.Client(transport=httpx.MockTransport(self.server.handler))
        self.addCleanup(self.client.close)
        self.now = [NOW]
        self.logs: list[str] = []
        self.official = OfficialContent(
            self.config_path,
            lambda: self.config,
            log=self.logs.append,
            client=self.client,
            clock=lambda: self.now[0],
        )
        self.addCleanup(self.official.close)

    @property
    def cache_dir(self) -> pathlib.Path:
        return self.root / "data" / "official-content"

    def advance(self, seconds: float) -> None:
        self.now[0] += seconds

    def image_files(self) -> list[str]:
        images_dir = self.cache_dir / "images"
        if not images_dir.is_dir():
            return []
        return sorted(path.name for path in images_dir.iterdir())

    def read_cache(self) -> dict:
        return json.loads((self.cache_dir / "feed.json").read_text(encoding="utf-8"))


class OfficialFeedTests(_OfficialCase):
    def test_feed_shape_parsing_and_private_registry(self):
        feed = self.official.feed()
        self.assertEqual(
            set(feed),
            {
                "ok", "enabled", "status", "fetched_at", "backgrounds", "banners", "posts",
                "selected_background", "effective_background", "background_missing", "news_url",
            },
        )
        self.assertIs(feed["ok"], True)
        self.assertIs(feed["enabled"], True)
        self.assertEqual(feed["status"], "fresh")
        self.assertEqual(feed["fetched_at"], iso_utc(NOW))
        self.assertEqual(feed["news_url"], oc.NEWS_URL)
        self.assertEqual(feed["selected_background"], "auto")
        self.assertEqual(feed["effective_background"], "bg-1")
        self.assertIs(feed["background_missing"], False)

        # 背景：4 个合法 https 条目（HTTP / 外域 / SVG / 其它游戏 / 空 URL 全部被过滤）；绝不用 video.url
        self.assertEqual([item["id"] for item in feed["backgrounds"]], BG_IDS)
        self.assertEqual([item["media_id"] for item in feed["backgrounds"]], [media_id_for(url) for url in BG_URLS])
        self.assertEqual(
            [item["url"] for item in feed["backgrounds"]],
            [f"/api/official/media/{media_id_for(url)}" for url in BG_URLS],
        )
        for item in feed["backgrounds"]:
            self.assertEqual(set(item), {"id", "media_id", "url"})
            self.assertNotIn("http", item["url"])
        # 横幅：首个 5 个合法 image.url（跳过 HTTP 非法项，截断第 6 个）
        self.assertEqual([item["id"] for item in feed["banners"]], BN_IDS)
        self.assertEqual([item["media_id"] for item in feed["banners"]], [media_id_for(url) for url in BN_URLS[:5]])
        for item in feed["banners"]:
            self.assertEqual(set(item), {"id", "media_id", "url", "link"})
            self.assertEqual(item["link"], "https://www.miyoushe.com/ys/article/1")
            self.assertNotIn("http", item["url"])

        # 帖子：每类前 4 条，保留 id/title/date/link，按类型分桶且保持原顺序
        posts = feed["posts"]
        self.assertEqual(set(posts), {"activity", "announce", "info"})
        self.assertEqual([len(posts[key]) for key in ("activity", "announce", "info")], [4, 4, 4])
        self.assertEqual(
            posts["activity"][0],
            {
                "id": "act-1",
                "title": "活动标题1",
                "date": "12/01",
                "link": "https://www.miyoushe.com/ys/article/81000001",
            },
        )
        self.assertEqual([item["id"] for item in posts["activity"]], ["act-1", "act-2", "act-3", "act-4"])
        self.assertEqual([item["id"] for item in posts["announce"]], ["ann-1", "ann-2", "ann-3", "ann-4"])
        self.assertEqual([item["id"] for item in posts["info"]], ["info-1", "info-2", "info-3", "info-4"])
        for items in posts.values():
            for item in items:
                self.assertEqual(set(item), {"id", "title", "date", "link"})

        # 公开 feed 不含原始 CDN 地址 / video.url / icon.url / 被过滤条目
        public_text = json.dumps(feed, ensure_ascii=False)
        for needle in ("bg-one.webp", "bg-three.png", "banner-one.webp", "icon-only.png", "video-only.webm", "bad.svg", "other.webp"):
            self.assertNotIn(needle, public_text)

        # 缓存：feed.json + images 目录；私有登记表只存在于缓存文件
        cache_file = self.cache_dir / "feed.json"
        self.assertTrue(cache_file.is_file())
        self.assertTrue((self.cache_dir / "images").is_dir())
        cache = self.read_cache()
        self.assertEqual(cache["fetched_at_ts"], NOW)
        expected_media = {media_id_for(url) for url in BG_URLS + BN_URLS[:5]}
        self.assertEqual(set(cache["media"]), expected_media)
        for url in BG_URLS + BN_URLS[:5]:
            entry = cache["media"][media_id_for(url)]
            self.assertEqual(entry["url"], url)
            self.assertTrue(entry["ext"])
            self.assertTrue(entry["content_type"])
        self.assertEqual(cache["media"][media_id_for(BG_URLS[0])]["ext"], "webp")
        self.assertEqual(cache["media"][media_id_for(BG_URLS[2])], {"url": BG_URLS[2], "ext": "png", "content_type": "image/png"})
        self.assertEqual(cache["media"][media_id_for(BG_URLS[3])], {"url": BG_URLS[3], "ext": "jpg", "content_type": "image/jpeg"})
        cache_text = cache_file.read_text(encoding="utf-8")
        self.assertNotIn("video-only.webm", cache_text)
        self.assertNotIn("icon-only.png", cache_text)
        self.assertNotIn("bad.svg", cache_text)

        # 只请求两个接口；不携带 Cookie，使用普通浏览器 UA；图片尚未下载
        self.assertEqual(self.server.api_request_count(), 2)
        self.assertEqual(self.server.image_request_count(), 0)
        api_requests = [r for r in self.server.requests if str(r.url) in (oc.BACKGROUNDS_URL, oc.CONTENT_URL)]
        self.assertEqual([str(r.url) for r in api_requests], [oc.BACKGROUNDS_URL, oc.CONTENT_URL])
        for request in api_requests:
            self.assertEqual(request.method, "GET")
            self.assertNotIn("cookie", request.headers)
            self.assertNotIn("authorization", request.headers)
            self.assertIn("Mozilla/5.0", request.headers.get("user-agent", ""))
        self.assertTrue(any(message.startswith("refreshed:") for message in self.logs))
        self.assertTrue(all("mihoyo.com" not in message and "http" not in message for message in self.logs))

    def test_banner_links_are_carried_and_only_official_https_links_survive(self):
        payload = copy.deepcopy(self.server.content)
        raw_banners = payload["data"]["content"]["banners"]
        raw_banners[0]["image"]["link"] = "javascript:alert(1)"
        raw_banners[2]["image"]["link"] = "https://evil.example/ys/article/2"
        raw_banners[3]["image"]["link"] = "http://www.miyoushe.com/ys/article/3"
        raw_banners[4]["image"]["link"] = "https://www.miyoushe.com/ys/article/4"
        raw_banners[5]["image"].pop("link", None)
        raw_posts = payload["data"]["content"]["posts"]
        raw_posts[0]["link"] = "javascript:alert(1)"
        raw_posts[3]["link"] = "https://www.miyoushe.com/ys/article/valid"
        self.server.content = payload

        feed = self.official.feed()
        self.assertEqual(
            [item["link"] for item in feed["banners"]],
            ["", "", "", "https://www.miyoushe.com/ys/article/4", ""],
        )
        self.assertEqual(feed["posts"]["activity"][0]["link"], "")
        self.assertEqual(feed["posts"]["activity"][1]["link"], "https://www.miyoushe.com/ys/article/valid")
        cached = self.read_cache()
        self.assertEqual(
            [item.get("link") for item in cached["banners"]],
            ["", "", "", "https://www.miyoushe.com/ys/article/4", ""],
        )

    def test_legacy_cache_without_banner_links_refreshes_within_ttl_and_falls_back_if_offline(self):
        first = self.official.feed()
        self.assertEqual(len(first["banners"]), 5)
        cache_file = self.cache_dir / "feed.json"
        cache = self.read_cache()
        for item in cache["banners"]:
            item.pop("link", None)
        cache_file.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.server.api_request_count(), 2)

        refreshed = self.official.feed()
        self.assertEqual(self.server.api_request_count(), 4)
        self.assertEqual(refreshed["status"], "fresh")
        self.assertEqual(refreshed["banners"][0]["link"], "https://www.miyoushe.com/ys/article/1")

        for item in cache["banners"]:
            item.pop("link", None)
        cache_file.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        self.server.content_override = httpx.Response(503)
        stale = self.official.feed()
        self.assertEqual(stale["status"], "stale")
        self.assertEqual([item["link"] for item in stale["banners"]], [""] * 5)

    def test_fresh_cache_within_ttl_and_refresh_at_boundary(self):
        first = self.official.feed()
        self.assertEqual(first["status"], "fresh")
        self.assertEqual(self.server.api_request_count(), 2)
        self.advance(29 * 60)
        # 服务端内容变化不影响未过期缓存
        self.server.backgrounds = backgrounds_payload([BG_URLS[1]], ids=["new-only"], with_invalid=False)
        second = self.official.feed()
        self.assertEqual(second["status"], "fresh")
        self.assertEqual(second["backgrounds"], first["backgrounds"])
        self.assertEqual(self.server.api_request_count(), 2)
        # 恰好 30 分钟：过期，重新拉取
        self.advance(60)
        third = self.official.feed()
        self.assertEqual(third["status"], "fresh")
        self.assertEqual([item["id"] for item in third["backgrounds"]], ["new-only"])
        self.assertEqual(third["fetched_at"], iso_utc(NOW + 30 * 60))
        self.assertEqual(self.server.api_request_count(), 4)
        # 新时间点之后 1799 秒仍新鲜，1800 秒刷新
        self.advance(1799)
        self.assertEqual(self.official.feed()["status"], "fresh")
        self.assertEqual(self.server.api_request_count(), 4)
        self.advance(1)
        self.assertEqual(self.official.feed()["status"], "fresh")
        self.assertEqual(self.server.api_request_count(), 6)

    def test_stale_cache_kept_when_refresh_fails(self):
        first = self.official.feed()
        cache_file = self.cache_dir / "feed.json"
        original_cache = cache_file.read_bytes()
        for mode in FAILURE_MODES:
            with self.subTest(mode=mode):
                apply_failure(self.server, mode)
                self.advance(2001)
                feed = self.official.feed()
                self.assertIs(feed["ok"], True)
                self.assertIs(feed["enabled"], True)
                self.assertEqual(feed["status"], "stale")
                self.assertEqual(feed["fetched_at"], iso_utc(NOW))
                self.assertEqual(feed["backgrounds"], first["backgrounds"])
                self.assertEqual(feed["banners"], first["banners"])
                self.assertEqual(feed["posts"], first["posts"])
                self.assertEqual(feed["effective_background"], "bg-1")
                self.assertEqual(cache_file.read_bytes(), original_cache)
                self.assertTrue(any(message.startswith("stale:") for message in self.logs))
                self.assertFalse(any("evil.example" in str(r.url) for r in self.server.requests))
                reset_failure(self.server)
        # 网络恢复后重新刷新成功
        feed = self.official.feed()
        self.assertEqual(feed["status"], "fresh")
        self.assertGreater(feed["fetched_at"], first["fetched_at"])
        self.assertEqual(feed["backgrounds"], first["backgrounds"])

    def test_force_refresh_bypasses_ttl_and_failure_keeps_stale(self):
        self.official.feed()
        self.advance(5)
        self.server.backgrounds = backgrounds_payload([BG_URLS[1], BG_URLS[2]], ids=["bg-two", "bg-three"], with_invalid=False)
        count = self.server.api_request_count()
        refreshed = self.official.refresh()
        self.assertEqual(refreshed["status"], "fresh")
        self.assertEqual([item["id"] for item in refreshed["backgrounds"]], ["bg-two", "bg-three"])
        self.assertEqual(refreshed["effective_background"], "bg-two")
        self.assertEqual(refreshed["fetched_at"], iso_utc(NOW + 5))
        self.assertEqual(self.server.api_request_count(), count + 2)

        apply_failure(self.server, "backgrounds-http-503")
        stale = self.official.refresh()
        self.assertEqual(stale["status"], "stale")
        self.assertEqual([item["id"] for item in stale["backgrounds"]], ["bg-two", "bg-three"])
        self.assertEqual(stale["fetched_at"], iso_utc(NOW + 5))
        reset_failure(self.server)

    def test_unavailable_without_cache_for_every_failure_mode(self):
        for mode in FAILURE_MODES:
            with self.subTest(mode=mode):
                reset_failure(self.server)
                self.official.clear_cache()
                self.now[0] = NOW
                apply_failure(self.server, mode)
                feed = self.official.feed()
                self.assertEqual(
                    feed,
                    {
                        "ok": True,
                        "enabled": True,
                        "status": "unavailable",
                        "fetched_at": None,
                        "backgrounds": [],
                        "banners": [],
                        "posts": {"activity": [], "announce": [], "info": []},
                        "selected_background": "auto",
                        "effective_background": None,
                        "background_missing": False,
                        "news_url": oc.NEWS_URL,
                    },
                )
                self.assertFalse((self.cache_dir / "feed.json").exists())
                self.assertTrue(any(message.startswith("unavailable:") for message in self.logs))
                self.assertFalse(any("evil.example" in str(r.url) for r in self.server.requests))
        reset_failure(self.server)

    def test_selected_background_effective_and_missing_fallback(self):
        self.official.feed()
        count = self.server.api_request_count()
        self.config["official"]["background"] = "bg-2"
        feed = self.official.feed()
        self.assertEqual((feed["selected_background"], feed["effective_background"], feed["background_missing"]), ("bg-2", "bg-2", False))
        self.config["official"]["background"] = "bg-missing"
        feed = self.official.feed()
        self.assertEqual((feed["selected_background"], feed["effective_background"], feed["background_missing"]), ("bg-missing", "bg-1", True))
        self.assertEqual(feed["status"], "fresh")
        self.config["official"]["background"] = "auto"
        feed = self.official.feed()
        self.assertEqual((feed["selected_background"], feed["effective_background"], feed["background_missing"]), ("auto", "bg-1", False))
        self.config["official"]["background"] = "bg-4"
        feed = self.official.feed()
        self.assertEqual((feed["selected_background"], feed["effective_background"], feed["background_missing"]), ("bg-4", "bg-4", False))
        self.assertEqual(self.server.api_request_count(), count)

    def test_disabled_does_not_read_cache_or_network(self):
        feed = self.official.feed()
        known_media_id = feed["backgrounds"][0]["media_id"]
        self.config["official"] = {"enabled": False, "background": "bg-2"}
        cache_file = self.cache_dir / "feed.json"
        original_cache = cache_file.read_bytes()
        count = len(self.server.requests)
        with patch.object(self.official, "_read_cache", side_effect=AssertionError("禁用时不应读缓存")), patch.object(
            self.official, "_fetch_json", side_effect=AssertionError("禁用时不应联网")
        ):
            disabled = self.official.feed()
            self.assertEqual(self.official.refresh(), disabled)
            self.assertIsNone(self.official.get_media(known_media_id))
        self.assertEqual(
            disabled,
            {
                "ok": True,
                "enabled": False,
                "status": "unavailable",
                "fetched_at": None,
                "backgrounds": [],
                "banners": [],
                "posts": {"activity": [], "announce": [], "info": []},
                "selected_background": "bg-2",
                "effective_background": None,
                "background_missing": False,
                "news_url": oc.NEWS_URL,
            },
        )
        self.assertEqual(len(self.server.requests), count)
        self.assertTrue(cache_file.is_file())
        self.assertEqual(cache_file.read_bytes(), original_cache)

        # 清空缓存后再启用：重新联网拉取
        self.official.clear_cache()
        self.assertFalse(self.cache_dir.exists())
        self.config["official"] = {"enabled": True, "background": "bg-2"}
        enabled = self.official.feed()
        self.assertEqual(enabled["status"], "fresh")
        self.assertEqual(enabled["effective_background"], "bg-2")
        self.assertEqual(self.server.api_request_count(), 4)
        self.assertEqual(self.official.get_media(known_media_id), (WEBP_BYTES, "image/webp"))

    def test_bad_cache_file_recovers_or_returns_unavailable(self):
        self.official.feed()
        cache_file = self.cache_dir / "feed.json"
        cache_file.write_text("{broken", encoding="utf-8")
        self.advance(10)
        recovered = self.official.feed()
        self.assertEqual(recovered["status"], "fresh")
        self.assertEqual(len(recovered["backgrounds"]), 4)
        self.assertEqual(self.server.api_request_count(), 4)
        self.assertEqual(self.read_cache()["fetched_at_ts"], NOW + 10)

        cache_file.write_text("still-not-json", encoding="utf-8")
        apply_failure(self.server, "content-http-404")
        self.advance(2000)
        unavailable = self.official.feed()
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertEqual(unavailable["backgrounds"], [])
        self.assertEqual(self.server.api_request_count(), 6)
        reset_failure(self.server)
        fresh = self.official.feed()
        self.assertEqual(fresh["status"], "fresh")
        self.assertEqual(self.server.api_request_count(), 8)

    def test_cache_uses_configured_absolute_data_dir(self):
        absolute = self.root / "custom-data"
        self.config["storage"]["data_dir"] = str(absolute)
        feed = self.official.feed()
        self.assertEqual(feed["status"], "fresh")
        self.assertTrue((absolute / "official-content" / "feed.json").is_file())
        self.assertFalse((self.root / "data" / "official-content" / "feed.json").exists())

    def test_clear_cache_is_idempotent_and_refetches(self):
        self.official.feed()
        known_media_id = self.official.feed()["backgrounds"][0]["media_id"]
        self.assertEqual(self.official.get_media(known_media_id), (WEBP_BYTES, "image/webp"))
        self.assertTrue(self.cache_dir.exists())
        self.official.clear_cache()
        self.assertFalse(self.cache_dir.exists())
        self.official.clear_cache()  # 不存在也不报错
        self.assertEqual(self.config["official"], {"enabled": True, "background": "auto"})
        feed = self.official.feed()
        self.assertEqual(feed["status"], "fresh")
        self.assertEqual(self.server.api_request_count(), 4)

    def test_concurrent_feed_and_media_use_one_fetch(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            feeds = list(pool.map(lambda _index: self.official.feed(), range(6)))
        self.assertTrue(all(feed["status"] == "fresh" for feed in feeds))
        self.assertEqual(self.server.api_request_count(), 2)

        media_id = feeds[0]["backgrounds"][0]["media_id"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _index: self.official.get_media(media_id), range(6)))
        self.assertEqual(results, [(WEBP_BYTES, "image/webp")] * 6)
        self.assertEqual(self.server.image_request_count(), 1)


class OfficialMediaTests(_OfficialCase):
    def test_media_requires_existing_feed(self):
        self.assertIsNone(self.official.get_media("0123456789abcdef"))
        self.assertEqual(len(self.server.requests), 0)

    def test_media_downloads_on_demand_and_serves_correct_types(self):
        feed = self.official.feed()
        self.assertEqual(self.server.image_request_count(), 0)
        expected = [
            (feed["backgrounds"][0], WEBP_BYTES, "image/webp", "webp"),
            (feed["backgrounds"][2], PNG_BYTES, "image/png", "png"),
            (feed["backgrounds"][3], JPG_BYTES, "image/jpeg", "jpg"),
        ]
        count = self.server.image_request_count()
        for item, body, content_type, ext in expected:
            with self.subTest(item=item["id"]):
                before = self.server.image_request_count()
                result = self.official.get_media(item["media_id"])
                self.assertEqual(result, (body, content_type))
                self.assertEqual(self.server.image_request_count(), before + 1)
                self.assertTrue((self.cache_dir / "images" / f"{item['media_id']}.{ext}").is_file())
                self.assertEqual(self.read_cache()["media"][item["media_id"]]["ext"], ext)
                self.assertEqual(self.read_cache()["media"][item["media_id"]]["content_type"], content_type)
                # 二次访问命中本地缓存，不再下载
                self.assertEqual(self.official.get_media(item["media_id"]), (body, content_type))
                self.assertEqual(self.server.image_request_count(), before + 1)
        self.assertEqual(self.server.image_request_count(), count + 3)
        image_requests = [r for r in self.server.requests if str(r.url) in BG_URLS]
        self.assertEqual({str(r.url) for r in image_requests}, {BG_URLS[0], BG_URLS[2], BG_URLS[3]})
        for request in image_requests:
            self.assertNotIn("cookie", request.headers)
            self.assertNotIn("authorization", request.headers)
            self.assertIn("Mozilla/5.0", request.headers.get("user-agent", ""))

        # 非法 / 未知 media_id 一律 404 且不触发网络 / 不触碰文件
        before = len(self.server.requests)
        for bad in (
            "",
            "..",
            "../config.yaml",
            "../../config.yaml",
            "0123456789abcde",
            "0123456789abcdef0",
            "0123456789abcdeg",
            "0123456789ABCDEF",
            "0123456789abcdef/..",
            "0123456789abcdef.webp",
            "0123456789abcdef\n",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(self.official.get_media(bad))
        self.assertIsNone(self.official.get_media("ffffffffffffffff"))
        self.assertEqual(len(self.server.requests), before)

    def test_extensionless_and_jpeg_urls_backfill_registry(self):
        noext = "https://launcher-webstatic.mihoyo.com/launcher-public/cover-without-extension"
        jpeg = "https://launcher-webstatic.mihoyo.com/launcher-public/cover-two.jpeg"
        self.server.backgrounds = backgrounds_payload([noext, jpeg], ids=["cover-a", "cover-b"], with_invalid=False)
        self.server.images[noext] = (PNG_BYTES, "image/png")
        self.server.images[jpeg] = (JPG_BYTES, "image/jpeg")
        feed = self.official.feed()
        first_id = feed["backgrounds"][0]["media_id"]
        second_id = feed["backgrounds"][1]["media_id"]
        cache = self.read_cache()
        self.assertEqual(cache["media"][first_id], {"url": noext, "ext": "", "content_type": ""})
        self.assertEqual(cache["media"][second_id], {"url": jpeg, "ext": "jpg", "content_type": "image/jpeg"})

        self.assertEqual(self.official.get_media(first_id), (PNG_BYTES, "image/png"))
        self.assertTrue((self.cache_dir / "images" / f"{first_id}.png").is_file())
        self.assertEqual(self.read_cache()["media"][first_id], {"url": noext, "ext": "png", "content_type": "image/png"})
        self.assertEqual(self.official.get_media(first_id), (PNG_BYTES, "image/png"))

        self.assertEqual(self.official.get_media(second_id), (JPG_BYTES, "image/jpeg"))
        self.assertTrue((self.cache_dir / "images" / f"{second_id}.jpg").is_file())
        self.assertEqual(self.read_cache()["media"][second_id]["ext"], "jpg")

    def test_registry_url_is_private_and_revalidated_before_fetch(self):
        feed = self.official.feed()
        media_id = feed["backgrounds"][0]["media_id"]
        original = BG_URLS[0]
        self.assertNotIn(original, json.dumps(feed, ensure_ascii=False))
        self.assertEqual(self.read_cache()["media"][media_id]["url"], original)
        cache_file = self.cache_dir / "feed.json"
        for replacement, ext in (
            ("https://evil.example/steal.webp", "webp"),
            ("http://launcher-webstatic.mihoyo.com/steal.webp", "webp"),
            ("https://launcher-webstatic.mihoyo.com/steal.svg", "svg"),
            ("https://mihoyo.com.evil.example/steal.webp", "webp"),
        ):
            with self.subTest(replacement=replacement):
                cache = self.read_cache()
                cache["media"][media_id] = {"url": replacement, "ext": ext, "content_type": "image/webp"}
                cache_file.write_text(json.dumps(cache), encoding="utf-8")
                before = len(self.server.requests)
                self.assertIsNone(self.official.get_media(media_id))
                self.assertEqual(len(self.server.requests), before)
                self.assertFalse(any("evil.example" in str(r.url) or "steal" in str(r.url) for r in self.server.requests))
        # 恢复登记后仍可正常按需下载
        cache = self.read_cache()
        cache["media"][media_id] = {"url": original, "ext": "webp", "content_type": "image/webp"}
        cache_file.write_text(json.dumps(cache), encoding="utf-8")
        self.assertEqual(self.official.get_media(media_id), (WEBP_BYTES, "image/webp"))

    def test_redirects_are_validated_and_official_redirects_followed(self):
        feed = self.official.feed()
        bad_id = feed["backgrounds"][0]["media_id"]
        official_id = feed["backgrounds"][1]["media_id"]
        relative_id = feed["backgrounds"][2]["media_id"]

        # 跳转到第三方：拒绝，且不会请求第三方
        self.server.redirects[BG_URLS[0]] = "https://evil.example/steal.webp"
        self.assertIsNone(self.official.get_media(bad_id))
        self.assertFalse(any("evil.example" in str(r.url) for r in self.server.requests))
        self.assertFalse((self.cache_dir / "images" / f"{bad_id}.webp").exists())

        # 跳转到官方 https 地址：允许并缓存
        final_url = "https://launcher-webstatic.mihoyo.com/launcher-public/redirected-final.webp"
        self.server.redirects[BG_URLS[1]] = final_url
        self.server.images[final_url] = (WEBP_BYTES, "image/webp")
        self.assertEqual(self.official.get_media(official_id), (WEBP_BYTES, "image/webp"))
        self.assertTrue(any(str(r.url) == final_url for r in self.server.requests))
        self.assertTrue((self.cache_dir / "images" / f"{official_id}.webp").is_file())

        # 相对 Location（仍为官方域名）：按当前地址解析后允许
        relative_final = "https://webstatic.mihoyo.com/launcher-public/relative-final.png"
        self.server.redirects[BG_URLS[2]] = "/launcher-public/relative-final.png"
        self.server.images[relative_final] = (PNG_BYTES, "image/png")
        self.assertEqual(self.official.get_media(relative_id), (PNG_BYTES, "image/png"))
        self.assertTrue(any(str(r.url) == relative_final for r in self.server.requests))

    def test_media_rejects_bad_content_types_magic_and_status(self):
        feed = self.official.feed()
        media_id = feed["backgrounds"][0]["media_id"]
        cache_file = self.cache_dir / "feed.json"
        original_cache = cache_file.read_bytes()
        cases = [
            ("svg-content-type", httpx.Response(200, content=b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", headers={"Content-Type": "image/svg+xml"})),
            ("svg-body-as-png", httpx.Response(200, content=b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", headers={"Content-Type": "image/png"})),
            ("gif-content-type", httpx.Response(200, content=b"GIF89a" + b"x" * 16, headers={"Content-Type": "image/gif"})),
            ("html-content-type", httpx.Response(200, content=b"<html></html>", headers={"Content-Type": "text/html"})),
            ("png-type-jpeg-bytes", httpx.Response(200, content=JPG_BYTES, headers={"Content-Type": "image/png"})),
            ("webp-type-png-bytes", httpx.Response(200, content=PNG_BYTES, headers={"Content-Type": "image/webp"})),
            ("webp-url-png-content", httpx.Response(200, content=PNG_BYTES, headers={"Content-Type": "image/png"})),
            ("http-500", httpx.Response(500)),
            ("http-404", httpx.Response(404)),
            ("timeout", httpx.ReadTimeout("slow")),
        ]
        for label, override in cases:
            with self.subTest(label=label):
                self.server.image_overrides = {BG_URLS[0]: override}
                before = len(self.server.requests)
                self.assertIsNone(self.official.get_media(media_id))
                self.assertGreater(len(self.server.requests), before)
                self.assertFalse((self.cache_dir / "images" / f"{media_id}.webp").exists())
                self.assertEqual(self.image_files(), [])
                self.assertEqual(cache_file.read_bytes(), original_cache)
                self.assertEqual(self.read_cache()["media"][media_id]["ext"], "webp")
            self.server.image_overrides.clear()
        # 多次失败后 feed 仍 fresh，缓存文件未损坏
        after = self.official.feed()
        self.assertEqual(after["status"], "fresh")
        self.assertEqual(after["backgrounds"], feed["backgrounds"])
        self.assertEqual(cache_file.read_bytes(), original_cache)
        self.assertEqual([p.name for p in (self.cache_dir / "images").iterdir() if p.name.endswith(".tmp")], [])

    def test_image_size_limit(self):
        self.official.max_image_bytes = 64
        big = "https://launcher-webstatic.mihoyo.com/launcher-public/too-big.png"
        exact = "https://launcher-webstatic.mihoyo.com/launcher-public/exactly-64.png"
        big_bytes = PNG_MAGIC + b"x" * (64 - len(PNG_MAGIC) + 4)  # 68 bytes
        exact_bytes = PNG_MAGIC + b"x" * (64 - len(PNG_MAGIC))  # 64 bytes
        self.assertEqual((len(big_bytes), len(exact_bytes)), (68, 64))
        self.server.backgrounds = backgrounds_payload([big, exact], ids=["big-1", "exact-1"], with_invalid=False)
        self.server.images[big] = (big_bytes, "image/png")
        self.server.images[exact] = (exact_bytes, "image/png")
        feed = self.official.feed()
        big_id, exact_id = (item["media_id"] for item in feed["backgrounds"])
        self.assertIsNone(self.official.get_media(big_id))
        self.assertFalse((self.cache_dir / "images" / f"{big_id}.png").exists())
        self.assertEqual(self.official.get_media(exact_id), (exact_bytes, "image/png"))
        self.assertTrue((self.cache_dir / "images" / f"{exact_id}.png").is_file())

    def test_lru_eviction_with_touch_access(self):
        self.official.max_cache_bytes = 120
        urls = [f"https://launcher-webstatic.mihoyo.com/launcher-public/lru-{name}.png" for name in ("one", "two", "three")]
        small = PNG_MAGIC + b"x" * (60 - len(PNG_MAGIC))
        self.assertEqual(len(small), 60)
        self.server.backgrounds = backgrounds_payload(urls, ids=["lru-1", "lru-2", "lru-3"], with_invalid=False)
        for url in urls:
            self.server.images[url] = (small, "image/png")
        feed = self.official.feed()
        ids = [item["media_id"] for item in feed["backgrounds"]]
        self.assertEqual(self.official.get_media(ids[0]), (small, "image/png"))  # one @ NOW
        self.advance(10)
        self.assertEqual(self.official.get_media(ids[1]), (small, "image/png"))  # two @ +10
        self.advance(10)
        self.assertEqual(self.official.get_media(ids[0]), (small, "image/png"))  # touch one @ +20（不再下载）
        self.assertEqual(self.server.image_request_count(), 2)
        self.advance(10)
        self.assertEqual(self.official.get_media(ids[2]), (small, "image/png"))  # three @ +30 -> 淘汰 two
        files = self.image_files()
        self.assertIn(f"{ids[0]}.png", files)
        self.assertIn(f"{ids[2]}.png", files)
        self.assertNotIn(f"{ids[1]}.png", files)
        self.advance(10)
        self.assertEqual(self.official.get_media(ids[1]), (small, "image/png"))  # 重新下载 two @ +40 -> 淘汰 one
        files = self.image_files()
        self.assertIn(f"{ids[1]}.png", files)
        self.assertIn(f"{ids[2]}.png", files)
        self.assertNotIn(f"{ids[0]}.png", files)

    def test_unreferenced_images_cleaned_after_feed_update(self):
        feed = self.official.feed()
        bg_one = feed["backgrounds"][0]["media_id"]
        bg_two = feed["backgrounds"][1]["media_id"]
        banner_one = feed["banners"][0]["media_id"]
        for media_id in (bg_one, bg_two, banner_one):
            self.assertIsNotNone(self.official.get_media(media_id))
        self.assertEqual(sorted(self.image_files()), sorted([f"{bg_one}.webp", f"{bg_two}.webp", f"{banner_one}.webp"]))
        (self.cache_dir / "images" / "orphan.webp").write_bytes(b"stale leftover")
        self.advance(1801)
        self.server.backgrounds = backgrounds_payload([BG_URLS[2], BG_URLS[3]], ids=["new-a", "new-b"], with_invalid=False)
        updated = self.official.feed()
        self.assertEqual([item["id"] for item in updated["backgrounds"]], ["new-a", "new-b"])
        files = self.image_files()
        self.assertEqual(files, [f"{banner_one}.webp"])
        media_ids = set(self.read_cache()["media"])
        self.assertNotIn(bg_one, media_ids)
        self.assertNotIn(bg_two, media_ids)
        self.assertIn(banner_one, media_ids)
        self.assertIsNone(self.official.get_media(bg_one))
        self.assertIsNone(self.official.get_media(bg_two))


# ---------------------------------------------------------------------------
# WebApp / HTTP 路由
# ---------------------------------------------------------------------------
def _base_config() -> dict:
    return {
        "accounts": [],
        "update": {"check_on_start": False, "check_interval_hours": 6},
        "schedule": {"enable": False, "run_on_start": False},
        "shop_exchange": {"enable": False},
        "official": {"enabled": True, "background": "auto"},
        "storage": {
            "data_dir": "data",
            "credentials_file": "credentials.yaml",
            "log_dir": "logs",
            "log_file": "momolauncher.log",
        },
    }


class _OfficialHttpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, _base_config())
        self._log_patch = patch.object(web_mod, "configure_logger", lambda *args, **kwargs: None)
        self._append_patch = patch.object(web_mod, "append_log", lambda *args, **kwargs: None)
        self._log_patch.start()
        self._append_patch.start()
        self.addCleanup(self._append_patch.stop)
        self.addCleanup(self._log_patch.stop)
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.server = FakeOfficialServer()
        self.client = httpx.Client(transport=httpx.MockTransport(self.server.handler))
        self.addCleanup(self.client.close)
        self.now = [NOW]
        # 用 MockTransport 替换 WebApp 的服务实例；配置仍从 self.app._config_snapshot() 实时读取
        self.app.official = OfficialContent(
            self.config_path,
            self.app._config_snapshot,
            log=lambda message: self.app.log(message, "official"),
            client=self.client,
            clock=lambda: self.now[0],
        )
        self.httpd, _ = web_mod.create_server("127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = self.app
        self.addCleanup(self._restore_handler, previous)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)

    def _restore_handler(self, previous: object) -> None:
        if previous is None:
            try:
                del web_mod.Handler.app
            except AttributeError:
                pass
        else:
            web_mod.Handler.app = previous

    def _close_server(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    @property
    def cache_dir(self) -> pathlib.Path:
        return self.root / "data" / "official-content"

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def request_json(self, path: str, body: dict | None = None, *, method: str | None = None):
        if method is None:
            method = "GET" if body is None else "POST"
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(self.url(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.build_opener().open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def request_raw(self, path: str):
        req = urllib.request.Request(self.url(path), method="GET")
        try:
            with urllib.request.build_opener().open(req, timeout=15) as resp:
                return resp.status, {key.lower(): value for key, value in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {key.lower(): value for key, value in exc.headers.items()}, exc.read()

    def persisted_official(self) -> dict:
        return load_config(self.config_path)["official"]

    def official_logs(self) -> list[str]:
        return [line for line in self.app.logs if "[official]" in line]


class OfficialHttpTests(_OfficialHttpCase):
    def test_feed_and_media_routes(self):
        status, feed = self.request_json("/api/official/feed")
        self.assertEqual(status, 200)
        self.assertIs(feed["ok"], True)
        self.assertEqual(feed["status"], "fresh")
        self.assertEqual([item["id"] for item in feed["backgrounds"]], BG_IDS)
        self.assertEqual(len(feed["banners"]), 5)
        self.assertEqual(feed["posts"]["activity"][0]["id"], "act-1")
        self.assertEqual(self.server.api_request_count(), 2)

        # 媒体端点返回裸二进制，不是 JSON；Content-Type 正确
        media_path = feed["backgrounds"][0]["url"]
        status, headers, raw = self.request_raw(media_path)
        self.assertEqual(status, 200)
        self.assertEqual(raw, WEBP_BYTES)
        self.assertEqual(headers["content-type"], "image/webp")
        self.assertEqual(headers["content-length"], str(len(WEBP_BYTES)))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertNotIn(b"application/json", raw)
        self.assertTrue((self.cache_dir / "images" / f"{feed['backgrounds'][0]['media_id']}.webp").is_file())

        # 再取一次不重复下载；feed 也不重复请求
        status, _headers, raw = self.request_raw(media_path)
        self.assertEqual((status, raw), (200, WEBP_BYTES))
        self.assertEqual(self.server.image_request_count(), 1)
        status, again = self.request_json("/api/official/feed")
        self.assertEqual((status, again["status"]), (200, "fresh"))
        self.assertEqual(self.server.api_request_count(), 2)

        # 未知 / 非法 media_id：404 JSON，不触发下载，也不泄露文件
        before = len(self.server.requests)
        config_bytes = self.config_path.read_bytes()
        for path in (
            "/api/official/media/0000000000000000",
            "/api/official/media/",
            "/api/official/media/not-a-media-id",
            "/api/official/media/..%2F..%2Fconfig.yaml",
            "/api/official/media/%2e%2e%2f%2e%2e%2fconfig.yaml",
            "/api/official/media/0123456789abcdef/extra",
        ):
            with self.subTest(path=path):
                status, payload = self.request_json(path)
                self.assertEqual(status, 404)
                self.assertEqual(payload["ok"], False)
        self.assertEqual(len(self.server.requests), before)
        self.assertEqual(self.config_path.read_bytes(), config_bytes)

    def test_settings_route_updates_config_validates_and_returns_feed(self):
        status, feed = self.request_json("/api/official/feed")
        self.assertEqual(status, 200)
        count = len(self.server.requests)

        status, body = self.request_json("/api/official/settings", {"background": "bg-2"})
        self.assertEqual(status, 200)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["official"], {"enabled": True, "background": "bg-2"})
        self.assertEqual(body["selected_background"], "bg-2")
        self.assertEqual(body["effective_background"], "bg-2")
        self.assertEqual(body["status"], "fresh")
        self.assertEqual(body["backgrounds"], feed["backgrounds"])
        self.assertEqual(self.persisted_official(), {"enabled": True, "background": "bg-2"})
        _, config_snapshot = self.request_json("/api/config")
        self.assertEqual(config_snapshot["official"], {"enabled": True, "background": "bg-2"})
        self.assertEqual(len(self.server.requests), count)  # 缓存仍新鲜，不重新联网

        # 非法 background / enabled：400 且不改配置、不联网
        for bad in (
            {"background": "bad id"},
            {"background": ""},
            {"background": "a" * 65},
            {"background": "a.b"},
            {"background": 123},
            {"background": None},
            {"enabled": {"nested": True}},
            {"enabled": [True]},
        ):
            with self.subTest(bad=bad):
                status, payload = self.request_json("/api/official/settings", bad)
                self.assertEqual(status, 400)
                self.assertEqual(payload["ok"], False)
        self.assertEqual(self.persisted_official(), {"enabled": True, "background": "bg-2"})
        self.assertEqual(len(self.server.requests), count)

        # 禁用：不读缓存不联网；响应是 disabled 形态的 feed
        count = len(self.server.requests)
        status, body = self.request_json("/api/official/settings", {"enabled": "false"})
        self.assertEqual(status, 200)
        self.assertEqual(body["official"], {"enabled": False, "background": "bg-2"})
        self.assertIs(body["enabled"], False)
        self.assertEqual(body["status"], "unavailable")
        self.assertIsNone(body["fetched_at"])
        self.assertEqual(body["backgrounds"], [])
        self.assertEqual(body["banners"], [])
        self.assertEqual(body["posts"], {"activity": [], "announce": [], "info": []})
        self.assertEqual(body["selected_background"], "bg-2")
        self.assertIsNone(body["effective_background"])
        self.assertEqual(body["news_url"], oc.NEWS_URL)
        self.assertEqual(len(self.server.requests), count)
        self.assertEqual(self.persisted_official(), {"enabled": False, "background": "bg-2"})
        # 普通 feed 路由在禁用时同样是 disabled 形态，且不触发网络
        status, disabled_feed = self.request_json("/api/official/feed")
        self.assertEqual((status, disabled_feed["enabled"], disabled_feed["status"]), (200, False, "unavailable"))
        self.assertEqual(disabled_feed["backgrounds"], [])
        self.assertEqual(len(self.server.requests), count)

        # 再次启用（parse_bool 认 "yes"）：缓存还新鲜，无需联网即可恢复 feed
        status, body = self.request_json("/api/official/settings", {"enabled": "yes", "background": "auto"})
        self.assertEqual(status, 200)
        self.assertEqual(body["official"], {"enabled": True, "background": "auto"})
        self.assertEqual(body["status"], "fresh")
        self.assertEqual(body["effective_background"], "bg-1")
        self.assertEqual(len(self.server.requests), count)

        # "0" / "off" / 0 也是 parse_bool 认可的禁用写法
        for raw in ("0", "off", 0, False):
            with self.subTest(raw=raw):
                status, body = self.request_json("/api/official/settings", {"enabled": raw})
                self.assertEqual((status, body["official"]["enabled"]), (200, False))
        self.assertEqual(self.persisted_official()["enabled"], False)

        # 日志走 official 组件，且没有 URL
        messages = self.official_logs()
        self.assertTrue(any("settings changed" in line for line in messages))
        self.assertTrue(any("refreshed" in line for line in messages))
        self.assertTrue(all("mihoyo.com" not in line and "http" not in line for line in messages))

    def test_config_post_preserves_server_owned_official(self):
        self.request_json("/api/official/feed")
        self.request_json("/api/official/settings", {"background": "bg-3"})
        count = len(self.server.requests)
        status, cfg = self.request_json("/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(cfg["official"], {"enabled": True, "background": "bg-3"})

        # 页面旧快照把 official 改成别的值：保存普通配置必须沿用服务端值
        tampered = copy.deepcopy(cfg)
        tampered["official"] = {"enabled": False, "background": "hacked"}
        tampered["update"]["check_interval_hours"] = 12
        status, body = self.request_json("/api/config", tampered)
        self.assertEqual((status, body), (200, {"ok": True}))
        _, after = self.request_json("/api/config")
        self.assertEqual(after["official"], {"enabled": True, "background": "bg-3"})
        self.assertEqual(after["update"]["check_interval_hours"], 12)
        self.assertEqual(self.persisted_official(), {"enabled": True, "background": "bg-3"})
        self.assertEqual(len(self.server.requests), count)

        # 请求体完全省略 official 也不改变
        omitted = copy.deepcopy(after)
        omitted.pop("official")
        omitted["update"]["check_interval_hours"] = 24
        self.assertEqual(self.request_json("/api/config", omitted), (200, {"ok": True}))
        _, after = self.request_json("/api/config")
        self.assertEqual(after["official"], {"enabled": True, "background": "bg-3"})
        self.assertEqual(after["update"]["check_interval_hours"], 24)

        # 通过专用接口禁用后，旧快照（enabled=true）也不能把它改回来
        self.assertEqual(self.request_json("/api/official/settings", {"enabled": False})[0], 200)
        stale_snapshot = copy.deepcopy(after)
        stale_snapshot["official"] = {"enabled": True, "background": "bg-2"}
        stale_snapshot["update"]["check_interval_hours"] = 48
        self.assertEqual(self.request_json("/api/config", stale_snapshot), (200, {"ok": True}))
        _, after = self.request_json("/api/config")
        self.assertEqual(after["official"], {"enabled": False, "background": "bg-3"})
        self.assertEqual(self.persisted_official(), {"enabled": False, "background": "bg-3"})

        # 直接调用 WebApp 设置接口也拒绝非本机
        with self.assertRaises(PermissionError):
            self.app.update_official_settings({"enabled": True}, local=False)
        self.assertEqual(self.persisted_official(), {"enabled": False, "background": "bg-3"})

    def test_refresh_and_cache_clear_routes(self):
        status, feed = self.request_json("/api/official/feed")
        self.assertEqual(status, 200)
        old_media_id = feed["backgrounds"][0]["media_id"]
        status, _headers, raw = self.request_raw(feed["backgrounds"][0]["url"])
        self.assertEqual((status, raw), (200, WEBP_BYTES))

        # 强制刷新绕过 TTL：换成两张新背景，旧的未引用图片被清理
        self.now[0] += 10
        self.server.backgrounds = backgrounds_payload([BG_URLS[2], BG_URLS[3]], ids=["new-a", "new-b"], with_invalid=False)
        count = self.server.api_request_count()
        status, body = self.request_json("/api/official/refresh", {})
        self.assertEqual(status, 200)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["status"], "fresh")
        self.assertEqual([item["id"] for item in body["backgrounds"]], ["new-a", "new-b"])
        self.assertEqual(body["backgrounds"][0]["media_id"], media_id_for(BG_URLS[2]))
        self.assertEqual(body["fetched_at"], iso_utc(NOW + 10))
        self.assertEqual(self.server.api_request_count(), count + 2)
        self.assertFalse((self.cache_dir / "images" / f"{old_media_id}.webp").exists())

        # 刷新失败：仍返回 200 + stale 旧缓存，缓存文件不被破坏
        apply_failure(self.server, "content-http-404")
        cache_before = (self.cache_dir / "feed.json").read_bytes()
        status, body = self.request_json("/api/official/refresh", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "stale")
        self.assertEqual([item["id"] for item in body["backgrounds"]], ["new-a", "new-b"])
        self.assertEqual(body["fetched_at"], iso_utc(NOW + 10))
        self.assertEqual((self.cache_dir / "feed.json").read_bytes(), cache_before)
        reset_failure(self.server)

        # 清缓存：只删缓存目录，不改配置
        self.assertTrue(self.cache_dir.exists())
        status, body = self.request_json("/api/official/cache/clear", {})
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertFalse(self.cache_dir.exists())
        self.assertEqual(self.persisted_official(), {"enabled": True, "background": "auto"})
        self.assertTrue(any("cache cleared" in line for line in self.official_logs()))

        # 清缓存后 + 刷新失败：unavailable（没有缓存可 stale）
        apply_failure(self.server, "connect-error")
        status, body = self.request_json("/api/official/refresh", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "unavailable")
        self.assertEqual(body["backgrounds"], [])
        self.assertIsNone(body["effective_background"])
        reset_failure(self.server)
        # 恢复后重新拉取成功
        status, body = self.request_json("/api/official/refresh", {})
        self.assertEqual((status, body["status"]), (200, "fresh"))
        self.assertEqual([item["id"] for item in body["backgrounds"]], ["new-a", "new-b"])
        self.assertTrue((self.cache_dir / "feed.json").is_file())

    def test_official_routes_are_local_only(self):
        status, feed = self.request_json("/api/official/feed")
        self.assertEqual(status, 200)
        media_path = feed["backgrounds"][0]["url"]
        self.now[0] += 10
        self.server.backgrounds = backgrounds_payload([BG_URLS[2]], ids=["new-a"], with_invalid=False)
        count = len(self.server.requests)
        cache_before = (self.cache_dir / "feed.json").read_bytes()
        persisted_before = self.persisted_official()
        routes = [
            ("GET", "/api/official/feed", None),
            ("GET", media_path, None),
            ("POST", "/api/official/settings", {"enabled": False, "background": "bg-2"}),
            ("POST", "/api/official/refresh", {}),
            ("POST", "/api/official/cache/clear", {}),
        ]
        with patch.object(web_mod.Handler, "_client_is_local", return_value=False):
            for method, path, body in routes:
                with self.subTest(method=method, path=path):
                    status, payload = self.request_json(path, body, method=method)
                    self.assertEqual((status, payload), (403, {"ok": False, "error": "仅允许本机访问"}))
        self.assertEqual(len(self.server.requests), count)
        self.assertEqual((self.cache_dir / "feed.json").read_bytes(), cache_before)
        self.assertEqual(self.persisted_official(), persisted_before)
        # 未授权请求没有改变缓存内容；随后本机请求仍看到旧 feed
        status, after = self.request_json("/api/official/feed")
        self.assertEqual((status, after["backgrounds"]), (200, feed["backgrounds"]))


# ---------------------------------------------------------------------------
# 桌面信息：game_path_valid
# ---------------------------------------------------------------------------
class DesktopGamePathValidTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.release = self.root / "Release"
        self.release.mkdir(parents=True)
        (self.release / desktoplib.EXM_LOADER_NAME).write_bytes(b"MZ-FAKE-LOADER")
        self.exe = self.root / "game" / "YuanShen.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"MZ-FAKE-EXE")
        self.text = self.root / "game" / "YuanShen.txt"
        self.text.write_bytes(b"not an exe")
        self.env = patch.dict(os.environ, {"MOMOLAUNCHER_EXM_DIR": str(self.release)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write_exm_gamepath(self, value: str) -> None:
        (self.release / desktoplib.EXM_CONFIG_NAME).write_text(f"gamepath={value}\n", encoding="utf-8", newline="")

    def info(self, game_path: str) -> dict:
        return desktoplib.build_desktop_info({"desktop": {"game_path": game_path}}, local=True)

    def test_game_path_valid_follows_effective_game_path(self):
        # 配置里的合法 .exe
        info = self.info(str(self.exe))
        self.assertEqual(info["game_path"], str(self.exe))
        self.assertIs(info["game_path_valid"], True)

        # 配置里的非 .exe / 不存在的路径
        for path in (str(self.text), str(self.root / "missing.exe"), "   "):
            with self.subTest(path=path):
                info = self.info(path)
                self.assertIs(info["game_path_valid"], False)

        # 配置留空时回退 Ex_M 的 gamepath，并按真实文件判断
        self.write_exm_gamepath(str(self.exe))
        info = self.info("")
        self.assertEqual(info["game_path"], str(self.exe))
        self.assertIs(info["game_path_valid"], True)

        self.write_exm_gamepath(str(self.root / "missing.exe"))
        info = self.info("")
        self.assertIs(info["game_path_valid"], False)

        # 配置里的路径优先于 Ex_M；配了无效路径不应借用 Ex_M 的有效路径
        self.write_exm_gamepath(str(self.exe))
        info = self.info(str(self.text))
        self.assertEqual(info["game_path"], str(self.text))
        self.assertIs(info["game_path_valid"], False)

    def test_http_desktop_info_includes_game_path_valid(self):
        status, info = self._http_get_desktop_info()
        self.assertEqual(status, 200)
        self.assertIn("game_path_valid", info)
        self.assertIsInstance(info["game_path_valid"], bool)

    def _http_get_desktop_info(self):
        config_path = self.root / "config.yaml"
        save_config(config_path, {"accounts": [], "update": {"check_on_start": False}})
        with patch.object(web_mod, "configure_logger", lambda *args, **kwargs: None), patch.object(
            web_mod, "append_log", lambda *args, **kwargs: None
        ):
            app = WebApp(config_path, host="127.0.0.1", port=0)
        server, _ = web_mod.create_server("127.0.0.1", 0)
        port = server.server_address[1]
        previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.build_opener().open(
                f"http://127.0.0.1:{port}/api/desktop/info", timeout=10
            ) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            if previous is None:
                try:
                    del web_mod.Handler.app
                except AttributeError:
                    pass
            else:
                web_mod.Handler.app = previous


if __name__ == "__main__":
    unittest.main()
