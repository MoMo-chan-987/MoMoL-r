# -*- coding: utf-8 -*-
"""接口常量与业务映射。"""

from typing import Any

BBS_VERSION = "2.106.2"
QR_LOGIN_VERSION = "2.102.1"
PASSPORT_APP_VERSION = "2.90.1"
PASSPORT_SDK_VERSION = "2.44.0"

# K2，必须和 BBS_VERSION 配套；不匹配时分享接口会返回 -10001 invalid request
BBS_SALT = "f70f2a3fb531ea0960674df467b5ee4c"
BBS_WEB_SALT = "G1ktdwFL4IyGkHuuWSmz0wUe9Db9scyK"
BBS_X6_SALT = "t0qEgfub6cvueAPgR5m9aQWWVciEer7v"
PASSPORT_X4_SALT = "xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs"
PASSPORT_APP_SALT = "dDIQHbKOdaPaLuvQKVzUzqdeCaxjtaPV"
PASSPORT_EXCHANGE_SALT = "JwYDpKvLj6MrMqqYU6jTKF17KNO2PXoS"

PASSPORT_APP_ID = "bll8iq97cem8"
QRCODE_APP_APP_ID = "ddxf5dufpuyo"

TAKUMI_API = "https://api-takumi.mihoyo.com"
BBS_API = "https://bbs-api.miyoushe.com"
PASSPORT_API = "https://passport-api.mihoyo.com"
ZZZ_ACT_API = "https://act-nap-api.mihoyo.com"

ACCOUNT_ROLES_URL = f"{TAKUMI_API}/binding/api/getUserGameRolesByCookie"

# 原神「实时便笺」：与游戏内便笺同源，只读查询原粹树脂和洞天财瓮（洞天宝钱）。
# 该接口使用 4X salt 的 DS2（x-rpc-client_type=5），并要求带服务端签发的
# x-rpc-device_fp；缺少指纹时接口会返回 5003（message 为空），不是登录失效。
# 2026-12-23 实测：2.11.1 + PASSPORT_X4_SALT + 现有 getFp 设备指纹可用。
GAME_RECORD_API = "https://api-takumi-record.mihoyo.com"
GENSHIN_DAILY_NOTE_URL = f"{GAME_RECORD_API}/game_record/app/genshin/api/dailyNote"
GAME_RECORD_APP_VERSION = "2.11.1"
GAME_RECORD_REFERER = "https://webstatic.mihoyo.com/"
GAME_RECORD_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# 实时便笺触发 1034 后的 game_record 人机验证链。x-rpc-challenge_path 必须与真正
# 被拦截的业务路径一致，且不包含域名与查询参数（2026-12-23 实测 create 返回 0）。
GENSHIN_DAILY_NOTE_VERIFY_PATH = "/game_record/app/genshin/api/dailyNote"
GAME_RECORD_CREATE_VERIFICATION_URL = f"{GAME_RECORD_API}/game_record/app/card/wapi/createVerification"
GAME_RECORD_VERIFY_VERIFICATION_URL = f"{GAME_RECORD_API}/game_record/app/card/wapi/verifyVerification"


def luna_endpoints(api: str, signgame: str) -> dict[str, Any]:
    """签到接口按游戏分路径（/event/luna/<signgame>/...），还必须带同名的 x-rpc-signgame 头。

    旧的不带游戏段的 /event/luna/... 正在灰度下线，部分账号会返回 -500001。"""
    base = f"{api}/event/luna/{signgame}"
    return {
        "home_url": f"{base}/home?lang=zh-cn",
        "info_url": f"{base}/info?lang=zh-cn",
        "sign_url": f"{base}/sign",
        "extra_headers": {"x-rpc-signgame": signgame},
    }


BBS_TASKS_URL = f"{BBS_API}/apihub/wapi/getUserMissionsState"
BBS_SIGN_URL = f"{BBS_API}/apihub/app/api/signIn"
BBS_POST_LIST_URL = f"{BBS_API}/post/api/getForumPostList"
BBS_DETAIL_URL = f"{BBS_API}/post/api/getPostFull"
BBS_SHARE_URL = f"{BBS_API}/apihub/api/getShareConf"
BBS_LIKE_URL = f"{BBS_API}/post/api/post/upvote"
BBS_CREATE_VERIFICATION_URL = f"{BBS_API}/misc/api/createVerification?is_high=true"
BBS_VERIFY_VERIFICATION_URL = f"{BBS_API}/misc/api/verifyVerification"
BBS_USER_INFO_URL = f"{BBS_API}/user/api/getUserFullInfo"

MALL_POINT_URL = f"{TAKUMI_API}/common/homutreasure/v1/web/user/point"
MALL_GOODS_LIST_URL = f"{TAKUMI_API}/mall/v1/web/goods/list"
MALL_GOOD_DETAIL_URL = f"{TAKUMI_API}/mall/v1/web/goods/detail"
MALL_EXCHANGE_URL = "https://api-takumi.miyoushe.com/mall/v1/web/goods/exchange"
MALL_ADDRESS_URL = f"{TAKUMI_API}/account/address/list"
DEVICE_FP_URL = "https://public-data-api.mihoyo.com/device-fp/api/getFp"

QRCODE_FETCH_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/createQRLogin"
QRCODE_QUERY_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/queryQRLoginStatus"
PASSPORT_WEB_QR_CREATE_URL = f"{PASSPORT_API}/account/ma-cn-passport/web/createQRLogin"
PASSPORT_WEB_QR_QUERY_URL = f"{PASSPORT_API}/account/ma-cn-passport/web/queryQRLoginStatus"
PASSPORT_APP_QR_SCAN_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/scanQRLogin"
PASSPORT_APP_QR_CONFIRM_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/confirmQRLogin"
LOGIN_CAPTCHA_URL = f"{PASSPORT_API}/account/ma-cn-verifier/verifier/createLoginCaptcha"
LOGIN_BY_MOBILE_CAPTCHA_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/loginByMobileCaptcha"
TOKEN_EXCHANGE_URL = f"{PASSPORT_API}/account/ma-cn-session/app/exchange"
CLOUD_SDK_MDK_VERSION = "2.57.0"

WEBVIEW_CHROME_VERSION = "103.0.5060.129"

# 没有设备档案可用时的兜底 UA（头像、服务器时间校准等与设备身份无关的请求）；
# 带设备身份的请求用 core.device.mobile_ua
DEFAULT_MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
    f"Chrome/{WEBVIEW_CHROME_VERSION} Mobile Safari/537.36 miHoYoBBS/{BBS_VERSION}"
)

QR_MOBILE_UA = (
    f"Mozilla/5.0 (Linux; Android 12) Mobile miHoYoBBS/{QR_LOGIN_VERSION}"
)

PASSPORT_APP_UA = f"Mozilla/5.0 miHoYoBBS/{PASSPORT_APP_VERSION} Capture/2.2.0"

# 仅保留国服：原神、绝区零、星布谷地。国际服（HoYoLAB）、星穹铁道、崩坏3、
# 未定事件簿、崩坏学园2 已从 MoMoLauncher 中移除。
GAMES = {
    "genshin": {
        "name": "原神",
        "role": "旅行者",
        "game_biz": "hk4e_cn",
        "act_id": "e202311201442471",
        **luna_endpoints(TAKUMI_API, "hk4e"),
    },
    "zzz": {
        "name": "绝区零",
        "role": "绳匠",
        "game_biz": "nap_cn",
        "act_id": "e202406242138391",
        **luna_endpoints(ZZZ_ACT_API, "zzz"),
    },
    "planet": {
        "name": "星布谷地",
        "role": "种星人",
        "game_biz": "hyg_cn",
        "act_id": "e202611241658231",
        **luna_endpoints(TAKUMI_API, "hyg"),
        "sign_url": f"{TAKUMI_API}/event/luna/hyg/sign?lang=zh-cn",
    },
}

CLOUD_GAMES = {
    "genshin": {
        "name": "云原神",
        "coin_name": "米云币",
        "game_biz": "hk4e_cn",
        "app_id": 4,
        "channel_id": 1,
        "app_key": "d0d3a7342df2026a70f650b907800111",
        "passport_app_id": "c76ync6mutq8",
        "combo_web_login_url": "https://hk4e-sdk.mihoyo.com/hk4e_cn/combo/granter/login/webLogin",
        "sign_url": "https://api-cloudgame.mihoyo.com/hk4e_cg_cn/wallet/wallet/get",
        "host": "api-cloudgame.mihoyo.com",
        "referer": "https://ys.mihoyo.com/",
    },
    "zzz": {
        "name": "云绝区零",
        "coin_name": "邦邦点",
        "game_biz": "nap_cn",
        "app_id": 12,
        "channel_id": 1,
        "app_key": "8844b676f3268c082a56021d9f47a206",
        "passport_app_id": "d47umitaylmo",
        "combo_web_login_url": "https://nap-sdk.mihoyo.com/nap_cn/combo/granter/login/webLogin",
        "sign_url": "https://cg-nap-api.mihoyo.com/nap_cn/cg/wallet/wallet/get",
        "host": "cg-nap-api.mihoyo.com",
        "referer": "",
    },
}

# 保留的米游社论坛版块：2 原神、5 大别野、8 绝区零、9 崩坏：因缘精灵、10 星布谷地。
PLANET_BBS_GID = 10
BBS_FORUMS = {
    2: {"id": "2", "forum_id": "26", "name": "原神"},
    5: {"id": "5", "forum_id": "34", "name": "大别野"},
    8: {"id": "8", "forum_id": "57", "name": "绝区零"},
    9: {"id": "9", "forum_id": "948", "name": "崩坏：因缘精灵"},
    PLANET_BBS_GID: {"id": str(PLANET_BBS_GID), "forum_id": "950", "name": "星布谷地"},
}

# 支持的游戏 / 云游戏 / 论坛 key（供配置规范化过滤旧值使用）
SUPPORTED_GAME_KEYS = tuple(GAMES)
SUPPORTED_BBS_FORUM_IDS = tuple(BBS_FORUMS)
