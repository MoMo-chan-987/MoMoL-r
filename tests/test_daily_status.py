# -*- coding: utf-8 -*-
"""首页「今日任务」状态（service/daily_status.py）离线测试。

用真实的 ``tasks/games.py`` / ``tasks/cloud_games.py`` / ``tasks/bbs.py`` 消息文案回放，
不联网、不启动真实任务；覆盖：
* 空状态 / 未启用 / 未运行结构；
* 游戏签到（done / already / failed / skipped / verify / 游戏级失败 / 阶段异常）；
* 云游戏（成功 / 已签到或上限 / 失败 / 提前跳过 / 多账号聚合）；
* BBS（智能模式计划、成功项计数、失败项、已签到、验证未完成、旧「触发验证码」文案、
  手动模式跳过、未选择版块、状态获取失败、版块失败/成功）；
* 持久化：原子写、重启读回今天数据、跨天/旧文件/损坏文件安全回退、写失败不影响任务；
* 与 ``WebApp`` / ``GET /api/status`` 的集成及 ``run_all`` 生命周期。
"""

from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from momolauncher import constants as c
from momolauncher.core.config import save_config
from momolauncher.service import web as web_mod
from momolauncher.service.daily_status import DailyStatus, daily_status_path
from momolauncher.service.web import WebApp
from momolauncher.tasks.bbs import BbsTasks
from momolauncher.tasks.games import GameCheckin

TODAY = "2026-12-24"
GAME_NAMES = ["genshin", "zzz", "planet"]
CLOUD_NAMES = ["genshin", "zzz"]
ITEM_KEYS = ["checkin", "read", "like", "share"]


def make_config(
    *,
    game=True,
    cloud=False,
    bbs=False,
    games=("genshin", "zzz", "planet"),
    cloud_games=("genshin", "zzz"),
    forums=(5, 2),
    smart=True,
) -> dict:
    return {
        "features": {"game_checkin": game, "cloud_game_checkin": cloud, "bbs_tasks": bbs},
        "games": {"enabled": list(games), "black_list": {}},
        "cloud_games": {"enabled": list(cloud_games)},
        "bbs": {
            "smart_mode": smart,
            "forums": list(forums),
            "checkin": True,
            "read": False,
            "like": False,
            "share": False,
            "cancel_like": True,
            "post_limit": 5,
            "delay_seconds": [0, 0],
        },
        "storage": {
            "data_dir": "data",
            "credentials_file": "credentials.yaml",
            "log_dir": "logs",
            "log_file": "momolauncher.log",
        },
    }


class SeqClock:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> str:
        self.n += 1
        return f"01:45:{self.n:02d}"


def feed(tracker: DailyStatus, messages) -> None:
    """messages: [(component, text), ...] 或纯字符串列表（默认 component=task）。"""

    for item in messages:
        if isinstance(item, tuple):
            component, text = item
        else:
            component, text = "task", item
        tracker.on_message(text, component)


class _TrackerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.path = self.root / "data" / "daily-status.json"
        self.today = TODAY
        self.config = make_config()
        self.clock = SeqClock()
        self.errors: list[str] = []
        self.tracker = DailyStatus(
            self.path,
            config_provider=lambda: self.config,
            today_fn=lambda: self.today,
            time_fn=self.clock,
            on_error=self.errors.append,
        )

    def begin(self, config=None) -> None:
        if config is not None:
            self.config = config
        self.tracker.begin_run(self.config)

    def run_messages(self, messages, config=None) -> dict:
        self.begin(config)
        feed(self.tracker, messages)
        self.tracker.finish_run()
        return self.tracker.snapshot()


def _assert_bbs_base(case: unittest.TestCase, bbs: dict) -> None:
    case.assertEqual(
        set(bbs),
        {"configured", "ran", "received", "can_get", "possible", "total", "forums", "items", "counts", "failures"},
    )
    case.assertEqual([item["key"] for item in bbs["items"]], ITEM_KEYS)
    for item in bbs["items"]:
        case.assertEqual(set(item), {"key", "name", "status"})


# ---------------------------------------------------------------------------
# 空状态 / 配置
# ---------------------------------------------------------------------------
class EmptyStateTests(_TrackerCase):
    def test_fresh_snapshot_shape_when_never_run(self):
        snap = self.tracker.snapshot()
        self.assertEqual(set(snap), {"date", "ran", "running", "updated_at", "game", "cloud", "bbs"})
        self.assertEqual((snap["date"], snap["ran"], snap["running"], snap["updated_at"]), (TODAY, False, False, ""))
        game = snap["game"]
        self.assertEqual((game["configured"], game["ran"]), (True, False))
        self.assertEqual([g["key"] for g in game["games"]], GAME_NAMES)
        self.assertEqual([g["name"] for g in game["games"]], ["原神", "绝区零", "星布谷地"])
        for g in game["games"]:
            self.assertEqual(set(g), {"key", "name", "status", "items", "note"})
            self.assertEqual((g["status"], g["items"], g["note"]), ("not_run", [], ""))
        cloud = snap["cloud"]
        self.assertEqual((cloud["configured"], cloud["ran"]), (False, False))
        self.assertEqual([g["key"] for g in cloud["games"]], CLOUD_NAMES)
        for g in cloud["games"]:
            self.assertEqual(set(g), {"key", "name", "status", "note"})
            self.assertEqual((g["status"], g["note"]), ("not_run", ""))
        bbs = snap["bbs"]
        _assert_bbs_base(self, bbs)
        self.assertEqual((bbs["configured"], bbs["ran"]), (False, False))
        self.assertEqual(
            (bbs["received"], bbs["can_get"], bbs["possible"], bbs["total"]),
            (0, 0, 0, 0),
        )
        self.assertEqual([f["id"] for f in bbs["forums"]], ["5", "2"])
        self.assertEqual([f["name"] for f in bbs["forums"]], ["大别野", "原神"])
        for f in bbs["forums"]:
            self.assertEqual(set(f), {"id", "name", "status", "note"})
            self.assertEqual((f["status"], f["note"]), ("not_run", ""))
        self.assertEqual(bbs["items"], [
            {"key": "checkin", "name": "社区签到", "status": "not_run"},
            {"key": "read", "name": "看帖", "status": "not_run"},
            {"key": "like", "name": "点赞", "status": "not_run"},
            {"key": "share", "name": "分享", "status": "not_run"},
        ])
        self.assertEqual(bbs["counts"], {"read": 0, "like": 0, "share": 0})
        self.assertEqual(bbs["failures"], [])
        self.assertEqual(self.errors, [])

    def test_disabled_features_are_configured_false(self):
        self.config = make_config(game=False, cloud=False, bbs=False)
        snap = self.tracker.snapshot()
        self.assertIs(snap["game"]["configured"], False)
        self.assertIs(snap["cloud"]["configured"], False)
        self.assertIs(snap["bbs"]["configured"], False)
        # 运行后也不会凭空产生结果
        snap = self.run_messages([
            ("task", "# 账号 1/1: 测试账号"),
            ("game", "== 原神 =="),
            ("game", "旅行者(100000001) 签到成功，奖励 「原石」x60"),
        ], config=self.config)
        self.assertIs(snap["game"]["configured"], False)
        self.assertIs(snap["game"]["ran"], True)
        # 即使 replay 了消息也正常解析（不崩溃）；configured 仍反映配置
        self.assertEqual(snap["game"]["games"][0]["status"], "done")

    def test_config_filters_unknown_games_and_forums(self):
        self.config = make_config(games=["genshin", "starrail", "zzz"], forums=[5, 999, 2, "bad", 5])
        snap = self.tracker.snapshot()
        self.assertEqual([g["key"] for g in snap["game"]["games"]], ["genshin", "zzz"])
        self.assertEqual([f["id"] for f in snap["bbs"]["forums"]], ["5", "2"])

    def test_snapshot_returns_deep_copy(self):
        snap = self.tracker.snapshot()
        snap["game"]["games"].clear()
        snap["bbs"]["counts"]["read"] = 99
        again = self.tracker.snapshot()
        self.assertEqual(len(again["game"]["games"]), 3)
        self.assertEqual(again["bbs"]["counts"]["read"], 0)

    def test_daily_status_path_follows_storage_data_dir(self):
        self.assertEqual(daily_status_path(self.root / "config.yaml", make_config()), self.root / "data" / "daily-status.json")
        absolute = self.root / "custom-data"
        cfg = make_config()
        cfg["storage"]["data_dir"] = str(absolute)
        self.assertEqual(daily_status_path(self.root / "config.yaml", cfg), absolute / "daily-status.json")

    def test_constructor_accepts_plain_config_dict(self):
        tracker = DailyStatus(self.path, make_config(game=False, cloud=True, bbs=True, smart=False), today_fn=lambda: TODAY)
        snap = tracker.snapshot()
        self.assertIs(snap["game"]["configured"], False)
        self.assertIs(snap["cloud"]["configured"], True)
        self.assertIs(snap["bbs"]["configured"], True)
        self.assertEqual([i["name"] for i in snap["bbs"]["items"]], ["社区签到", "看帖", "点赞", "分享"])


# ---------------------------------------------------------------------------
# 游戏签到回放
# ---------------------------------------------------------------------------
class GameReplayTests(_TrackerCase):
    def test_replay_rewards_and_all_item_statuses(self):
        messages = [
            ("task", "# 账号 1/2: 账号甲"),
            ("game", "== 原神 =="),
            ("game", "正在获取原神绑定角色"),
            ("game", "旅行者(100000001) 今日已签到，奖励 「原石」x60"),
            ("game", "小号(100000002) 签到成功，奖励 「原石」x60"),
            ("game", "== 绝区零 =="),
            ("game", "绳匠(200000001) 签到失败: 请求异常: QA boom"),
            ("game", "== 星布谷地 =="),
            ("game", "星种(300000001) 触发人机验证，本次跳过"),
            ("task", "# 账号 2/2: 账号乙"),
            ("game", "== 原神 =="),
            ("game", "黑名单(100000003) 在黑名单中，跳过"),
            ("game", "新角色(100000004) 首次绑定，请先手动签到一次"),
            ("game", "== 绝区零 =="),
            ("game", "未找到绑定角色"),
            ("game", "游戏社区签到汇总：成功 2，失败 1，跳过 5"),
            ("game", "游戏社区成功项：原神 小号(100000002) 「原石」x60"),
            ("game", "游戏社区失败项：绝区零 绳匠(200000001) 请求异常: QA boom"),
        ]
        self.begin()
        # 进行中快照：running=True、已解析的进度可见
        self.assertIs(self.tracker.snapshot()["running"], True)
        feed(self.tracker, messages[:5])
        mid = self.tracker.snapshot()
        self.assertIs(mid["running"], True)
        self.assertEqual(mid["updated_at"], f"01:45:{self.clock.n:02d}")
        self.assertEqual(mid["game"]["games"][0]["items"][0]["status"], "already")
        feed(self.tracker, messages[5:])
        self.tracker.finish_run()
        snap = self.tracker.snapshot()
        self.assertEqual((snap["date"], snap["ran"], snap["running"]), (TODAY, True, False))
        game = snap["game"]
        self.assertIs(game["configured"], True)
        self.assertIs(game["ran"], True)
        by_key = {g["key"]: g for g in game["games"]}

        genshin = by_key["genshin"]
        self.assertEqual(genshin["status"], "done")
        self.assertEqual(genshin["note"], "")
        self.assertEqual(
            genshin["items"],
            [
                {"account": "账号甲", "role": "旅行者(100000001)", "status": "already", "reward": "「原石」x60", "note": ""},
                {"account": "账号甲", "role": "小号(100000002)", "status": "done", "reward": "「原石」x60", "note": ""},
                {"account": "账号乙", "role": "黑名单(100000003)", "status": "skipped", "reward": "", "note": "在黑名单中，跳过"},
                {"account": "账号乙", "role": "新角色(100000004)", "status": "skipped", "reward": "", "note": "首次绑定，请先手动签到一次"},
            ],
        )

        zzz = by_key["zzz"]
        self.assertEqual(zzz["status"], "failed")
        self.assertIn("QA boom", zzz["note"])
        self.assertIn("未找到绑定角色", zzz["note"])
        self.assertEqual(zzz["items"], [
            {"account": "账号甲", "role": "绳匠(200000001)", "status": "failed", "reward": "", "note": "请求异常: QA boom"},
        ])

        planet = by_key["planet"]
        self.assertEqual(planet["status"], "verify")
        self.assertEqual(planet["items"], [
            {"account": "账号甲", "role": "星种(300000001)", "status": "verify", "reward": "",
             "note": "触发人机验证，本次跳过"},
        ])

        # 未启用的云/BBS 不产生 ran；但保留未运行结构
        self.assertEqual((snap["cloud"]["ran"], snap["bbs"]["ran"]), (False, False))

    def test_partial_game_status_when_some_roles_done_and_some_failed_or_verify(self):
        snap = self.run_messages([
            ("game", "== 原神 =="),
            ("game", "甲(100000001) 签到成功，奖励 「原石」x60"),
            ("game", "乙(100000002) 签到失败: boom"),
            ("game", "丙(100000003) 触发人机验证，本次跳过"),
        ])
        genshin = snap["game"]["games"][0]
        self.assertEqual(genshin["status"], "partial")
        self.assertEqual([i["status"] for i in genshin["items"]], ["done", "failed", "verify"])

    def test_game_level_failure_and_stage_exception(self):
        snap = self.run_messages([
            ("game", "== 原神 =="),
            ("game", "正在获取原神绑定角色"),
            ("game", "原神 签到失败: 请求异常: QA role fetch down"),
            ("game", "游戏社区签到汇总：成功 0，失败 1，跳过 0"),
        ])
        genshin = snap["game"]["games"][0]
        self.assertEqual(genshin["status"], "failed")
        self.assertEqual(genshin["items"], [])
        self.assertIn("QA role fetch down", genshin["note"])
        # 其它没有事件的游戏：整个阶段跑过但没结果 → skipped
        self.assertEqual(snap["game"]["games"][1]["status"], "skipped")

        snap = self.run_messages([
            ("task", "# 账号 1/1: 测试账号"),
            ("game", "游戏社区失败项：游戏社区签到执行异常: QA stage boom"),
        ])
        self.assertIs(snap["game"]["ran"], True)
        for g in snap["game"]["games"]:
            self.assertEqual(g["status"], "failed")
            self.assertIn("QA stage boom", g["note"])

    def test_unknown_and_summary_messages_are_safely_ignored(self):
        snap = self.run_messages([
            ("game", "== 原神 =="),
            ("game", "一条未知的新文案（含括号） 但是不认识"),
            ("game", "游戏社区签到汇总：成功 0，失败 0，跳过 0"),
            ("game", "玩家A(100000001) 触发验证码"),  # 未知格式（缺少固定后缀）→ 不猜
            ("game", ""),
        ])
        genshin = snap["game"]["games"][0]
        self.assertEqual(genshin["status"], "skipped")
        self.assertEqual(genshin["items"], [])

    def test_unknown_game_marker_does_not_crash(self):
        snap = self.run_messages([
            ("game", "== 崩坏3 =="),
            ("game", "舰长(100000001) 签到成功，奖励 「水晶」x60"),
            ("game", "== 原神 =="),
            ("game", "旅行者(100000001) 签到成功，奖励 「原石」x60"),
        ])
        self.assertEqual(snap["game"]["games"][0]["items"][0]["status"], "done")
        self.assertEqual(len(snap["game"]["games"]), 3)


# ---------------------------------------------------------------------------
# 云游戏回放
# ---------------------------------------------------------------------------
class CloudReplayTests(_TrackerCase):
    def _cfg(self):
        return make_config(game=False, cloud=True)

    def test_cloud_success_already_and_multi_account_aggregation(self):
        snap = self.run_messages([
            ("task", "# 账号 1/2: 账号甲"),
            ("cloud", "== 云游戏签到 =="),
            ("cloud", "正在进行云原神签到"),
            ("cloud", "云原神 签到成功，获得 15 分钟免费时长"),
            ("cloud", "云原神 当前免费时长 6小时，畅玩卡状态 未知，拥有米云币 0 枚"),
            ("cloud", "正在进行云绝区零签到"),
            ("cloud", "云绝区零 今日已签到或免费时长已达上限"),
            ("cloud", "云绝区零 当前免费时长 0分钟，畅玩卡状态 未知，拥有邦邦点 0 枚"),
            ("task", "# 账号 2/2: 账号乙"),
            ("cloud", "== 云游戏签到 =="),
            ("cloud", "正在进行云原神签到"),
            ("cloud", "云原神 签到失败: 请求异常: QA boom"),
            ("cloud", "云游戏签到汇总：成功 2，失败 1，跳过 0"),
        ], config=self._cfg())
        cloud = snap["cloud"]
        self.assertIs(cloud["configured"], True)
        self.assertIs(cloud["ran"], True)
        by_key = {g["key"]: g for g in cloud["games"]}
        genshin = by_key["genshin"]
        self.assertEqual(genshin["status"], "done")
        self.assertIn("获得 15 分钟", genshin["note"])
        self.assertIn("1 个账号失败", genshin["note"])
        zzz = by_key["zzz"]
        self.assertEqual(zzz["status"], "done")
        self.assertEqual(zzz["note"], "今日已签到或免费时长已达上限")

    def test_cloud_all_failed_and_generic_failure_line(self):
        snap = self.run_messages([
            ("cloud", "== 云游戏签到 =="),
            ("cloud", "正在进行云原神签到"),
            ("cloud", "云原神 未收到有效时长数据，无法确认签到"),
            ("cloud", "云原神 当前免费时长 0分钟，畅玩卡状态 未知，拥有米云币 0 枚"),
            ("cloud", "正在进行云绝区零签到"),
            ("cloud", "云绝区零 签到失败: 请求异常: QA timeout"),
        ], config=self._cfg())
        by_key = {g["key"]: g for g in snap["cloud"]["games"]}
        self.assertEqual(by_key["genshin"]["status"], "failed")
        self.assertEqual(by_key["genshin"]["note"], "未收到有效时长数据，无法确认签到")
        self.assertEqual(by_key["zzz"]["status"], "failed")
        self.assertEqual(by_key["zzz"]["note"], "请求异常: QA timeout")

    def test_cloud_early_skip_messages(self):
        for message in (
            "本账号未勾选需要签到的云游戏，已跳过",
            "本账号勾选的云游戏未在任务配置中启用，已跳过",
        ):
            with self.subTest(message=message):
                self.tracker = DailyStatus(
                    self.path, config_provider=lambda: self._cfg(),
                    today_fn=lambda: TODAY, time_fn=self.clock, on_error=self.errors.append,
                )
                snap = self.run_messages([
                    ("cloud", "== 云游戏签到 =="),
                    ("cloud", message),
                    ("cloud", "云游戏签到汇总：成功 0，失败 0，跳过 1"),
                ], config=self._cfg())
                for g in snap["cloud"]["games"]:
                    self.assertEqual(g["status"], "skipped")
                    self.assertEqual(g["note"], message)

    def test_cloud_stage_exception_marks_failed(self):
        snap = self.run_messages([
            ("cloud", "云游戏失败项：云游戏签到执行异常: QA stage boom"),
        ], config=self._cfg())
        self.assertIs(snap["cloud"]["ran"], True)
        for g in snap["cloud"]["games"]:
            self.assertEqual(g["status"], "failed")
            self.assertIn("QA stage boom", g["note"])

    def test_cloud_unknown_game_line_ignored(self):
        snap = self.run_messages([
            ("cloud", "== 云游戏签到 =="),
            ("cloud", "正在进行云星穹铁道签到"),
            ("cloud", "云星穹铁道 签到成功，获得 600 分钟免费时长"),
            ("cloud", "云游戏签到汇总：成功 1，失败 0，跳过 0"),
        ], config=self._cfg())
        for g in snap["cloud"]["games"]:
            self.assertEqual(g["status"], "skipped")


# ---------------------------------------------------------------------------
# BBS 回放
# ---------------------------------------------------------------------------
class BbsReplayTests(_TrackerCase):
    def _cfg(self, **kwargs):
        return make_config(game=False, cloud=False, bbs=True, **kwargs)

    def test_smart_mode_success_all_tasks(self):
        messages = [
            ("task", "# 账号 1/1: 测试账号"),
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "正在获取米游币任务状态"),
            ("bbs", "米游币今日进度：已获得 65，还可获得 15，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "正在进行原神社区签到"),
            ("bbs", "原神 社区签到成功（今日已签到）"),
            ("bbs", "智能模式本次执行任务：看帖任务 × 2、点赞任务 × 1、分享任务 × 1"),
            ("bbs", "正在获取帖子列表"),
            ("bbs", "正在浏览: 帖子A"),
            ("bbs", "阅读成功: 帖子A"),
            ("bbs", "阅读成功: 帖子B"),
            ("bbs", "正在点赞: 帖子A"),
            ("bbs", "点赞成功: 帖子A"),
            ("bbs", "正在分享: 帖子B"),
            ("bbs", "分享成功: 帖子B"),
            ("bbs", "社区任务结束：今日已得 76，还能获得 4，当前总计 12345"),
            ("bbs", "米游币任务汇总：成功 6，失败 0，跳过 0，今日总共可获得 80，实际已获得 76，本次新增 11"),
            ("bbs", "米游币成功项：大别野社区签到; 原神社区签到; 看帖 帖子A; 看帖 帖子B; 点赞 帖子A; 分享 帖子B"),
        ]
        snap = self.run_messages(messages, config=self._cfg())
        bbs = snap["bbs"]
        _assert_bbs_base(self, bbs)
        self.assertEqual((snap["date"], snap["ran"], snap["running"]), (TODAY, True, False))
        self.assertIs(bbs["configured"], True)
        self.assertIs(bbs["ran"], True)
        self.assertEqual(
            (bbs["received"], bbs["can_get"], bbs["possible"], bbs["total"]),
            (76, 4, 80, 12345),
        )
        self.assertEqual(bbs["forums"], [
            {"id": "5", "name": "大别野", "status": "done", "note": ""},
            {"id": "2", "name": "原神", "status": "already", "note": ""},
        ])
        self.assertEqual(bbs["items"], [
            {"key": "checkin", "name": "社区签到", "status": "done"},
            {"key": "read", "name": "看帖", "status": "done"},
            {"key": "like", "name": "点赞", "status": "done"},
            {"key": "share", "name": "分享", "status": "done"},
        ])
        self.assertEqual(bbs["counts"], {"read": 2, "like": 1, "share": 1})
        self.assertEqual(bbs["failures"], [])

    def test_smart_mode_cap_reached_marks_all_skipped(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 80，还可获得 0，预计总共可获得 80"),
            ("bbs", "智能模式：今日米游币已达上限，无需执行任务"),
            ("bbs", "米游币任务汇总：成功 0，失败 0，跳过 4，今日总共可获得 80，实际已获得 80，本次新增 0"),
        ], config=self._cfg())
        bbs = snap["bbs"]
        self.assertIs(bbs["ran"], True)
        self.assertEqual([i["status"] for i in bbs["items"]], ["skipped"] * 4)
        self.assertEqual([f["status"] for f in bbs["forums"]], ["skipped", "skipped"])
        self.assertEqual((bbs["received"], bbs["can_get"], bbs["possible"]), (80, 0, 80))
        self.assertEqual(bbs["counts"], {"read": 0, "like": 0, "share": 0})
        self.assertEqual(bbs["failures"], [])

    def test_smart_mode_partial_read_and_failure_entries(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 100，预计总共可获得 100"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "智能模式本次执行任务：看帖任务 × 3"),
            ("bbs", "正在获取帖子列表"),
            ("bbs", "正在浏览: 帖子A"),
            ("bbs", "阅读成功: 帖子A"),
            ("bbs", "阅读成功: 帖子B"),
            ("bbs", "阅读失败: 帖子C (QA 原因)"),
            ("bbs", "社区任务结束：今日已得 30，还能获得 70，当前总计 500"),
            ("bbs", "米游币任务汇总：成功 3，失败 1，跳过 2，今日总共可获得 100，实际已获得 30，本次新增 30"),
            ("bbs", "米游币成功项：大别野社区签到; 看帖 帖子A; 看帖 帖子B"),
            ("bbs", "米游币失败项：看帖 帖子C QA 原因"),
        ], config=self._cfg(forums=[5]))
        bbs = snap["bbs"]
        by_key = {i["key"]: i["status"] for i in bbs["items"]}
        self.assertEqual(by_key, {"checkin": "done", "read": "partial", "like": "skipped", "share": "skipped"})
        self.assertEqual(bbs["counts"], {"read": 2, "like": 0, "share": 0})
        self.assertEqual(bbs["failures"], ["看帖 帖子C QA 原因"])
        self.assertEqual((bbs["received"], bbs["can_get"], bbs["possible"], bbs["total"]), (30, 70, 100, 500))
        self.assertEqual(bbs["forums"], [{"id": "5", "name": "大别野", "status": "done", "note": ""}])

    def test_verify_not_completed_and_old_captcha_wording(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 10，还可获得 90，预计总共可获得 100"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到 触发人机验证，未完成或已取消，已跳过"),
            ("bbs", "正在进行原神社区签到"),
            ("bbs", "原神 社区签到 触发验证码，已跳过"),
            ("bbs", "社区任务结束：今日已得 10，还能获得 90，当前总计 100"),
            ("bbs", "米游币任务汇总：成功 0，失败 2，跳过 2，今日总共可获得 100，实际已获得 10，本次新增 0"),
            ("bbs", "米游币失败项：大别野社区签到触发人机验证; 原神社区签到触发验证码"),
        ], config=self._cfg())
        bbs = snap["bbs"]
        self.assertEqual([f["status"] for f in bbs["forums"]], ["verify", "verify"])
        self.assertEqual(bbs["forums"][0]["note"], "触发人机验证，未完成或已取消")
        by_key = {i["key"]: i["status"] for i in bbs["items"]}
        self.assertEqual(by_key["checkin"], "verify")
        self.assertEqual(by_key["read"], "skipped")
        self.assertEqual(bbs["failures"], ["大别野社区签到触发人机验证", "原神社区签到触发验证码"])
        self.assertEqual(bbs["counts"], {"read": 0, "like": 0, "share": 0})

    def test_like_verify_failure_entry_classified_as_verify(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 30，预计总共可获得 30"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "智能模式本次执行任务：点赞任务 × 1"),
            ("bbs", "正在点赞: 帖子A"),
            ("bbs", "点赞 帖子A 触发人机验证，未完成或已取消，已跳过"),
            ("bbs", "米游币任务汇总：成功 1，失败 1，跳过 2，今日总共可获得 30，实际已获得 10，本次新增 10"),
            ("bbs", "米游币成功项：大别野社区签到"),
            ("bbs", "米游币失败项：点赞 帖子A 触发人机验证"),
        ], config=self._cfg(forums=[5]))
        bbs = snap["bbs"]
        by_key = {i["key"]: i["status"] for i in bbs["items"]}
        self.assertEqual(by_key, {"checkin": "done", "read": "skipped", "like": "verify", "share": "skipped"})
        self.assertEqual(bbs["failures"], ["点赞 帖子A 触发人机验证"])

    def test_forum_failure_reason_and_failures(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到失败: 请求异常: QA down"),
            ("bbs", "米游币任务汇总：成功 0，失败 1，跳过 3，今日总共可获得 80，实际已获得 0，本次新增 0"),
            ("bbs", "米游币失败项：大别野社区签到 请求异常: QA down"),
        ], config=self._cfg(forums=[5]))
        bbs = snap["bbs"]
        forum = bbs["forums"][0]
        self.assertEqual((forum["status"], forum["note"]), ("failed", "请求异常: QA down"))
        self.assertEqual({i["key"]: i["status"] for i in bbs["items"]}["checkin"], "failed")
        self.assertEqual(bbs["failures"], ["大别野社区签到 请求异常: QA down"])

    def test_direct_verify_failure_messages_without_summary_mark_verify(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "智能模式本次执行任务：看帖任务 × 3、点赞任务 × 1、分享任务 × 1"),
            ("bbs", "看帖 帖子A 触发人机验证，未完成或已取消，已跳过"),
            ("bbs", "点赞 帖子A 触发人机验证，未完成或已取消，已跳过"),
            ("bbs", "分享 帖子A 触发人机验证，未完成或已取消，已跳过"),
        ], config=self._cfg(forums=[5]))
        bbs = snap["bbs"]
        self.assertEqual(
            {i["key"]: i["status"] for i in bbs["items"]},
            {"checkin": "done", "read": "verify", "like": "verify", "share": "verify"},
        )
        self.assertEqual(bbs["counts"], {"read": 0, "like": 0, "share": 0})
        self.assertEqual(len(bbs["failures"]), 3)
        self.assertIn("触发人机验证", bbs["failures"][0])

    def test_manual_mode_skips_and_done_all(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 80，还可获得 0，预计总共可获得 80"),
            ("bbs", "社区签到已完成，跳过"),
            ("bbs", "看帖任务未开启，跳过"),
            ("bbs", "点赞任务已完成，跳过"),
            ("bbs", "分享任务未开启，跳过"),
            ("bbs", "今日任务已完成，今日已得 80，当前总计 500"),
            ("bbs", "米游币任务汇总：成功 0，失败 0，跳过 4，今日总共可获得 80，实际已获得 80，本次新增 0"),
        ], config=self._cfg(smart=False))
        bbs = snap["bbs"]
        self.assertEqual([i["status"] for i in bbs["items"]], ["skipped"] * 4)
        self.assertEqual([f["status"] for f in bbs["forums"]], ["skipped", "skipped"])
        self.assertEqual((bbs["received"], bbs["total"], bbs["possible"], bbs["can_get"]), (80, 500, 80, 0))

    def test_manual_mode_partial_with_unopened_and_success(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "社区签到已完成，跳过"),
            ("bbs", "看帖任务未开启，跳过"),
            ("bbs", "正在点赞: 帖子A"),
            ("bbs", "点赞成功: 帖子A"),
            ("bbs", "正在分享: 帖子A"),
            ("bbs", "分享成功: 帖子A"),
            ("bbs", "社区任务结束：今日已得 20，还能获得 60，当前总计 100"),
            ("bbs", "米游币任务汇总：成功 2，失败 0，跳过 2，今日总共可获得 80，实际已获得 20，本次新增 20"),
            ("bbs", "米游币成功项：点赞 帖子A; 分享 帖子A"),
        ], config=self._cfg(smart=False))
        bbs = snap["bbs"]
        self.assertEqual(
            {i["key"]: i["status"] for i in bbs["items"]},
            {"checkin": "skipped", "read": "skipped", "like": "done", "share": "done"},
        )
        self.assertEqual(bbs["counts"], {"read": 0, "like": 1, "share": 1})
        self.assertEqual([f["status"] for f in bbs["forums"]], ["skipped", "skipped"])

    def test_no_valid_forum_marks_checkin_failed(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "未选择有效版块，请在米游币任务中选择版块"),
            ("bbs", "米游币任务汇总：成功 0，失败 1，跳过 3，今日总共可获得 80，实际已获得 0，本次新增 0"),
        ], config=self._cfg(forums=[]))
        bbs = snap["bbs"]
        self.assertEqual(bbs["forums"], [])
        self.assertEqual({i["key"]: i["status"] for i in bbs["items"]}["checkin"], "failed")
        self.assertEqual(bbs["failures"], ["未选择有效版块"])

    def test_task_state_fetch_failed_marks_all_failed(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "正在获取米游币任务状态"),
            ("bbs", "米游币任务状态请求异常: QA network"),
            ("bbs", "任务状态获取失败，请检查 cookie/stoken"),
        ], config=self._cfg())
        bbs = snap["bbs"]
        self.assertIs(bbs["ran"], True)
        self.assertEqual([i["status"] for i in bbs["items"]], ["failed"] * 4)
        self.assertIn("任务状态获取失败，请检查 cookie/stoken", bbs["failures"])
        self.assertEqual([f["status"] for f in bbs["forums"]], ["not_run", "not_run"])

    def test_posts_list_failure_marks_interactions_failed(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "智能模式本次执行任务：看帖任务 × 3、点赞任务 × 5、分享任务 × 1"),
            ("bbs", "正在获取帖子列表"),
            ("bbs", "帖子列表请求异常: QA posts down"),
            ("bbs", "获取帖子列表失败，无法执行看帖/点赞/分享"),
            ("bbs", "米游币任务汇总：成功 1，失败 1，跳过 2，今日总共可获得 80，实际已获得 10，本次新增 10"),
            ("bbs", "米游币成功项：大别野社区签到"),
            ("bbs", "米游币失败项：获取帖子列表失败"),
        ], config=self._cfg(forums=[5]))
        by_key = {i["key"]: i["status"] for i in snap["bbs"]["items"]}
        self.assertEqual(by_key, {"checkin": "done", "read": "failed", "like": "failed", "share": "failed"})
        self.assertEqual(snap["bbs"]["failures"], ["获取帖子列表失败"])

    def test_failures_list_capped_and_truncated(self):
        entries = "; ".join(f"看帖 帖子{i} 原因" for i in range(30))
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "智能模式本次执行任务：看帖任务 × 30"),
            ("bbs", f"米游币失败项：{entries}"),
        ], config=self._cfg())
        failures = snap["bbs"]["failures"]
        self.assertEqual(len(failures), 20)
        self.assertEqual(failures[0], "看帖 帖子0 原因")
        self.assertEqual({i["key"]: i["status"] for i in snap["bbs"]["items"]}["read"], "failed")

    def test_summary_without_direct_messages_still_maps_states(self):
        snap = self.run_messages([
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 0，还可获得 80，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "智能模式本次执行任务：点赞任务 × 1"),
            ("bbs", "米游币成功项：大别野社区签到"),
            ("bbs", "米游币失败项：点赞 帖子X 请求异常: QA down"),
            ("bbs", "社区任务结束：今日已得 10，还能获得 70，当前总计 100"),
            ("bbs", "米游币任务汇总：成功 1，失败 1，跳过 2，今日总共可获得 80，实际已获得 10，本次新增 10"),
        ], config=self._cfg(forums=[5]))
        bbs = snap["bbs"]
        self.assertEqual({f["id"]: f["status"] for f in bbs["forums"]}, {"5": "done"})
        self.assertEqual(
            {i["key"]: i["status"] for i in bbs["items"]},
            {"checkin": "done", "read": "skipped", "like": "failed", "share": "skipped"},
        )
        self.assertEqual(bbs["counts"], {"read": 0, "like": 0, "share": 0})
        self.assertEqual(bbs["failures"], ["点赞 帖子X 请求异常: QA down"])

    def test_stage_exception_marks_bbs_failed(self):
        snap = self.run_messages([
            ("bbs", "米游币失败项：米游币任务执行异常: QA stage boom"),
        ], config=self._cfg())
        bbs = snap["bbs"]
        self.assertIs(bbs["ran"], True)
        self.assertEqual([i["status"] for i in bbs["items"]], ["failed"] * 4)
        self.assertTrue(any("QA stage boom" in item for item in bbs["failures"]))


# ---------------------------------------------------------------------------
# 持久化 / 重启 / 损坏文件 / 跨天
# ---------------------------------------------------------------------------
class PersistenceTests(_TrackerCase):
    def test_finish_persists_json_and_new_instance_reads_today_data(self):
        snap = self.run_messages([
            ("task", "# 账号 1/1: 测试账号"),
            ("bbs", "== 米游币社区任务 =="),
            ("bbs", "米游币今日进度：已获得 80，还可获得 0，预计总共可获得 80"),
            ("bbs", "智能模式本次执行任务：社区签到"),
            ("bbs", "正在进行大别野社区签到"),
            ("bbs", "大别野 社区签到成功"),
            ("bbs", "社区任务结束：今日已得 80，还能获得 0，当前总计 999"),
            ("bbs", "米游币任务汇总：成功 1，失败 0，跳过 0，今日总共可获得 80，实际已获得 80，本次新增 0"),
            ("bbs", "米游币成功项：大别野社区签到"),
        ], config=make_config(game=False, bbs=True, forums=[5]))
        self.assertTrue(self.path.is_file())
        raw = self.path.read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw), snap)
        self.assertNotIn("cookie", raw)
        self.assertNotIn("stoken", raw)
        self.assertNotIn("device_fp", raw)
        # 重启（新实例）读回今天的数据
        restarted = DailyStatus(
            self.path,
            config_provider=lambda: make_config(game=False, bbs=True, forums=[5]),
            today_fn=lambda: TODAY,
        )
        reloaded = restarted.snapshot()
        self.assertEqual(reloaded, snap)
        self.assertIs(reloaded["ran"], True)
        self.assertIs(reloaded["running"], False)
        self.assertEqual(reloaded["bbs"]["forums"][0]["status"], "done")
        self.assertEqual(reloaded["bbs"]["received"], 80)
        self.assertEqual(restarted.path, self.path)

    def test_restart_with_stale_running_flag_reads_back_as_finished(self):
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 签到成功，奖励 「原石」x60")])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["running"] = True
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        restarted = DailyStatus(self.path, config_provider=lambda: self.config, today_fn=lambda: TODAY)
        snap = restarted.snapshot()
        self.assertIs(snap["running"], False)
        self.assertIs(snap["ran"], True)
        self.assertEqual(snap["game"]["games"][0]["items"][0]["status"], "done")

    def test_old_date_file_is_ignored_and_shows_fresh_today(self):
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 签到成功，奖励 「原石」x60")])
        self.today = "2026-12-25"
        snap = self.tracker.snapshot()
        self.assertEqual(snap["date"], "2026-12-25")
        self.assertIs(snap["ran"], False)
        self.assertEqual(snap["game"]["games"][0]["status"], "not_run")
        self.assertEqual(snap["game"]["games"][0]["items"], [])
        # 新的一天再运行会覆盖旧文件
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 今日已签到，奖励 「原石」x60")])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["date"], "2026-12-25")
        self.assertEqual(data["game"]["games"][0]["items"][0]["status"], "already")
        # 只保留当天一个文件，不堆积历史
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["daily-status.json"])

    def test_corrupt_or_malformed_files_fall_back_safely(self):
        cases = [
            "{not json",
            "",
            "[]",
            json.dumps({"date": TODAY}),
            json.dumps({"date": TODAY, "ran": "yes", "game": {}, "cloud": {}, "bbs": {}}),
            json.dumps({"date": TODAY, "ran": True, "game": [], "cloud": {}, "bbs": {}}),
            json.dumps({"date": TODAY, "ran": False, "game": {}, "cloud": {}, "bbs": {}, "updated_at": 123}),
        ]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(raw, encoding="utf-8")
                errors: list[str] = []
                tracker = DailyStatus(
                    self.path,
                    config_provider=lambda: self.config,
                    today_fn=lambda: TODAY,
                    on_error=errors.append,
                )
                snap = tracker.snapshot()
                self.assertEqual(snap["date"], TODAY)
                self.assertIs(snap["ran"], False)
                self.assertEqual(len(snap["game"]["games"]), 3)
                self.assertEqual([f["id"] for f in snap["bbs"]["forums"]], ["5", "2"])
                # 仍可正常开始新运行
                tracker.begin_run(self.config)
                tracker.on_message("# 账号 1/1: 测试账号", "task")
                tracker.finish_run()
                self.assertEqual(tracker.snapshot()["date"], TODAY)

    def test_missing_file_is_silent(self):
        errors: list[str] = []
        tracker = DailyStatus(self.path, config_provider=lambda: self.config, today_fn=lambda: TODAY, on_error=errors.append)
        self.assertEqual(tracker.snapshot()["ran"], False)
        self.assertEqual(errors, [])

    def test_atomic_write_leaves_no_temp_files(self):
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 签到成功，奖励 「原石」x60")])
        names = sorted(p.name for p in self.path.parent.iterdir())
        self.assertEqual(names, ["daily-status.json"])
        self.assertEqual(self.errors, [])

    def test_save_failure_does_not_break_run_or_raise(self):
        tracker = DailyStatus(
            self.path,
            config_provider=lambda: self.config,
            today_fn=lambda: TODAY,
            on_error=self.errors.append,
        )
        with patch("momolauncher.service.daily_status.os.replace", side_effect=OSError("disk full")):
            tracker.begin_run(self.config)
            tracker.on_message("# 账号 1/1: 测试账号", "task")
            tracker.on_message("== 原神 ==", "game")
            tracker.on_message("甲(100000001) 签到成功，奖励 「原石」x60", "game")
            tracker.finish_run()
        snap = tracker.snapshot()
        self.assertIs(snap["ran"], True)
        self.assertIs(snap["running"], False)
        self.assertEqual(snap["game"]["games"][0]["items"][0]["status"], "done")
        self.assertTrue(any("写入失败" in message for message in self.errors))
        # 首次错误上报后不再重复刷日志
        self.assertEqual(len(self.errors), 1)
        # 失败时不留下临时文件
        if self.path.parent.exists():
            self.assertEqual([p.name for p in self.path.parent.iterdir() if p.name.endswith(".tmp")], [])

    def test_messages_between_runs_update_updated_at_and_do_not_leak_across_days(self):
        clock = SeqClock()
        tracker = DailyStatus(
            self.path,
            config_provider=lambda: self.config,
            today_fn=lambda: self.today,
            time_fn=clock,
            on_error=self.errors.append,
        )
        tracker.begin_run(self.config)
        start_updated = tracker.snapshot()["updated_at"]
        tracker.on_message("== 原神 ==", "game")
        tracker.on_message("甲(100000001) 签到成功，奖励 「原石」x60", "game")
        changed_updated = tracker.snapshot()["updated_at"]
        tracker.finish_run()
        final_updated = tracker.snapshot()["updated_at"]
        self.assertNotEqual(start_updated, changed_updated)
        self.assertNotEqual(changed_updated, final_updated)

    def test_second_run_same_day_replaces_results(self):
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 签到失败: boom")])
        self.assertEqual(self.tracker.snapshot()["game"]["games"][0]["status"], "failed")
        self.run_messages([("game", "== 原神 =="), ("game", "甲(100000001) 今日已签到，奖励 「原石」x60")])
        snap = self.tracker.snapshot()
        self.assertEqual(snap["game"]["games"][0]["status"], "done")
        self.assertEqual(snap["game"]["games"][0]["items"][0]["status"], "already")

    def test_on_message_without_begin_run_is_ignored(self):
        self.assertIs(self.tracker.on_message("== 原神 ==", "game"), False)
        self.assertEqual(self.tracker.snapshot()["ran"], False)
        self.tracker.finish_run()  # 不抛错


# ---------------------------------------------------------------------------
# WebApp / GET /api/status 集成
# ---------------------------------------------------------------------------
def _web_config() -> dict:
    return {
        "enable": True,
        "accounts": [{
            "name": "测试账号",
            "stuid": "10001",
            "stoken": "QA_FAKE_STOKEN",
            "cookie": "ltoken_v2=t; ltuid_v2=1",
            "mid": "",
        }],
        "device": {"id": "qa-device-id", "fp": "abcdefabcdefa", "fp_source": "server", "fp_time": 1700000000,
                   "name": "QA Phone", "model": "QA", "brand": "QA", "os_version": "14"},
        "features": {"game_checkin": True, "cloud_game_checkin": True, "bbs_tasks": True},
        "games": {"enabled": ["genshin", "zzz"], "black_list": {}},
        "cloud_games": {"enabled": ["genshin"]},
        "bbs": {"smart_mode": True, "forums": [5, 2], "checkin": True, "read": True, "like": True, "share": True,
                "cancel_like": False, "post_limit": 2, "delay_seconds": [0, 0]},
        "web": {"host": "127.0.0.1", "port": 0, "password": ""},
        "update": {"check_on_start": False, "check_interval_hours": 6},
        "schedule": {"enable": False, "run_on_start": False},
        "shop_exchange": {"enable": False},
        "storage": {"data_dir": "data", "credentials_file": "credentials.yaml", "log_dir": "logs", "log_file": "momolauncher.log"},
    }


class DailyStatusWebAppTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self.config_path = self.root / "config.yaml"
        save_config(self.config_path, _web_config())
        self._p1 = patch.object(web_mod, "configure_logger", lambda *a, **k: None)
        self._p2 = patch.object(web_mod, "append_log", lambda *a, **k: None)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p1.stop)
        self.app = WebApp(self.config_path, host="127.0.0.1", port=0)
        self.server, _ = web_mod.create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self._previous = getattr(web_mod.Handler, "app", None)
        web_mod.Handler.app = self.app
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._close_server)

    def _close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        if self._previous is None:
            try:
                del web_mod.Handler.app
            except AttributeError:
                pass
        else:
            web_mod.Handler.app = self._previous

    def get_status(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/status")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_status_before_any_run_has_full_daily_tasks_structure(self):
        body = self.get_status()
        daily = body["daily_tasks"]
        self.assertEqual(daily["date"], time.strftime("%Y-%m-%d"))
        self.assertIs(daily["ran"], False)
        self.assertIs(daily["running"], False)
        self.assertEqual(daily["updated_at"], "")
        self.assertEqual([g["key"] for g in daily["game"]["games"]], ["genshin", "zzz"])
        self.assertEqual([g["key"] for g in daily["cloud"]["games"]], ["genshin"])
        self.assertEqual([f["id"] for f in daily["bbs"]["forums"]], ["5", "2"])
        self.assertEqual([i["key"] for i in daily["bbs"]["items"]], ITEM_KEYS)
        self.assertTrue(all(g["status"] == "not_run" for g in daily["game"]["games"]))
        self.assertIsNone(body["task_verification"])

    def test_run_all_feeds_messages_updates_status_and_persists_across_restart(self):
        self.assertFalse((self.root / "data" / "daily-status.json").exists())
        holder: dict = {}

        def fake_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None, manual_challenge=None):
            holder["running_during"] = self.get_status()["daily_tasks"]["running"]
            holder["manual"] = manual_challenge
            emit_component("# 账号 1/1: 测试账号", "task")
            emit_component("== 原神 ==", "game")
            emit_component("正在获取原神绑定角色", "game")
            emit_component("旅行者(100000001) 签到成功，奖励 「原石」x60", "game")
            emit_component("== 绝区零 ==", "game")
            emit_component("绳匠(200000001) 今日已签到，奖励 「菲林」x20", "game")
            emit_component("游戏社区签到汇总：成功 2，失败 0，跳过 0", "game")
            emit_component("== 云游戏签到 ==", "cloud")
            emit_component("正在进行云原神签到", "cloud")
            emit_component("云原神 签到成功，获得 15 分钟免费时长", "cloud")
            emit_component("云游戏签到汇总：成功 1，失败 0，跳过 0", "cloud")
            emit_component("== 米游币社区任务 ==", "bbs")
            emit_component("米游币今日进度：已获得 60，还可获得 20，预计总共可获得 80", "bbs")
            emit_component("智能模式本次执行任务：社区签到", "bbs")
            emit_component("正在进行大别野社区签到", "bbs")
            emit_component("大别野 社区签到成功", "bbs")
            emit_component("正在进行原神社区签到", "bbs")
            emit_component("原神 社区签到成功（今日已签到）", "bbs")
            emit_component("智能模式本次执行任务：看帖任务 × 1", "bbs")
            emit_component("正在获取帖子列表", "bbs")
            emit_component("正在浏览: 帖子A", "bbs")
            emit_component("阅读成功: 帖子A", "bbs")
            emit_component("社区任务结束：今日已得 75，还能获得 5，当前总计 888", "bbs")
            emit_component("米游币任务汇总：成功 3，失败 0，跳过 2，今日总共可获得 80，实际已获得 75，本次新增 15", "bbs")
            emit_component("米游币成功项：大别野社区签到; 原神社区签到; 看帖 帖子A", "bbs")
            return []

        with patch.object(web_mod, "run_tasks", fake_run_tasks):
            self.assertEqual(self.app.run_all(), [])
        self.assertIs(holder["running_during"], True)
        self.assertIs(holder["manual"].__self__, self.app.task_verification)
        daily = self.get_status()["daily_tasks"]
        self.assertIs(daily["ran"], True)
        self.assertIs(daily["running"], False)
        self.assertNotEqual(daily["updated_at"], "")
        g = {x["key"]: x for x in daily["game"]["games"]}
        self.assertEqual(g["genshin"]["status"], "done")
        self.assertEqual(g["genshin"]["items"][0]["role"], "旅行者(100000001)")
        self.assertEqual(g["genshin"]["items"][0]["reward"], "「原石」x60")
        self.assertEqual(g["zzz"]["status"], "done")
        self.assertEqual(g["zzz"]["items"][0]["status"], "already")
        self.assertEqual(daily["cloud"]["games"][0]["status"], "done")
        self.assertEqual(daily["cloud"]["games"][0]["note"], "获得 15 分钟")
        bbs = daily["bbs"]
        self.assertEqual(bbs["forums"], [
            {"id": "5", "name": "大别野", "status": "done", "note": ""},
            {"id": "2", "name": "原神", "status": "already", "note": ""},
        ])
        self.assertEqual({i["key"]: i["status"] for i in bbs["items"]},
                         {"checkin": "done", "read": "done", "like": "skipped", "share": "skipped"})
        self.assertEqual(bbs["counts"], {"read": 1, "like": 0, "share": 0})
        self.assertEqual((bbs["received"], bbs["can_get"], bbs["possible"], bbs["total"]), (75, 5, 80, 888))
        status_file = self.root / "data" / "daily-status.json"
        self.assertTrue(status_file.is_file())
        self.assertEqual(json.loads(status_file.read_text(encoding="utf-8")), daily)

        # 重新创建 WebApp（模拟重启）→ 今天的数据仍能读回
        app2 = WebApp(self.config_path, host="127.0.0.1", port=0)
        reloaded = app2.daily_status.snapshot()
        self.assertEqual(reloaded, daily)
        self.assertIs(reloaded["running"], False)

    def test_parse_failure_never_breaks_task_execution_or_logging(self):
        def fake_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None, manual_challenge=None):
            emit_component("== 原神 ==", "game")
            emit_component("旅行者(100000001) 签到成功，奖励 「原石」x60", "game")
            emit_component("--- 最后一条 ---", "task")
            return []

        with patch.object(web_mod, "run_tasks", fake_run_tasks), patch.object(
            self.app.daily_status, "on_message", side_effect=RuntimeError("QA parser boom")
        ):
            self.assertEqual(self.app.run_all(), [])
        daily = self.get_status()["daily_tasks"]
        self.assertIs(daily["ran"], True)
        self.assertIs(daily["running"], False)
        logs = "\n".join(self.get_status()["logs"])
        self.assertIn("== 原神 ==", logs)
        self.assertIn("--- 最后一条 ---", logs)

    def test_run_all_exception_still_finishes_running_flag(self):
        def boom(*args, **kwargs):
            raise RuntimeError("QA boom")

        with patch.object(web_mod, "run_tasks", boom):
            with self.assertRaises(RuntimeError):
                self.app.run_all()
        daily = self.get_status()["daily_tasks"]
        self.assertIs(daily["ran"], True)
        self.assertIs(daily["running"], False)

    def test_run_all_is_compatible_with_old_style_run_tasks_double(self):
        calls: list[dict] = []

        def old_style_run_tasks(config, config_path, account_name=None, games_only=False, bbs_only=False, only_games=None, emit=None, emit_component=None):
            calls.append({"config_path": config_path})
            emit_component("== 原神 ==", "game")
            emit_component("旅行者(100000001) 签到成功，奖励 「原石」x60", "game")
            return []

        with patch.object(web_mod, "run_tasks", old_style_run_tasks):
            self.assertEqual(self.app.run_all(), [])
        self.assertEqual(len(calls), 1)
        daily = self.get_status()["daily_tasks"]
        self.assertEqual(daily["game"]["games"][0]["status"], "done")
        self.assertEqual(daily["game"]["games"][0]["items"][0]["role"], "旅行者(100000001)")


# ---------------------------------------------------------------------------
# 真实 tasks 输出回放（验证解析器对真实 f-string 文案的兼容）
# ---------------------------------------------------------------------------
REAL_ACCOUNT = {
    "name": "测试账号",
    "stuid": "10001",
    "stoken": "QA_FAKE_STOKEN",
    "cookie": "ltoken_v2=t; ltuid_v2=1",
    "mid": "",
}
REAL_DEVICE = {
    "id": "qa-device-id",
    "fp": "abcdefabcdefa",
    "fp_source": "server",
    "fp_time": 1700000000,
    "name": "QA Phone",
    "model": "QA",
    "brand": "QA",
    "os_version": "14",
}


class _RoutingClient:
    """按 URL 路由的假客户端，用于运行真实 GameCheckin / BbsTasks 输出。"""

    def __init__(self, routes):
        self.routes = {key: list(value) for key, value in routes.items()}
        self.calls = []

    def _next(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        queue = self.routes.get(url)
        if not queue:
            raise AssertionError(f"unexpected {method} {url}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get_json(self, url, **kwargs):
        return self._next("GET", url, kwargs)

    def post_json(self, url, **kwargs):
        return self._next("POST", url, kwargs)


class RealTaskOutputReplayTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = pathlib.Path(self._tmp.name) / "data" / "daily-status.json"

    def _tracker(self, config):
        self.config = config
        return DailyStatus(
            self.path,
            config_provider=lambda: self.config,
            today_fn=lambda: TODAY,
            on_error=lambda message: (_ for _ in ()).throw(AssertionError(message)),
        )

    def test_real_game_checkin_output_is_parsed(self):
        role = {"game_biz": "hk4e_cn", "region": "cn_gf01", "game_uid": "100000001", "nickname": "旅行者"}
        game = c.GAMES["genshin"]
        client = _RoutingClient({
            c.ACCOUNT_ROLES_URL: [{"retcode": 0, "data": {"list": [role]}}],
            game["home_url"]: [{"retcode": 0, "data": {"awards": [{"name": "原石", "cnt": 60}]}}],
            game["info_url"]: [{"retcode": 0, "data": {"is_sign": False, "total_sign_day": 2}}],
            game["sign_url"]: [{"retcode": 0, "message": "OK", "data": {}}],
        })
        config = make_config(game=True, cloud=False, bbs=False, games=("genshin",))
        config["device"] = dict(REAL_DEVICE)
        config["bbs"]["delay_seconds"] = [0, 0]
        account = {**REAL_ACCOUNT, "stoken": ""}  # 不触发 stoken 刷新换票
        emitted: list[str] = []
        messages = GameCheckin(client, config, account, emit=emitted.append).run()
        self.assertIn("旅行者(100000001) 签到成功，奖励 「原石」x60", messages)
        tracker = self._tracker(config)
        tracker.begin_run(config)
        tracker.on_message("# 账号 1/1: 测试账号", "task")
        for message in messages:
            tracker.on_message(message, "game")
        tracker.finish_run()
        snap = tracker.snapshot()
        games = snap["game"]["games"]
        self.assertEqual([g["key"] for g in games], ["genshin"])
        self.assertEqual(games[0]["status"], "done")
        self.assertEqual(games[0]["items"], [
            {"account": "测试账号", "role": "旅行者(100000001)", "status": "done",
             "reward": "「原石」x60", "note": ""},
        ])
        self.assertEqual(snap["cloud"]["ran"], False)
        self.assertEqual(snap["bbs"]["ran"], False)

    def test_real_bbs_tasks_manual_flow_output_is_parsed(self):
        state_initial = {"retcode": 0, "data": {
            "can_get_points": 80, "already_received_points": 0, "total_points": 200, "states": [],
        }}
        state_after_sign = {"retcode": 0, "data": {
            "can_get_points": 60, "already_received_points": 20, "total_points": 200,
            "states": [{"mission_key": "continuous_sign", "is_get_award": True}],
        }}
        state_final = {"retcode": 0, "data": {
            "can_get_points": 0, "already_received_points": 80, "total_points": 200,
            "states": [{"mission_key": "continuous_sign", "is_get_award": True}],
        }}
        posts = [{"post": {"post_id": f"p{i}", "subject": f"帖子{i}"}} for i in range(1, 7)]
        client = _RoutingClient({
            c.BBS_TASKS_URL: [state_initial, state_after_sign, state_final],
            c.BBS_POST_LIST_URL: [{"retcode": 0, "data": {"list": posts}}],
            c.BBS_DETAIL_URL: [{"retcode": 0, "message": "OK"} for _ in range(3)],
            c.BBS_SHARE_URL: [{"retcode": 0, "message": "OK"}],
            c.BBS_SIGN_URL: [{"retcode": 1034, "message": "risk", "data": None},
                             {"retcode": 0, "message": "OK", "data": {}}],
            c.BBS_LIKE_URL: [{"retcode": 0, "message": "OK"} for _ in range(5)],
        })
        config = make_config(game=False, cloud=False, bbs=True, forums=(5,), smart=True)
        config["device"] = dict(REAL_DEVICE)
        config["bbs"].update({"read": True, "like": True, "share": True, "cancel_like": False, "post_limit": 5})
        scenes: list[str] = []
        emitted: list[str] = []

        def manual(scene, account, device, task_client):
            scenes.append(scene)
            self.assertIs(task_client, client)
            return "QA_CHALLENGE_REAL_BBS"

        messages = BbsTasks(
            client, config, dict(REAL_ACCOUNT), emit=emitted.append, manual_challenge=manual
        ).run()
        self.assertEqual(scenes, ["大别野 社区签到"])
        self.assertIn("大别野 社区签到成功", messages)
        self.assertTrue(any(m.startswith("米游币成功项：") for m in messages))
        sign_posts = [call for call in client.calls if call[0] == "POST" and call[1] == c.BBS_SIGN_URL]
        self.assertEqual(len(sign_posts), 2)
        self.assertEqual(sign_posts[1][2]["headers"].get("x-rpc-challenge"), "QA_CHALLENGE_REAL_BBS")
        self.assertNotIn("x-rpc-challenge", sign_posts[0][2]["headers"])

        tracker = self._tracker(config)
        tracker.begin_run(config)
        tracker.on_message("# 账号 1/1: 测试账号", "task")
        for message in emitted:
            tracker.on_message(message, "bbs")
        tracker.finish_run()
        bbs = tracker.snapshot()["bbs"]
        self.assertIs(bbs["ran"], True)
        self.assertEqual(bbs["forums"], [{"id": "5", "name": "大别野", "status": "done", "note": ""}])
        self.assertEqual({i["key"]: i["status"] for i in bbs["items"]},
                         {"checkin": "done", "read": "done", "like": "done", "share": "done"})
        self.assertEqual(bbs["counts"], {"read": 3, "like": 5, "share": 1})
        self.assertEqual(bbs["failures"], [])
        self.assertEqual(bbs["received"], 80)
        self.assertEqual(bbs["can_get"], 0)
        self.assertGreaterEqual(bbs["possible"], 80)
        self.assertEqual(bbs["total"], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
