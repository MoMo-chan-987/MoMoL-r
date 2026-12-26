# MoMoLauncher 桌面版说明

> 本文面向使用、排查和维护 MoMoLauncher 桌面版的用户与开发者。当前版本 `12261`，仅支持 Windows 11 x64。安装包未做代码签名，首次运行可能触发 SmartScreen；内置的 `Ex_M` 是第三方未签名程序，详见 §5 与 §8。账号数据只保存在本机、不会上传 GitHub；防泄漏机制与每次发版检查见 [privacy.md](privacy.md)。从 12242 起不再提供独立浏览器 Web UI；桌面窗口的内嵌本地界面与 CLI 保留，详见 §1.1 与 §2。

## 0. 当前界面（2026-12 UI 重构，Gate B/C）

本节描述当前产品界面。下文若仍出现旧版「顶部三标签滑条」「首页便笺预览大面板」「左侧 details 桌面设置」「浅色紫藤主题」等描述，均为重构前历史，以本节为准。

- **技术形态不变**：仍是原生 HTML/CSS/JS、无框架/无构建链；入口为 `momolauncher/webui/index.html`。旧业务样式 `app.css` 由新 `ui.css` 以 `@layer legacy` 导入；`app.js`/`shop.js` 的账号、签到、便笺、兑换、更新和设备逻辑全部保留，新壳层由 `official.js`、`home.js`、`settings.js`、`shell.js` 组成，复用原业务函数与 ID。
- **暮色紫 + 蜜金主题**：深暮色紫底（App `#08050F`、Stage `#100A1B`），蜜金强调 `#E8B66F`；启动 CTA 为象牙白实心 `#F2EDE6` + 深紫字 `#271735` + 蜜金 42px 播放圆；按钮不使用渐变。
- **字体**：默认功能界面使用打包的 **HarmonyOS Sans SC**（Regular / Medium / Bold 三个未修改字重，`webui/assets/fonts/HarmonyOS-Sans-SC-*.ttf`，随附 `HarmonyOS-Sans-LICENSE.txt`）；中文、英文与数字共用该字体，系统字体仅作回退。旧 **得意黑 Smiley Sans Oblique**（`SmileySans-Oblique.ttf`，随附 `OFL-SmileySans.txt`，OFL-1.1）仅保留给本地品牌舞台主标语（`--font-brand`），不再用于正文、标题、按钮、数据或弹窗。不打包 MiSans 或汉仪旗黑。
- **可读性**：功能文字最小 12px、正文说明 13px；标题与区块标题使用 HarmonyOS 的 700 字重。主要文本 `#FAF8FD`、次要文本 `#EFEBF5`、辅助文本 `#DAD5E3`，淡紫色不再承载主要信息；便笺的树脂/洞天宝钱数值使用白色而不是资源色。账号头像在侧栏、首页 HUD、账号弹层与签到账号列表中统一取 `/api/account/avatars` 的同一份缓存，登录后重新获取，失败时一起回退默认头像。
- **升级兼容**：安装器升级时保留已有的 `ex_m/Release/config`（`onlyifdoesntexist`），不会用安装包中的空白 `gamepath` 或默认选项覆盖老用户的游戏路径与 Ex_M 选项；全新安装仍得到空白 `gamepath`。应用启动时若 `config.yaml` 的 `desktop.game_path` 有效而 Ex_M 的 `gamepath` 为空或不一致，会自动把有效路径写回 Ex_M 配置，只替换 `gamepath` 行、保留其它选项，已有用户无需重新填写游戏路径。
- **外壳**：68px 纯图标轨，5 项（启动 / 便笺 / 签到 / 兑换 / 设置）+ 底部活动记录/账号头像，无文字标签，悬停/键盘 focus 显示 tooltip。保留**系统原生标题栏和边框**；Gate B 的 frameless spike 未通过（pywebview WinForms 无四边四角 hit-test/resize），所以不采用自绘最小化/最大化/关闭按钮。
- **窗口尺寸**：首次启动外框与官方启动器实测一致为 `1295×727`（本机官方启动器自绘边框，客户区 `1280×720`）。MoMoLauncher 保留原生标题栏，WebView 客户区约为 `1280×690`；最小外框仍为 `996×700`。高度 ≤760 或宽度 ≤1100 时首页启用紧凑排布（可读性调整后约 360×254 速递卡 + 214×123 HUD + 139×123 执行栏，980 宽时 HUD/执行栏约 127 高；紧凑封面为 2.65:1）。背景色 `#100A1B`。窗口几何仍存 `desktop-state.json`。
- **首页（启动台）**：全幅官方 KV；左侧竖列 = 官方速递卡（默认 392×320；2:1 封面、箭头位于 50% 高度且默认 opacity .55、dots/暂停/活动·公告·资讯 tabs、每 tab 2 条标题）+ 下方 HUD 236×142 与竖执行栏 148×142（总宽 392、同高、底对齐）。紧凑布局约 360×254 卡、HUD 214×123、执行栏 139×123。CTA 独立在右下。
- **首页速览与快捷操作**：HUD 只显示当前展示账号/角色 + 【数据删除】/洞天宝钱（数值 + 实色细条，回满时间放 title）；无角色/加载失败/未登录分别显示空、错误重试、访客态。竖执行栏显示今日签到/任务状态 + 立即签到（无已登录账号时禁用并提示先登录）+ 刷新便笺 + 设置；无账号数据时仍可启动【数据删除】，账号不是启动前置。
- **展示账号/角色**：仅影响首页头像与 HUD，不改 ExM、签到或 `/api/run` 的账号逻辑。选择存 `localStorage["momolauncher.displayAccount"]`（账号 `stuid`）与 `localStorage["momolauncher.displayRole"]`（角色 UID）；账号被删除/未登录时回落到第一个可用账号与角色。同一账号多角色可在账号弹层切换并记住。
- **启动准备（onboarding）**：三步 = 登录【数据删除】账号（可选）→ 设置【数据删除】路径 → 检查 Ex_M 启动环境。未全部完成且未点「稍后设置」时覆盖首页资讯卡；三项全部完成自动隐藏，或点「稍后设置」写入 `localStorage["momolauncher.onboardingDismissed"]="1"`。CTA 在 `local=false` 时禁用（仅本机可启动），`exm_available=false` →「检查启动环境」，`game_path_valid=false` →「设置【数据删除】路径」，两者点击进入设置的「启动与游戏」；路径与 ExM 就绪即可「启动【数据删除】」，不要求登录。
- **官方内容**：背景、banner、帖子只从官方公开启动器接口在运行时拉取；仅《【数据删除】》，不携带 Cookie/Authorization。默认 `official.enabled=true`、`background="auto"`，首次启动即用官方最新背景。可在「设置 → 官方内容」关闭、刷新、更换背景、清除缓存。关闭时既不联网也不读缓存，首页改用本地品牌舞台（`#mmBrandStage`）与本地说明卡；官方不可用或无背景时回退本地舞台。背景图较慢或失败时先在本地舞台显示「正在载入官方主视觉…」，通过本机 `/api/official/media/` 预取后用 blob URL 显示并自动重试，不再把一次 `img` 失败当作永久不可用。背景画廊（`#mmGalleryLayer`）列出当前 4 张官方背景，应用后写 `official.background`；`auto` 跟随第一张（官方最新）。
- **官方内容缓存**：`<data_dir>/official-content/feed.json` + `images/<media_id>.<ext>`，媒体 id 为 `sha256(原始 URL)[:16]`。TTL 30 分钟，图片按需下载，总上限 64 MiB（按 mtime LRU），刷新会清未引用图片；feed 失败时若有旧缓存返回 `stale`，完全无缓存才 `unavailable`。媒体只接受 https 的 `mihoyo.com` / `miyoushe.com`（含子域名）、webp/png/jpeg、magic 与 type 一致、单张 ≤8 MiB；跳转逐跳校验。公开 `/api/official/feed` 只暴露本机 `/api/official/media/<media_id>`，不暴露 CDN 原始 URL。
- **设置页**：五个分组 = 启动与游戏 / 窗口与托盘 / 官方内容 / 设备与诊断 / 更新与关于；原 `desktopSettings` 等 ID 复用，关闭行为与开机自启移到「窗口与托盘」，路径/ExM 在「启动与游戏」，`devicePanel`/`#logs` 在「设备与诊断」，`updateBanner`/`updatePanel` 移入「更新与关于」（不再全宽横幅）。账号/任务/每日调度与 `#dailyTasks`（今日任务）在「签到」页；便笺仍在 `#viewPanelNote`，`#noteRefreshBtn` 在便笺页工具条；兑换页结构保留。
- **更新提示**：标题栏只保留下载图标 + 琥珀点（`#updateBadgeBtn`），无文字胶囊；点击进入设置「更新与关于」。活动记录抽屉（侧栏底部）显示最近 50 行 `/api/status` 日志，可复制；完整日志在设置「设备与诊断」。
- **测试与验证**：`tests/test_official_content.py`（41 项）覆盖官方内容后端；`tests/` 全量 640 项通过（2026-12-26 QA，含启动策略/GFU、下载取消、隐藏控制台、HarmonyOS 字体与可读性下限、头像同步与升级兼容测试）；浏览器 QA 结果与脚本位于仓库外 `work/ui-refactor/qa/`。

## 1. 它是什么

MoMoLauncher 是 [MiyoQian](https://github.com/MoMo-chan-987/MiyoQian) 的独立桌面衍生项目，原项目与旧快捷方式保持不动。它保留【数据删除】的账号、国服游戏社区签到（【数据删除】、【数据删除】、【数据删除】）、云游戏签到（【数据删除】、【数据删除】）、【数据删除】任务、商品兑换、【数据删除】实时便笺（含 `1034` 人工验证与首页预览）、每日调度、设备管理、桌面内嵌界面与 CLI，并新增：

- WebView2 原生窗口（不是浏览器标签页），当前界面为暮色紫 + 蜜金主题（见 §0）；界面静态资源位于 `momolauncher/webui/`，由桌面窗口内嵌加载，不是独立站点；
- 托盘图标、单实例唤醒、窗口大小/位置记忆、关闭行为选择、可选开机自启；
- 首页右下「启动【数据删除】」CTA 与「设置 → 启动与游戏」（含 Ex_M 游戏路径与启动选项），内置 Ex_M 启动器；
- 「签到」页的「今日任务」（`#dailyTasks`）与首页速览：展示已配置的游戏签到奖励、云游戏签到、【数据删除】进度与版块社区签到等当日状态；
- 【数据删除】社区任务遇到 `1034` 时自动弹出 Geetest 人工验证，通过后重试原请求（大别野/【数据删除】社区签到、看帖、点赞、分享）；
- 安装版一键更新：检查公开 GitHub Release → 下载安装包与 `SHA256SUMS.txt` → SHA-256 校验 → 静默覆盖安装 → 自动重启；源码/非安装版仍可前往下载页手动更新；
- 自包含的 PyInstaller onedir 构建与 Inno Setup 安装包。

已从本桌面版移除的功能：国际服（【数据删除】）、【数据删除】、【数据删除】、【数据删除】、【数据删除】、全部推送渠道（含 QQ/OneBot/QQ 官方机器人等）、验证码自动识别（打码渠道；人工 Geetest 保留）、旧版 Git/GHCR/Docker 自更新与镜像加速，以及 12242 起的独立浏览器 Web UI。完整的移除清单见 §9。

### 1.1 12242 变更要点

- **独立浏览器 Web UI 已整体移除**：12241 曾支持独立浏览器 Web 界面；12242 已移除独立浏览器访问、旧版浏览器启动脚本、旧 `web` 配置段（监听地址、端口与密码）与密码登录，也不再监听 LAN/外网。`momolauncher/webui/` 的 HTML/CSS/JS 与 `service/web.py` 的本地回环服务**没有删除**：它们是 pywebview/WebView2 桌面窗口的界面本体与后端；完全删除会让桌面窗口白屏，便笺、桌面设置与更新等界面都不可用。桌面窗口的内嵌本地界面继续随版本更新，并且是唯一界面入口。
- **Ex_M 启动选项**：桌面设置新增「Ex_M 启动选项」（`#desktopExmOptions`），可保存帧率上限 `fpsvalue`（1–1000 的整数）、去除虚化 `ndither`（0/1）与隐藏 UID `hideuid`（0/1）到 Ex_M 的 `Release/config`；保存后下次通过「启动【数据删除】」启动时生效。详见 §4 与 §5。
- **首页预览滚轮修复**：`.note-preview-list` 与 `.daily-tasks-body` 的 `overscroll-behavior` 由 `contain` 改为 `auto`；鼠标停在首页便笺预览或「今日任务」预览上滚动时，内部列表到边界后会继续滚动整页，不再把滚轮链截断在列表内。
- **首页 Star 引导弹窗已移除**：删除 `starPrompt` 本地存储键以及相关弹窗样式、图标与触发逻辑；界面不再弹出 GitHub Star 引导或写入该提示状态。

### 1.2 12252 变更要点

- **界面重构（Gate B/C）**：暮色紫 + 蜜金主题、得意黑 Smiley Sans、68px 纯图标轨、启动台 / 便笺 / 签到 / 兑换 / 设置；保留原账号、签到、便笺、兑换等业务逻辑与控件 ID，旧面板拆入新设置分组。
- **启动台**：官方 KV / 官方速递 / 紧凑 HUD / 竖执行栏 / 象牙白 CTA；新增启动准备三步（账号可选）、账号/角色展示切换、官方背景画廊与活动记录抽屉；五组设置（启动与游戏 / 窗口与托盘 / 官方内容 / 设备与诊断 / 更新与关于）。
- **官方内容**：新增仅针对当前官方游戏的运行时内容服务；默认 `enabled=true`、`background="auto"`，首次启动即显示官方最新背景；官方内容可关闭、刷新、换背景、清缓存，关闭后不联网也不读缓存；背景图加载慢或失败时自动预取重试并显示加载提示，详情见 §0。
- **显示修复**：辅助文字对比度；旧按钮 padding / 字号 / 图标按钮；登录方式与云游戏凭证白底浅字；今日任务中游戏签到行 / 社区任务进度 / 奖励胶囊 / 状态胶囊的浅色显示。
- **窗口**：首次启动外框与官方启动器实测一致（1295×727；官方客户区 1280×720，自绘边框）；保留系统原生标题栏，MoMoLauncher 客户区约 1280×690，并启用高度 ≤760 的紧凑首页排布。
- **官方速递跳转**：横幅预览图是官方活动页链接（后端读取官方 `image.link`，只保留官方 https 地址），点击通过系统浏览器打开；箭头、圆点、暂停按钮浮在链接之上不误触；旧缓存缺 `link` 时自动刷新。
- **更新**：安装版从 12241 起支持一键更新；发布新的公开 Release（含安装包与 `SHA256SUMS.txt`）后，旧安装版（>12240）可一键更新到 12252；12240 及更早版本需手动安装一次。

### 1.3 12253 变更要点

- **启动选项**：设置 →「启动与游戏」将启动后端改为统一的「启动选项」（Ex_M / GFU），只显示所选启动器的启动选项；GFU 帧率归入 GFU 选项。全部界面与文档文案更正为 `Ex_M`。
- **启动后行为**：新增「游戏启动后」选择：最小化到任务栏（默认）/ 最小化到系统托盘 / 保持窗口显示；对 Ex_M 与 GFU 均生效。设置页默认进入「启动与游戏」，修正「正在读取启动选项…」提示不消失的问题。
- **未保存提醒**：在设置内切换选项卡，或从设置切换到其它主页面时，如检测到启动/窗口设置尚未保存，会弹窗提供「全部应用」「放弃更改」「取消」；「全部应用」一次保存全部已修改的启动与窗口设置。后台轮询不再覆盖正在编辑但未保存的输入。
- **云控通知**：强制通知改为「插件降级提醒」，恢复通知改为「插件已恢复兼容」，大标题改为警告琥珀色，副标题改为白色；移除通知弹窗左下角说明及「仍使用 Ex_M（我已知晓风险）」按钮（设置页云控状态中的手动例外入口保留）。恢复通知只对真正经历过 `force_gfu` 的客户端显示，新装或未经历降级直接升级的客户端首次运行不再弹出。
- **首页**：官方速递点击切换箭头后自动轮播恢复；首页刷新便笺时若需要人工验证，可直接在首页弹出验证窗口；更新入口仅在首页常驻并与背景图图标左右互换，检测到更新时显示小横幅；未登录 HUD 在启动准备阶段保持紧凑胶囊，点击「稍后设置」后切换为与已登录一致的完整 HUD（资源值为占位 `—`）。
- **更新**：安装版可从 12252 一键更新到 12253（下载安装包与 `SHA256SUMS.txt` 并校验）；12240 及更早版本需手动安装一次。

### 1.4 12260 变更要点

- **取消下载**：安装版一键更新在「正在下载更新包」进度卡片内提供「取消下载」。取消会关闭下载连接、停止下载并清理系统临时目录中的部分安装包与校验文件；状态从「正在取消下载」变为已取消，不显示为更新失败，可重新点击「一键更新」再次下载。仅下载阶段可取消；进入校验、安装阶段后取消请求会被拒绝，安装流程继续。
- **进度百分比强调色**：下载进度卡片右侧的百分比文字改用当前主题强调色（默认蜜金），随主题切换；进度条与下载状态文案不变。
- **Ex_M 隐藏控制台与原生启动信息**：点击「启动【数据删除】」时 Ex_M 不再弹出黑色控制台窗口；其 stdout/stderr 由隐藏启动捕获，并在桌面界面打开「Ex_M 启动信息」弹窗，行式展示游戏目录、游戏路径、当前目录及加载状态。若重定向没有捕获到可用文字，会展示由已知游戏路径与工作目录生成的同内容回退行，并在检测到游戏进程启动后补全「加载完成」。仍可能出现 Windows 管理员授权提示（UAC）；GFU 启动方式不变。
- **新用户默认路径**：发布包不再预置构建机的游戏路径；构建时清空 `dist/MoMoLauncher/ex_m/Release/config` 的 `gamepath`，新用户首次启动需在设置中填写自己的【数据删除】游戏路径。
- **更新**：安装版可从 12253 一键更新到 12260（下载安装包与 `SHA256SUMS.txt` 并校验）；12240 及更早版本需手动安装一次。

### 1.5 12261 变更要点

**更新内容**

- **默认字体改为 HarmonyOS Sans SC**：功能界面使用随包的 Regular / Medium / Bold 三个字重，中文、英文、数字与按钮统一字体；得意黑 Smiley Sans 仅保留给本地品牌舞台主标语。整体页面结构、入口和交互仍为 12260 版本；仅为容纳更大字号对紧凑首页封面高度与少量间距做了适配，没有新增或重排功能区块。
- **升级兼容**：安装版可从 12260 一键更新到 12261；12240 及更早版本需手动安装一次。升级时保留已有 `config.yaml`、`data/`、`logs/` 与 `ex_m/Release/config`，已有游戏路径、`fpsvalue`、`ndither`、`hideuid` 不会被安装包中的默认空路径覆盖；启动时若 `config.yaml` 中的有效游戏路径尚未写入 Ex_M 配置，会自动补回，老用户无需重新填写游戏路径。

**bug修复**

- **字体可读性**：全局功能文字字号下限提升到 12px、正文说明 13px；次要文本改为更亮、更中性的色值，不再用淡紫色小字承载主要信息；便笺的树脂/洞天宝钱数值改为白色，并修复旧的低对比警告色。
- **头像同步**：账号登录后获取的头像现在同步用于侧栏、首页 HUD、账号切换弹层和签到页账号列表；重新登录会重新获取，加载失败时各位置统一回退默认头像。
- **设置页次级选项对齐**：修复因通用按钮居中样式导致五个设置分组的图标/文字左缘不一致的问题；次级选项现在统一左对齐。

**更新预告**

- 下个版本计划进行界面重构，目前处于静态设计稿阶段，以下为方向预告，具体以正式发布为准：
  - **首页**：重排左下方的「今日速览」与快捷操作区域，让账号头像、树脂、洞天宝钱、签到状态和操作的层级更清晰。
  - **便笺**：以单个角色的数据展示为重点，多角色收进紧凑的切换弹层兼容。
  - **启动器**：新增与便笺同级的「启动器」入口，集中 Ex_M / GFU 解帧、游戏路径与云控状态等核心设置；设置页保留窗口与托盘、官方内容、设备与诊断、更新与关于。
- 仅 Windows 11 x64；安装包未签名，首次运行可能出现 SmartScreen；Ex_M、GFU 随安装包携带，启动时按需允许 UAC。

## 2. 运行模式与入口

统一入口是 `main.py`（安装版为 `MoMoLauncher.exe`）。打包态会先切到 exe 所在目录，`config.yaml`、`data/`、`logs/`、`desktop-state.json` 等都以 exe 目录为基准（便携模式）；从源码运行时以项目根为基准。

| 启动方式 | 行为 |
| --- | --- |
| `MoMoLauncher.exe`（无参数）/ `desktop` / `--desktop` | 打开桌面窗口：`pywebview` + WebView2，后端在 `127.0.0.1` 随机端口运行，设置 `MOMOLAUNCHER_DESKTOP=1` |
| `MoMoLauncher.exe --autostart` | 由开机自启注册表调用：启动桌面后端并隐藏到系统托盘；若托盘启动失败会退回显示窗口 |
| `MoMoLauncher.exe init`、`login`、`run`、`show`、`note`（别名 `daily-note`）、`update` | 命令行子命令（见 §2.1）；不启动桌面窗口 |
| 源码：`uv run python main.py`（或 `desktop`/`--desktop`/`--autostart`） | 与安装版相同的桌面入口；需要 `uv sync` 装好 `pywebview`/`pystray` 等依赖 |
| 源码：`uv run python main.py init`、`note`、`run`、`login`、`show`、`update`（`note` 可写 `daily-note`） | 与安装版相同的 CLI 入口 |

安装版是窗口程序（PyInstaller `--windowed`）。从终端执行带子命令的 `MoMoLauncher.exe` 时，入口会尝试附加到父控制台，让 `note`/`run`/`update` 的输出可见；没有控制台或输出被重定向时会改用空输出，避免崩溃。

12242 起没有独立浏览器入口、自动打开浏览器的启动选项或常驻的独立服务子命令，桌面窗口是唯一界面入口；源码模式也不再有旧版浏览器启动脚本，直接使用上表的桌面或 CLI 入口。旧配置里的 `web` 段（监听地址、端口与密码）在加载时自动丢弃，`config.example.yaml` 也不再包含该段。

### 2.1 CLI 子命令

```powershell
# 安装版（在包含 MoMoLauncher.exe 的目录，或已加入 PATH）
.\MoMoLauncher.exe init
.\MoMoLauncher.exe note --json
.\MoMoLauncher.exe run --account main
.\MoMoLauncher.exe show
.\MoMoLauncher.exe update --check

# 源码模式
uv run python main.py init
uv run python main.py note
uv run python main.py run
uv run python main.py login --account main
uv run python main.py show
uv run python main.py update --check
```

- `note`（别名 `daily-note`）：只读查询【数据删除】便笺，`--account` 与 `--json` 见 [daily-note.md](https://github.com/MoMo-chan-987/MoMoL-r/blob/main/docs/daily-note.md)。它不启动桌面窗口，也不弹验证；`1034` 时提示先到桌面版便笺页完成人工验证或在【数据删除】 App 打开一次便笺。
- `run`：执行启用的签到任务（`--account`、`--games-only`、`--bbs-only`、`--game`）；`login`：扫码登录并写入凭证；`init`：生成默认配置（`--force` 覆盖）；`show`：打印配置摘要；`update`：只检查并打印 Release 信息，不下载、不安装（`--check` 仅检查）。
- 安装版未显式传 `-c/--config` 时，CLI 默认使用 exe 目录下的 `config.yaml`。
- CLI 只包含以上子命令（`init`、`login`、`run`、`show`、`note`、`daily-note`、`update`），没有独立浏览器或常驻服务入口。源码模式同样用 `uv run python main.py` 启动桌面窗口。

## 3. 桌面架构

```text
main.py
  └─ 无参数 / desktop / --autostart
       └─ momolauncher.desktop.app.run_desktop()
            ├─ 单实例：命名互斥量 Local\MoMoLauncher.SingleInstance
            │    └─ 首实例：回环控制套接字 + desktop-ipc.json（port/token/pid）
            │    └─ 次实例：读取 IPC 发送 {"action":"show","token":…} 后退出
            ├─ 本地后端：WebApp + create_server("127.0.0.1", 随机端口)
            │    ├─ HTTP 线程：serve_forever（桌面内嵌界面的本地 API 与静态资源）
            │    ├─ DailyScheduler / ExchangeScheduler / 更新检查线程
            │    └─ 环境变量 MOMOLAUNCHER_DESKTOP=1
            ├─ 主线程：pywebview（edgechromium / WebView2）窗口
            │    ├─ 原生标题栏与窗口边框，标题 MoMoLauncher
            │    ├─ window.pywebview.api：open_external()、get_app_info()
            │    └─ 窗口事件：loaded / closing / resized / moved
            ├─ 托盘线程：pystray + Pillow 图标
            └─ 状态文件：desktop-state.json（窗口几何）、desktop-ipc.json（IPC）
```

### 3.1 窗口

- 由 `pywebview` 的 `edgechromium` 后端（系统 Microsoft Edge WebView2 Runtime）承载桌面内嵌本地界面（`momolauncher/webui/`）；`private_mode=False`，WebView2 数据放在 `data/webview/`。
- 默认外框尺寸 `1295×727`，最小 `996×700`（保留系统边框/标题栏；外框首次启动与官方启动器实测一致，WebView 客户区约 `1280×690`，见 §0）；标题 `MoMoLauncher`，原生边框/标题栏，背景色 `#100A1B`，图标取 `assets/momo.ico`。窗口可缩放、可选中文本、禁用页面缩放。`frameless=True` 的初查只去掉 WinForms `FormBorderStyle`，没有边缘 hit-test 缩放，故不采用。
- 窗口加载完成后，由注入的脚本把 `target="_blank"` 链接与 `window.open(http(s)…)` 改为调用 `window.pywebview.api.open_external(url)`；`open_external` 只接受 `http://` 或 `https://`，交给系统默认浏览器打开，不把外部页面加载进桌面窗口。
- 若 `pywebview`/WebView2 启动失败：写入 `logs/desktop-error.log`，弹出 Windows 消息框说明原因并退出；WebView2 Runtime 缺失的排查见 §11。

### 3.2 本地回环后端

- 桌面壳在启动时创建一个临时探测套接字取得空闲端口，再用 `WebApp` + `create_server("127.0.0.1", port)` 绑定；服务固定只监听本机回环 `127.0.0.1`，不对局域网或外网暴露。`WebApp` 构造与 `create_server()` 都会拒绝非回环 host。桌面窗口用 `local_app_url("127.0.0.1", actual_port)` 生成 `http://127.0.0.1:<端口>` 并用 WebView2 加载；`LocalHTTPServer` 提供本地 HTTP 服务，在 Windows 上关闭 `SO_REUSEADDR`，端口被占用时在 `port..port+29` 内顺延。
- `Handler` 在 `do_GET`/`do_POST` 入口先用 `_require_local()` 校验对端地址（`127.0.0.0/8`、`::1`、`::ffff:127.x`、`localhost`）；**非回环请求一律返回 `403 {"ok": false, "error": "仅允许本机访问"}`**，静态资源与 `/api/*` 都一样。服务没有登录页、会话 Cookie 或密码认证；旧 `web` 配置段（监听地址、端口、密码）在加载时被丢弃，不再支持 LAN/外网监听，也不再有独立浏览器入口。详见 §4.6。
- 桌面模式设置 `MOMOLAUNCHER_DESKTOP=1`，供 `/api/desktop/info` 报告 `desktop_mode: true`，并让更新状态里的 `local.mode` 显示为 `desktop`；未设置该变量的本地开发/测试环境为 `local`，不再有 `browser`。`WebApp` 是桌面界面唯一的后端，账号、设备、便笺、调度、兑换、更新 API 都在这一进程内。

### 3.3 托盘与关闭行为

关闭窗口时，`DesktopApp` 读取 `config.yaml` 的 `desktop.close_behavior`（每次关闭重新读取，非法值回退默认）：

| 值 | 行为 |
| --- | --- |
| `minimize_to_taskbar`（默认） | 拦截关闭并最小化到任务栏；窗口、后端、调度器继续运行，可再次点击任务栏图标恢复 |
| `minimize_to_tray` | 拦截关闭并隐藏窗口到系统托盘；后端与调度继续运行 |
| `exit` | 真正关闭窗口，退出主循环，并在 `finally` 中停止托盘、单实例 IPC、调度器与 HTTP 服务 |

托盘由 `pystray` 独立线程运行，菜单固定为「打开主界面」（默认项，点击还原并置前）和「退出 MoMoLauncher」（真正退出并停止后端）。托盘在窗口 `loaded` 后或 GUI 主循环启动后创建；`--autostart` 启动时窗口初始隐藏，但托盘启动失败会自动显示主窗口，避免用户找不到界面。

注意：选择「最小化到任务栏/托盘」时程序仍在运行，每日调度会继续；要完全停止请退出（托盘「退出 MoMoLauncher」或把关闭行为设为 `exit` 后关闭窗口）。从托盘退出不依赖关闭行为设置。

游戏启动后的启动器行为由 `desktop.post_launch_behavior` 控制（设置 → 启动与游戏 →「启动选项」中的「游戏启动后」；默认 `minimize_to_taskbar`）：`minimize_to_taskbar` 最小化到任务栏、`minimize_to_tray` 最小化并隐藏到系统托盘、`stay_open` 保持窗口显示。该设置只影响检测到游戏进程后的窗口处理，不改变关闭窗口时的行为和调度。

### 3.4 单实例与唤醒

- 使用 Windows 命名互斥量 `Local\MoMoLauncher.SingleInstance`；首个实例成为主实例，并在 `127.0.0.1` 的随机端口上启动一个仅用于 IPC 的小型 TCP 服务。
- 主实例把 `{"port":…,"token":…,"pid":…}` 写入程序目录的 `desktop-ipc.json`（token 每次启动随机生成，文件权限随目录）。第二个桌面实例启动时发现互斥量已存在，会读取该文件并向主实例发送 `{"token":…,"action":"show"}`；主实例校验 token 后还原、显示并置前窗口，次实例直接退出。
- 若 IPC 不可用（文件缺失、主实例还在启动等），会重试约 5–6 秒，并尝试按窗口标题 `MoMoLauncher` 调用 Win32 `ShowWindow`/`SetForegroundWindow` 兜底；仍失败则弹出提示框让用户从任务栏/托盘打开，然后退出。
- 单实例只约束**桌面窗口**。12242 起不再有可单独启动的浏览器/服务入口或第二个并行实例；不要在同一程序目录同时运行旧版本或手工副本，避免同时写 `config.yaml`/`data/`。

### 3.5 窗口大小与位置记忆

- `desktop-state.json` 保存 `{"width","height","x","y"}`；窗口 `resized`/`moved` 后约 0.45 秒防抖写入，关闭前也会保存。
- 启动时读取并校正：小于最小尺寸会被抬高到外框 `996×700`；超出屏幕工作区的宽高会被裁剪；位置若离工作区太远（不足以露出 200×120）则重新居中；损坏/缺失的 JSON 回退为默认外框 `1295×727`（客户区约 `1280×690`）居中。多显示器拔插后坐标不合适会自动回到可见区域。
- WebView2 自身的缓存/存储位于 `data/webview/`，与窗口几何文件分开。

### 3.6 运行数据与日志

安装版（默认 `%LOCALAPPDATA%\Programs\MoMoLauncher`）与源码模式均采用「程序目录旁的数据」：

| 路径（相对程序目录） | 内容 |
| --- | --- |
| `config.yaml` | 普通配置（首次启动不存在时自动创建空白配置） |
| `data/credentials.yaml` | 账号 Cookie/stoken/mid 等敏感凭据（明文 YAML，不要分享） |
| `data/webview/` | WebView2 的用户数据目录 |
| `data/daily-status.json` | 首页「今日任务」的当日解析结果（账号名/角色昵称、奖励文本、【数据删除】进度、版块签到状态；不含 Cookie/token，最多保留最近两天） |
| `logs/momolauncher.log` | 桌面界面/任务/便笺/桌面日志（`WebApp.log` 写入） |
| `logs/desktop.log` | 后端尚未就绪时的桌面兜底日志 |
| `logs/desktop-error.log` | 桌面窗口启动失败的异常信息 |
| `desktop-state.json` | 窗口大小与位置 |
| `desktop-ipc.json` | 单实例 IPC 的端口/token/pid（仅运行时；正常退出会清理） |
| `ex_m/Release/` | 随安装包分发的 Ex_M（`loader.release.exe` + `config` 等；源码仓库不提交） |

`data/`、`logs/`、`config.yaml`、`desktop-state.json`、`desktop-ipc.json` 都是本机隐私数据；日志可能包含账号名、角色昵称、UID 等，请勿公开分享。首次启动是全新空白配置，不会复制旧 MiyoQian 的数据。

## 4. 桌面设置与 API

「桌面设置」现位于「设置 → 启动与游戏 / 窗口与托盘」（`#mmSettings` 内），旧的 `details[data-panel="desktop"]` 已移除。容器 `#desktopSettings`、字段 ID 与保存逻辑保留；加载 `GET /api/desktop/info`：

- **关闭窗口时**：`#desktopCloseBehavior` 下拉框，选项由 `close_behavior_options` 给出（见 §3.3）；
- **开机自启动**：`#desktopAutostart` 复选框；`autostart_supported=false` 时禁用并提示「安装版可用」；
- **【数据删除】游戏路径**：`#desktopGamePath` 文本框，保存时写入 Ex_M 的 `gamepath` 行；
- **Ex_M 启动选项**（`#desktopExmOptions`）：`#desktopExmFps` 帧率上限 `fpsvalue`（界面校验 1–1000 的整数，建议按显示器刷新率填写 60/120/144/240；具体生效范围以随包 Ex_M 版本为准）、`#desktopExmNdither` 去除虚化 `ndither`（1 = 完全去除虚化，0 = 保留默认虚化）、`#desktopExmHideuid` 隐藏 UID `hideuid`（1 = 隐藏 UID，0 = 显示）。保存时写入 Ex_M 的 `Release/config`，下次通过「启动【数据删除】」启动时生效。`exm_config_available=false`（未找到 `Release/config` 或 Ex_M）时整组禁用；配置存在但某个键缺失或值非法时，该字段显示为空/未勾选，仍可按项填写保存。详见 §4.2 与 §5；
- **状态与操作**：显示 Ex_M 是否可用、保存/重新读取按钮；`local=false` 时输入禁用并提示仅本机可修改（服务只接受回环请求，详见 §4.6）；错误直接显示 API 返回的信息。

首页右下 CTA（`#launchGameBtn`，`#launchGameLabel`）的状态：`local=false` 禁用并显示「仅本机可启动」；`exm_available=false` →「检查启动环境」；`game_path_valid=false` →「设置【数据删除】路径」；后两者点击进入设置「启动与游戏」；就绪显示「启动【数据删除】」，启动中显示「启动中…」。点击后 `POST /api/desktop/launch-game`，成功后提示「正在启动【数据删除】…」；Ex_M 成功启动后会打开「Ex_M 启动信息」原生弹窗，轮询 `GET /api/desktop/launch-info` 显示捕获到的启动输出。桌面窗口随后每 1.2 秒轮询 `GET /api/desktop/game-status`（后端用 `tasklist` 检测游戏进程）；检测到游戏已启动后按 `desktop.post_launch_behavior` 调用桌面壳 JS API `minimize_window()`（最小化到任务栏/系统托盘）或保持窗口显示（不改关闭行为、不停止调度；最多等待 180 秒）。`loader.release.exe` 清单要求管理员权限：后端先尝试 `Popen`（隐藏控制台并重定向输出）；遇到 `WinError 740` 时回退到以 `runas` 启动隐藏的 `cmd.exe` 重定向同一个输出文件，由 Windows 弹出 UAC 授权；选择「是」后继续启动，取消时 API 返回 400（提示已在 UAC 中取消或未获授权）。

### 4.1 `GET /api/desktop/info`

只允许本机回环访问；非回环请求在入口即返回 `403 {"ok": false, "error": "仅允许本机访问"}`，没有登录页或密码。示例：

```json
{
  "local": true,
  "desktop_mode": true,
  "version": "12242",
  "repo": "MoMo-chan-987/MoMoL-r",
  "release_url": "https://github.com/MoMo-chan-987/MoMoL-r/releases",
  "close_behavior": "minimize_to_taskbar",
  "close_behavior_options": [
    {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
    {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
    {"value": "exit", "label": "直接退出程序"}
  ],
  "post_launch_behavior": "minimize_to_taskbar",
  "post_launch_behavior_options": [
    {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
    {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
    {"value": "stay_open", "label": "保持窗口显示"}
  ],
  "autostart": false,
  "autostart_supported": true,
  "game_path": "E:\\...\\【数据删除】.exe",
  "exm_available": true,
  "exm_loader": "loader.release.exe",
  "exm_config_available": true,
  "exm_options": {"fpsvalue": 144, "ndither": 1, "hideuid": 0}
}
```

- `local`：请求客户端地址是否为回环（`127.0.0.0/8`、`::1`、`::ffff:127.x`、`localhost` 等）；由于服务只接受回环请求，经 HTTP 正常访问时为 `true`（`local=false` 仅作为直接调用/界面只读兜底存在）。
- `desktop_mode`：`MOMOLAUNCHER_DESKTOP=1`（桌面壳）时为 `true`；CLI 或未设置该变量的本地开发/测试为 `false`。
- `autostart_supported`：仅 Windows 且 PyInstaller 打包态为 `true`；源码模式恒为 `false`。
- `autostart`：安装版读 HKCU Run 下 `MoMoLauncher` 值，读失败回退配置；源码模式读 `config.desktop.autostart`。
- `game_path`：优先 `config.desktop.game_path`，否则读 Ex_M `config` 的 `gamepath`；都可能为空。
- `exm_available`：解析到 `ex_m/Release/loader.release.exe` 为 `true`；`exm_loader` 固定报告该文件名。
- `exm_config_available`：解析到 Ex_M 目录且存在 `Release/config` 文件时为 `true`；文件缺失或 Ex_M 不可用时为 `false`。
- `exm_options`：`exm_config_available=true` 时为固定含 `fpsvalue`/`ndither`/`hideuid` 三个键的对象，值为整数或 `null`；字段缺失或值非法（`fpsvalue` 不是 1–1000 的整数、开关不是 `0`/`1`）时对应值为 `null`，文件不可读时三个值都为 `null`。`exm_config_available=false` 时为 `null`。详见 §5。
- `close_behavior`：非法值回退 `minimize_to_taskbar`。

### 4.2 `POST /api/desktop/settings`

只允许本机回环访问（非回环在 HTTP 入口即 `403 {"ok": false, "error": "仅允许本机访问"}`）。请求可以只包含要修改的字段（任意子集）：

```json
{
  "close_behavior": "minimize_to_tray",
  "autostart": true,
  "game_path": "E:\\...\\【数据删除】.exe",
  "exm_options": {"fpsvalue": 144, "ndither": 0, "hideuid": 1}
}
```

- `close_behavior` ∈ `minimize_to_taskbar` / `minimize_to_tray` / `exit`，保存到 `config.desktop.close_behavior`。
- `autostart`：`autostart_supported=false` 且要求开启时返回 `400 {"error":"开机自启仅在安装版中可用"}`。支持时写/删 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下 `MoMoLauncher`，值为 `"<sys.executable>" --autostart`，并保存 `config.desktop.autostart`；关闭时删除该值。
- `game_path`：去掉首尾空白与成对引号后，必须是**存在的 `.exe` 文件**；否则 `400 {"error":"【数据删除】游戏路径无效，请选择 【数据删除】.exe"}`。通过后写入 Ex_M `config` 的 `gamepath=` 行（保留其余行、注释、参数与换行风格），再保存 `config.desktop.game_path`。Ex_M `config` 不存在时返回 400。
- `exm_options`：可选对象，支持 `fpsvalue`（1–1000 的整数）、`ndither`（`0`/`1`）、`hideuid`（`0`/`1`）的任意子集；只写入提交的键，不改其它键，也不写入 `config.yaml`。`fpsvalue` 越界、小数、无法解析为整数或布尔值，开关不是 `0`/`1`，未知键，或 `exm_options` 不是对象，均返回 400；`exm_options` 为空对象时视为无改动；非空时若找不到 Ex_M 或 `Release/config` 返回 400。保存后下次通过「启动【数据删除】」启动时生效，不会热改或重启正在运行的游戏。
- 所有字段先完成校验；非法请求不会写入 Ex_M 配置（不会只写入其中几个键），也不会保存 `config.yaml`。`game_path` 与 `exm_options` 同时提交时合并为一次 `write_exm_config()` 写入；写入失败返回 400 且不保存 `config.yaml`。
- 成功返回 `200 {"ok": true, ...}`，其余字段与 `GET /api/desktop/info` 相同（含更新后的 `exm_options`）；保存后前端用返回值重渲染并提示。失败使用 `{"error":"..."}` + HTTP 400；非回环请求为 403。

### 4.3 `POST /api/desktop/launch-game`

只允许回环访问（否则 `403`）；请求体 `{}`，成功返回：

```json
{"ok": true, "started": true, "message": "正在启动【数据删除】…"}   // 需要 UAC 时 message 为「正在启动【数据删除】（请在 Windows 管理员授权提示中允许）…」
```

处理顺序：解析 Ex_M Release 目录（§5）→ 检查 `loader.release.exe` 存在 → 读取有效游戏路径（`config.desktop.game_path` 优先，否则 Ex_M 的 `gamepath`）并确认文件存在 → 启动 `loader.release.exe`（工作目录 `ex_m/Release`，无参数，不等待、不向它传游戏路径或启动选项参数）。Ex_M 缺失或游戏路径未设置/无效时返回 400 并提示先在「桌面设置」设置；启动失败为 400/500 + `{"error":"..."}`。应用不会等待或控制游戏进程；UAC 取消/授权失败时前端不会开始轮询。

Ex_M 以**隐藏控制台**启动并捕获输出：后端使用 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` 把 stdout/stderr 重定向到一次性 `MoMoLauncher-launch-*/launch.log`；遇到 `WinError 740` 时回退到 `ShellExecuteW("runas")` 启动隐藏的 `cmd.exe`，在同一工作目录重定向同一个日志（仍由 Windows 弹 UAC）。GFU 仍走不捕获输出的 GUI 启动方式。

`GET /api/desktop/launch-info`（仅本机回环）返回最近一次 Ex_M 启动输出的快照：

```json
{"launch": {"backend": "exh", "state": "running", "lines": ["游戏目录：E:\\...\\【数据删除】", "游戏路径：E:\\...\\【数据删除】\\【数据删除】.exe", "当前目录：C:\\...\\ex_m\\Release", "加载中..."]}}
```

`state` 为 `idle`（未启动 Ex_M）/`waiting`（尚无展示内容）/`running`（有展示内容但未见「加载完成」）/`ready`（内容含「加载完成」）。输出文件容错解码 UTF-8、GBK/本地代码页，去除 ANSI 控制序列，最多展示 64 KiB、24 行、每行 512 字符；临时目录在下次启动 Ex_M 或 `WebApp.stop()` 时清理。

实际排查发现，部分 Ex_M 启动时 stdout 重定向文件为空，不能把控制台窗口内容作为唯一数据源：只要重定向未读到任何行，后端就用当前有效游戏路径与 loader 工作目录生成同样格式的回退行（`游戏目录：…`、`游戏路径：…`、`当前目录：…`、`加载中...`），避免弹窗一直停在「正在等待」。页面继续检测游戏进程；检测到进程后，前端把「加载完成」补到现有行末尾并停止本轮轮询。若之后捕获到真实输出，后端快照始终优先真实输出。前端在 Ex_M 启动成功后打开原生「Ex_M 启动信息」弹窗，用键值行显示内容，单次轮询持续最多 20 秒，可随时关闭。

### 4.4 `GET /api/desktop/game-status`

供桌面窗口在点击启动后轮询，只检测进程，不启动/关闭/控制游戏：

```json
{"running": true, "processes": ["GameProcess.exe"]}
```

后端读取 Windows `tasklist /FO CSV /NH`，仅匹配游戏进程映像名（不区分大小写）；无匹配或检测失败返回 `{"running": false, "processes": []}`。`running=true` 时，桌面窗口前端根据 `desktop.post_launch_behavior` 处理窗口：`stay_open` 只提示并保持窗口显示；其余调用 `window.pywebview.api.minimize_window()` → 桌面壳 `DesktopApp.minimize_after_game_start()` → 按设置为最小化到任务栏或隐藏到系统托盘，并记录对应日志。`minimize_window` 由桌面壳通过 pywebview 的 JS API 暴露，只有桌面窗口内嵌界面会轮询并按设置处理窗口。检测轮询最多 180 秒；再次点击启动会重置轮询。

### 4.5 今日任务与社区任务人工验证

- **今日任务**：`WebApp.run_all()` 在任务执行期间把 `emit_component` 消息交给 `service/daily_status.py` 解析，并在开始/结束（含异常）时落盘到 `data/daily-status.json`。`GET /api/status` 的 `daily_tasks` 结构包含 `date/ran/running/updated_at`、`game.games[]`（角色级 `items[]` 含状态与奖励）、`cloud.games[]`、`bbs`（`received/can_get/possible/total`、`forums[]` 版块签到状态、`items[]`、`counts`、`failures`）；未启用任务 `configured=false`，未运行 `ran=false`。只解析任务现有消息，解析失败不影响任务；该文件不含凭证，位于 `data/`（已被 .gitignore 排除）。
- **社区任务 1034 人工 Geetest**：`service/task_verification.py::TaskVerificationBroker` 在 BBS 请求（社区签到/看帖/点赞/分享）首次返回 `1034` 时调用 `core/verification.py::create_bbs_verification` 获取公开 Geetest 参数，创建 pending（`/api/status` 的 `task_verification`：`id/account/scene/message/captcha/expires_at`，无 pending 为 `null`），任务线程最多等待 180 秒。前端看到 pending 后在任意视图自动弹出现有 `showGeetestDialog`（v3/v4）；用户完成后 `POST /api/task-verification/complete`（body `{id,...validate}`）→ 后端 `verify_bbs_verification` 换 `challenge` → 原请求携带 `x-rpc-challenge` 重试一次；取消/失败/超时调用或触发 `POST /api/task-verification/cancel`，唤醒任务线程并记失败后继续。仅一次重试，不自动打码、不循环；便笺人工验证与登录 AIGIS 链路不变。

### 4.6 权限与鉴权边界

- 桌面后端固定只监听 `127.0.0.1`：`WebApp` 构造与 `create_server()` 拒绝非回环监听地址，`Handler` 对所有 GET/POST（含静态资源）先执行 `_require_local()`；非回环客户端一律 `403 {"ok": false, "error": "仅允许本机访问"}`。
- 服务没有登录页、会话 Cookie、密码认证、外网/LAN 监听或独立浏览器入口；`GET /api/desktop/info`、`POST /api/desktop/settings`、`/api/desktop/launch-game`、`/api/daily-note*` 等所有路由都直接受这层回环校验保护，不需要先登录。正常回环请求的 `local` 为 `true`；界面仍保留 `local=false` 的只读/禁用兜底。
- 不要把桌面回环端口通过端口转发、反向代理或隧道暴露给不可信网络。`local` 取决于 HTTP 连接的对端地址（`client_address`）；若由本机反向代理接入，代理看到的来源可能显示为回环，不会自动变成 `local=false`。因此安全边界是「不要把回环端口交给不可信代理」，而不是只依赖 `local` 标记。
- 旧配置里的 `web` 段（旧监听地址、端口与密码哈希）在加载时自动丢弃，`config.example.yaml` 已无该段；请勿再手工写入或依赖它。

## 5. Ex_M 集成

Ex_M 是随安装包/Release 附带的第三方【数据删除】启动辅助程序；它不是本项目源码的一部分：

- 源码仓库 **不包含** `ex_m/`（`.gitignore` 已忽略）；开发机需要本地准备 `ex_m/Release/`（至少 `loader.release.exe` 与 `config`）；
- 构建时 `packaging/build_windows.py` 会把本地 `ex_m/Release` 复制到 `dist/MoMoLauncher/ex_m/Release`，Inno Setup 再把它放进安装包；公开 Release 的安装包因此包含 Ex_M；
- Ex_M 未签名，可能触发杀毒软件/SmartScreen 提示；请只从本项目公开 Release 获取，自行评估第三方程序风险。应用只按「桌面设置」修改 Ex_M `Release/config` 的 `gamepath`、`fpsvalue`、`ndither`、`hideuid` 四项，不改其它键，也不自动更新 Ex_M。

**目录解析顺序**（`core/desktop.py`）：

1. 环境变量 `MOMOLAUNCHER_EXM_DIR`：先试该目录本身，再试其下 `Release`（需含 `loader.release.exe`）；用于开发/测试覆盖；
2. 打包态：`<exe 所在目录>/ex_m/Release`、`<exe 所在目录>/ex_m`；
3. 源码态：项目根 `ex_m/Release`、`ex_m`。

第一个含 `loader.release.exe` 的目录生效；找不到时 `exm_available=false`，启动按钮禁用并在桌面设置里提示。

**`Release/config` 的 `gamepath`**：`key=value` 文本格式。读取取第一条 `gamepath`（去掉引号）；写入时只替换该行（重复行合并为第一条），没有则追加；保留其它行、注释与 CRLF/LF 风格。文件不存在时不会创建，API 返回 400。默认随包配置可能含开发机路径，朋友使用前需要在「桌面设置」改成自己的 `【数据删除】.exe` 路径。

**`Release/config` 的 Ex_M 启动选项**：与 `gamepath` 同为 `key=value` 行，由桌面设置的三项控件读写（`core/desktop.py` 的 `read_exm_options()`、`write_exm_options()`、`write_exm_config()`、`validate_exm_options()`）：

| 键 | 允许值 | 含义 |
| --- | --- | --- |
| `fpsvalue` | 1–1000 的整数 | 帧率上限（FPS）；界面建议按显示器刷新率填写 60 / 120 / 144 / 240。1–1000 是本程序/界面的校验范围，具体生效范围与兼容性以随包 Ex_M 版本为准 |
| `ndither` | `0` / `1` | 1 = 完全去除虚化，0 = 保留默认虚化 |
| `hideuid` | `0` / `1` | 1 = 隐藏 UID，0 = 显示 |

读取时每个键取第一条匹配行；键缺失或值非法时该字段为 `null`，界面显示为空/未勾选，用户仍可按项填写保存。写入只改提交的键：已有键替换第一次出现的位置并折叠后续重复行，缺失键追加到末尾，保留其它行、注释与 CRLF/LF 换行风格；文件不存在时不会创建，API 返回 400。`Release/config` 不存在时 `exm_config_available=false`、`exm_options=null`，界面整组禁用并提示。保存后**下次通过「启动【数据删除】」启动时生效**：Ex_M 在启动时读取自身 `config`；正在运行的游戏不会被热改，保存设置也不会重启游戏。界面只提交实际改动的字段，缺失或非法的旧值不会阻止保存其它项；`config.yaml` 不保存 `exm_options`。上述三项只是写入 Ex_M `config` 的键；它们是否被采用、采用范围和兼容性取决于随包 Ex_M 的版本，本项目不修改或更新 Ex_M。

**启动参数**：等价于在 `ex_m/Release` 目录直接运行 `loader.release.exe`（无参数、独立进程，控制台窗口隐藏）；应用不向它传游戏路径或启动选项参数，路径与 `fpsvalue`/`ndither`/`hideuid` 都由 Ex_M 读取自身 `config` 决定。

### 5.1 GFU 备用启动后端与云控策略

除 Ex_M（Ex_M）外，安装包还携带自包含 GFU（`gfu/unlockfps_nc.exe`，上游 v3.6.1，MIT License；不依赖用户预装 .NET）。设置 →「启动与游戏」新增「启动后端」：默认 `Ex_M`，可手动选择 `GFU（备用）`；GFU 另有独立 `gfu_fps`（1–1000，默认 120），不复用 Ex_M 的 `fpsvalue`。GFU 模式下 `ndither` / `hideuid` 禁用并标明仅 Ex_M 支持，原 Ex_M 配置不变。GFU 启动由 `POST /api/desktop/launch-game` 先原子写入 `gfu/fps_config.json`（`GamePath`、`AutoStart=true`、`FPSTarget=gfu_fps`，保留其它字段），再以管理员方式启动 `gfu/unlockfps_nc.exe`，由 GFU 的 `AutoStart` 拉起游戏；复用既有 game-status 轮询与最小化逻辑。GFU 缺失或启动失败不回退到 Ex_M，界面显示原因并让用户重试或手动选择 Ex_M。

云控只切换随包后端：启动时及约每 30 分钟读取 `control` 分支的 Ed25519 签名策略；默认偏好 Ex_M，`force_gfu` 规则覆盖全部受控版本；启动通知弹窗只保留“知道了”，用户仍可在设置页云控状态中保留当前 revision 的 Ex_M 例外；`restore_exm` 规则按 `min_app_version` 只让已更新到新版的客户端回到各自手动偏好（手动 GFU 仍为 GFU），未更新客户端继续 GFU；离线保留 last-known-good，策略不自动过期。`desktop.gfu_fps` 与 `desktop.launch_backend` 只能通过 `/api/desktop/settings` 修改。完整策略格式、签名、GitHub Actions 发布步骤与故障处理见 [launch-policy.md](launch-policy.md)。当前最新版本的云控能力从含本功能的新版开始，之前版本不响应。

## 6. 更新机制（Release 检查 + 安装版一键更新）

- 更新源固定为公开仓库 `MoMo-chan-987/MoMoL-r` 的 GitHub Releases：`https://api.github.com/repos/MoMo-chan-987/MoMoL-r/releases/latest`，请求头 `User-Agent: MoMoLauncher-Updater`、`Accept: application/vnd.github+json`，超时 10 秒（连接 5 秒）；不读取 draft/prerelease。GitHub API 不可用（403/429 等）时回退读取公开 `releases.atom`；Atom 不提供资产列表，但按本项目固定的 `v<版本>`/`MoMoLauncher-Setup-<版本>.exe`/`SHA256SUMS.txt` 命名约定补出同一 Release 的下载与校验地址，因此限流时仍可一键更新（实际资产缺失时下载失败并转手动下载）。
- 版本取 `momolauncher.__version__`（当前 `12261`），采用日期式编号「月日 + 当日修订序号」：`12241`、`12242`…（`tag_name` 为 `v12242`）；`has_update = latest > current`，同时兼容旧式 `vMAJOR.MINOR.PATCH` 语义版本。跨年时为保持单调，可改用 7 位 `YYMMDD + 序号` 写法（例如 `2701010`），解析器已支持 5–7 位纯数字版本。Release 的 `tag_name`/`name` 用来识别版本，`body` 取纯文本前 1500 字符，`assets` 优先选择文件名含 `setup`/`installer`/`安装` 的 `.exe`，否则任一 `.exe`，再否则回落到 `html_url`/Release 页；同时从 assets 中识别 `SHA256SUMS.txt` 得到 `checksum_url`（没有则为空）。
- `GET /api/update/status` 返回 `local`、`status`、`message`、`last_error`、`next_check_at`、`config`、`check`（含 `has_update/current/latest/release_name/published_at/html_url/release_url/download_url/checksum_url/notes/published`）、`install_supported` 与 `install`（`status/latest/progress/downloaded/total/message/error`，字节单位）。`POST /api/update/check` 执行检查并返回 `{ok:true,...status}`；`POST /api/update/apply` 仍是只读的手动下载指引。
- **安装版一键更新**（`install_supported=true` 当且仅当冻结版且 exe 目录有 `unins000.exe`；源码/非安装版为 false）：前端仅在 `has_update && install_supported && download_url` 为 `.exe 且 checksum_url 非空时显示「一键更新到 v…」，并保留「前往下载」。
  1. `POST /api/update/install`（body `{}`，**仅本机回环可调用**）读取最近一次 `check`，立即返回 `{ok:true,...install}` 并后台执行；已有更新进行中返回 409，无新版本/非安装版/缺校验/地址不合法返回 400；`GET /api/update/install-status` 供约 700ms 轮询。下载阶段可调用 `POST /api/update/install/cancel` 取消：状态先为 `cancelling`，后台线程关闭当前下载响应并清理临时目录后变为 `cancelled`；`cancelled` 不是错误，可再次启动。校验/安装/重启阶段或空闲时返回 409。
  2. 只允许 `https://github.com` 及 GitHub 资产重定向域名（`objects.githubusercontent.com`、`release-assets.githubusercontent.com`、`github-releases.githubusercontent.com`）；先下载 `SHA256SUMS.txt`，再流式下载 `MoMoLauncher-Setup-<版本>.exe`（≤300MB），要求文件名校验值存在且 SHA-256 完全匹配；任一步失败都不执行安装包。
  3. 校验通过后，在系统临时目录生成 `run_update.ps1`（含安装包、日志、当前安装目录与 exe 路径的固定值），用 `System.Diagnostics.ProcessStartInfo` + `UseShellExecute=false` 在安装包退出后直接启动 Inno 安装器（避免未签名安装包的「打开文件 - 安全警告」弹窗卡住），参数为 `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="<当前 exe 目录>" /LOG="<临时日志>"`，等待最长 5 分钟。
  4. 辅助脚本等待 2 秒让主程序退出；安装完成后启动 `<当前 exe 目录>\MoMoLauncher.exe` 并清理临时目录；失败时写 `install.log`、弹窗提示手动下载，并尽量启动旧版。桌面壳通过 `WebApp.quit_callback = DesktopApp._quit_for_update` 正常销毁窗口并退出（不走“关闭=最小化”）；回调不可用时更新器以 `os._exit(0)` 兜底结束本地服务进程。
  5. 一键更新**只下载安装包与校验文件，不发送账号数据**；安装器不包含 `config.yaml`/`data/`/`logs/`，覆盖安装保留本机数据；更新包未做代码签名验证（仅 SHA-256 完整性校验），只从固定 GitHub 仓库读取地址。
- 发现新版本时：安装版可点「一键更新」，也可手动打开 Release 下载覆盖安装；源码/非安装版/Release 缺少 `SHA256SUMS.txt` 或资产命名不符时只能手动下载。**`12240 → 12241` 是首次带一键更新的版本，12240 不含此功能，必须手动安装一次 12241；从 12241 起后续版本可一键更新。**
- 启动时若 `update.check_on_start=true` 会做一次静默检查，之后按 `check_interval_hours`（默认 6）后台检查；自动检查只读发布信息，不下载、不安装、不重启，也不会在未点击按钮时启动安装器。`update` 配置只保留 `check_on_start` 与 `check_interval_hours`。
- 命令行：`MoMoLauncher.exe update`（或源码 `uv run python main.py update`）打印当前版本、最新版本与 Release/下载地址；`update --check` 只检查。没有 `--mirror`/`--ghcr-mirror`/`--force` 等旧选项。
- 检查失败（断网、代理、GitHub 403/429 限流、仓库尚无 Release、接口返回异常）会在界面/CLI 显示中文错误；可稍后重试，或直接打开 `https://github.com/MoMo-chan-987/MoMoL-r/releases` 手动查看。历史 Release 会保留（`v12240`、`v12241`、`v12242`…），不会被后续版本覆盖或删除。

## 7. 构建、安装包与发布

### 7.1 开发环境

- Windows 11 x64；Python `>=3.11` 与 [uv](https://docs.astral.sh/uv/)；
- 本机需要 `ex_m/Release/loader.release.exe`（不提交 Git；`MOMOLAUNCHER_EXM_DIR` 可覆盖解析）；构建脚本默认从项目根 `ex_m/Release` 复制；
- 安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php)（脚本会查找 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`、`C:\Program Files (x86)\Inno Setup 6\ISCC.exe`、`C:\Program Files\Inno Setup 6\ISCC.exe` 或 `PATH` 中的 `ISCC`）；
- `uv sync` 安装运行依赖与 dev 组（`pyinstaller` 在 `[dependency-groups] dev`）；运行测试：`uv run python -m unittest discover -s tests`；前端语法检查：`node --check momolauncher/webui/app.js`。

### 7.2 `packaging/build_windows.py`

```powershell
uv run python packaging/build_windows.py
# 只构建 PyInstaller 目录、不生成安装包
uv run python packaging/build_windows.py --skip-installer
# 复用已生成的 dist、只重新打包
uv run python packaging/build_windows.py --skip-exe
```

流程：

1. PyInstaller `--onedir --windowed --name MoMoLauncher`（`--clean --noconfirm`），打包 `main.py`、`momolauncher/webui`、`assets`，带 `assets/momo.ico`、`packaging/version_info.txt`，隐藏导入 `webview.platforms.winforms`、`webview.platforms.edgechromium`、`pystray._win32`，并收集 `webview.platforms` 子模块；产物在 `dist/MoMoLauncher/`（入口 `MoMoLauncher.exe`）。
2. 将本地 `ex_m/Release` 复制到 `dist/MoMoLauncher/ex_m/Release`（缺失会报错退出），并清空发布副本 `config` 中的 `gamepath`，避免把构建机的游戏路径带入新用户安装包。
3. 编译 `installer/MoMoLauncher.iss`，生成 `release/MoMoLauncher-Setup-<version>.exe`，并写 `release/SHA256SUMS.txt`（对 `release/*.exe` 逐个计算 SHA-256）。

构建产物：`dist/MoMoLauncher/`（onedir 目录）、`release/MoMoLauncher-Setup-12261.exe`、`release/SHA256SUMS.txt`。`dist/`、`build/`、`release/`、`ex_m/`、`installer/output/` 都被 `.gitignore` 忽略。

### 7.3 Inno Setup 安装包

`installer/MoMoLauncher.iss` 的关键行为：

- 默认目录 `{localappdata}\Programs\MoMoLauncher`（当前用户安装，`PrivilegesRequired=lowest`，无需管理员）；`ArchitecturesAllowed=x64compatible`；`AppId` 固定 GUID，`UsePreviousAppDir=yes`；
- 安装 `dist/MoMoLauncher/*`，并复制 `README.md`、`docs/desktop.md`、`docs/privacy.md`；许可页为 `LICENSE`，安装前说明为 `packaging/install-info.txt`；中文/英文语言；
- 创建开始菜单快捷方式；桌面快捷方式为可选任务（默认勾选/`checkedonce`）；`AppMutex=Local\MoMoLauncher.SingleInstance` 与桌面单实例互斥量一致；安装结束可选启动程序；
- 卸载时删除 `{app}\data`、`{app}\logs`、`{app}\config.yaml`、`{app}\desktop-state.json`、`{app}\desktop-ipc.json` 与 `{app}\ex_m`（连同程序文件）。**卸载会删除账号、配置、日志与窗口状态；请先备份。**

安装包未签名，首次运行可能被 SmartScreen 拦截：点击「更多信息」→「仍要运行」；不要关闭 Windows Defender 或绕过企业策略。安装包内 Ex_M 同样未签名。

### 7.4 发布流程（当前为手动）

1. 确认版本号一致：`pyproject.toml` 的 `version`、`momolauncher/__init__.py` 的 `__version__`、`installer/MoMoLauncher.iss` 的 `MyAppVersion`/`VersionInfoVersion`、`packaging/version_info.txt` 与 `packaging/install-info.txt`。当前为 `12261`，安装包文件名由 `pyproject.toml` 的 `version` 拼出；
2. 运行测试（§7.1）并清理/确认不提交 `ex_m/`、`config.yaml`、`data/`、`logs/`、`release/` 等；
3. 执行 `uv run python packaging/build_windows.py`，核对 `release/MoMoLauncher-Setup-<version>.exe` 与 `release/SHA256SUMS.txt`；
4. 提交版本改动，创建并推送 tag（例如 `v12261`）；在 GitHub 上创建对应**新的**公开 Release，上传安装包与 `SHA256SUMS.txt`（两者缺一不可：安装版一键更新需要 `SHA256SUMS.txt`），填写更新说明（Release body 的前 1500 字符会显示在应用更新面板）；**不要删除或覆盖旧 Release**（从 `v12240` 起保留历史版本），也不要在同一版本上反复替换资产；
5. 应用内更新检查读取 `/releases/latest`；发布后打开「版本更新」面板或运行 `update --check` 验证。安装版从 `12241` 起可在面板点「一键更新」；首个 `12240 → 12241` 需手动覆盖安装；
6. 发布前运行 `privacy_guard.py --release`；上传后核对公开资产只含安装包与 `SHA256SUMS.txt`、哈希一致。旧的 Docker/GHCR/GitHub Actions 部署与自更新不参与本桌面版的发布链路。

## 8. 安全与隐私边界

- **本机工具**：桌面后端只绑定 `127.0.0.1`；HTTP 入口对所有 GET/POST（含静态资源）先做回环校验，非回环一律 `403 {"ok": false, "error": "仅允许本机访问"}`。服务没有登录会话、密码认证、LAN/外网监听或独立浏览器入口；不要把回环端口通过端口转发/反向代理暴露给不可信网络。
- **无遥测**：本项目不设服务器、不上传账号/日志/设备信息到作者；外部请求包括【数据删除】/【数据删除】官方接口、官方内容的官方公开启动器接口与官方图片（无 Cookie/登录态，可关闭）、GitHub Releases 更新检查、桌面界面内 Geetest（`static.geetest.com`）与用户通过系统默认浏览器打开的外部链接。Ex_M 的联网行为由该第三方程序自身决定，请自行评估。
- **本地明文数据**：`config.yaml`、`data/credentials.yaml`、`logs/`、`desktop-state.json` 等都是本地明文/普通文件；请限制 Windows 账户访问、不要把程序目录放在共享位置。发布 issue/日志前脱敏账号名、UID、昵称、Cookie、stoken、device_fp 等。
- **公开仓库与公开 Release**：仓库只包含源码、文档与构建脚本，不包含 `ex_m/`、真实配置/凭证或用户数据；Release 的安装包会附带 Ex_M（第三方未签名）。下载时请核对 `SHA256SUMS.txt`（`certutil -hashfile MoMoLauncher-Setup-12242.exe SHA256` 或 PowerShell `Get-FileHash`）；只从本项目公开 Release 获取。
- **外部链接**：桌面窗口只通过 `open_external` 把 `http(s)` 链接交给系统浏览器；不会在桌面 WebView 中打开任意网页。更新检查只读取公开 Release API，不执行 Release 中的任何脚本。
- **账号风险**：自动化签到、验证码/风控与「启动【数据删除】」涉及第三方程序，使用风险自担；本项目不承诺绕过【数据删除】风控。Ex_M 仅随安装包提供，不从源码仓库获取。

## 9. 与原版 MiyoQian 的差异

| 项目 | MoMoLauncher |
| --- | --- |
| 形态 | 独立桌面版（WebView2 窗口 + 托盘 + 安装包），原项目与旧快捷方式不动 |
| 入口 | 无参数/`desktop`/`--autostart` 进桌面窗口；CLI 保留（`init/login/run/show/note/daily-note/update`）；独立浏览器入口已移除（12242） |
| Web 界面 | 12241 曾支持独立浏览器 Web UI；12242 已移除独立浏览器访问，只保留 WebView2 桌面窗口内嵌的本地界面（`momolauncher/webui/` + `service/web.py` 回环后端，不能删除，否则桌面白屏）；内嵌界面继续随版本更新 |
| 数据位置 | 程序目录旁（便携）；首次全新空白，不复制旧项目配置/凭证/日志 |
| 保留游戏 | 国服【数据删除】、【数据删除】、【数据删除】；云游戏：【数据删除】、【数据删除】；BBS 保留【数据删除】、大别野、【数据删除】、【数据删除】、【数据删除】 |
| 移除内容 | 国际服 【数据删除】；【数据删除】、【数据删除】、【数据删除】、【数据删除】；全部推送/QQ/OneBot；旧 Git/GHCR/Docker 自更新与镜像；独立浏览器 Web UI 与旧浏览器启动脚本（12242）；旧上游 Docker/GitHub Actions 部署不再是本桌面版安装方式 |
| 新增桌面能力 | 关闭行为、托盘、单实例、窗口记忆、开机自启（安装版）、桌面设置（关闭行为、自启、游戏路径、Ex_M 启动选项）、启动【数据删除】（Ex_M，启动后自动最小化）、首页便笺预览与「今日任务」、紫藤/雾粉主题；见 §4.5 与 daily-note |
| 更新 | 公开 Release 检查；历史 Release 保留；安装版（12241+）支持下载+SHA-256 校验+静默安装+自动重启的一键更新；源码/非安装版仍手动下载；`update` CLI 只读 |
| 验证码 | 自动识别（打码狗/自定义接口）已移除；桌面界面人工 Geetest 保留并扩展到【数据删除】社区任务 `1034`（自动弹窗、通过后重试一次）；便笺 `1034` 与登录 AIGIS 人工链路保留 |

## 10. 已知限制

- 仅 Windows 11 x64；依赖系统 Edge WebView2 Runtime（未随包内置固定版本）；安装包与 Ex_M 均未签名，SmartScreen/杀毒软件可能提示。
- 桌面单实例只约束桌面入口；12242 起没有可单独启动的浏览器/服务入口或第二个并行实例。不要在同一程序目录并行运行旧版本或手工副本，避免同时写 `config.yaml`/`data/`。桌面模式使用随机回环端口；`LocalHTTPServer` 仍会在 `port..port+29` 内顺延。
- 托盘依赖 Windows 通知区域；图标可能被折叠到溢出面板。托盘创建失败时只记录日志；`--autostart` 下会退化显示主窗口。
- `gamepath` 与 `fpsvalue`/`ndither`/`hideuid` 以 Ex_M 读取的值为准；`gamepath` 必须是本机存在的 `.exe`，帧率上限必须是 1–1000 的整数，两个开关只能是 `0`/`1`。修改只在保存时写入 Ex_M `config`，下次通过「启动【数据删除】」生效；不校验该 exe 是否真是【数据删除】、不保证与 Ex_M 版本兼容。
- Ex_M 是第三方程序：源码仓库不含、行为/更新/兼容性不由本项目保证；缺失或被删除时启动按钮禁用。
- 独立浏览器 Web UI 不再提供（12242）；不能用浏览器访问桌面界面，这是设计边界，不是故障。`momolauncher/webui/` 的静态资源与 `service/web.py` 的本地回环服务是桌面窗口本体，删除或绕过会导致白屏/界面不可用。
- 更新检查依赖 GitHub 可达与仓库已有公开 Release；不检查 prerelease/draft。一键更新仅在安装版且 Release 同时提供安装包与 `SHA256SUMS.txt` 时可用；GitHub API 限流回退 Atom 时按固定命名约定补出资产地址，仍可尝试一键更新（若资产缺失/命名不符则失败并转手动下载）。自动检查本身不下载/不安装，需用户点击「一键更新」。
- 一键更新做整包覆盖、不做增量更新、代码签名验证或自动回滚（仅校验 SHA-256 完整性）；首次 `12240 → 12241` 需手动安装；如一键更新失败，辅助脚本会提示手动下载并尽量重启旧版，覆盖安装前仍建议备份 `config.yaml`/`data/`。
- 【数据删除】社区任务人工 Geetest 依赖 `static.geetest.com` 脚本可达；取消/180 秒超时/验证失败会把该项记为失败并继续其余任务；每次 1034 只人工重试一次，不自动打码、不循环。游戏内签到/游戏社区签到的 1034 仍按失败跳过处理。
- 首次启动/卸载的行为与数据位置见 §3.6、§7.3。`desktop-state.json` 只保存窗口几何，可删除以重置窗口位置；`config.yaml`/`data/` 保存账号与设置，不要随意删除。

## 11. 排错

| 现象 | 排查 |
| --- | --- |
| SmartScreen 提示「Windows 已保护你的电脑」 | 安装包未签名；点「更多信息」→「仍要运行」。核实来自本项目公开 Release 与 `SHA256SUMS.txt`；不要关闭系统防护 |
| 双击没窗口、只有托盘图标（或什么都没有） | 检查任务栏/通知区域溢出面板；托盘菜单「打开主界面」。`--autostart` 启动会隐藏到托盘；托盘失败会显示窗口。查看 `logs/desktop.log`、`logs/desktop-error.log` |
| 提示缺少 WebView2 / 窗口白屏 | Win11 通常自带 Edge WebView2 Runtime；缺失或损坏时安装 Microsoft Edge WebView2 Runtime 后重启。查看 `logs/desktop-error.log`。若自行裁剪过程序文件，确认没有删除 `momolauncher/webui/` 或本地回环服务（它们是桌面界面本体，删除会白屏） |
| 再次双击启动没反应/旧窗口不出现 | 桌面版是单实例：第二次启动应唤醒已有窗口；在任务栏/托盘找。若仍不行，先退出旧实例（托盘「退出 MoMoLauncher」或任务管理器），再启动；`desktop-ipc.json` 是运行时文件，勿手工伪造 token |
| 端口被占用 | 桌面模式每次在启动时探测随机空闲回环端口，`LocalHTTPServer` 在 `port..port+29` 内顺延，通常不会冲突；实际地址见 `logs/desktop.log`/`logs/momolauncher.log` 的「本地界面服务」行。不要同时启动两个会写同一份配置的进程 |
| 想从浏览器打开界面 / 旧地址打不开 | 12242 已移除独立浏览器 Web UI、固定监听端口与自动打开浏览器；请直接启动桌面窗口。`momolauncher/webui/` 仍作为桌面内嵌界面随包分发，不是被删除 |
| 提示「仅允许本机访问」/ 其他设备打不开 | 服务只绑定 `127.0.0.1` 并拒绝非回环请求（403），不提供 LAN/外网监听、密码登录或独立浏览器入口；不要通过端口转发/反向代理暴露回环端口，请在运行 MoMoLauncher 的本机桌面窗口操作 |
| 启动【数据删除】按钮灰色或提示 Ex_M 未找到 | 安装版应带 `ex_m/Release`；检查安装目录是否被杀软隔离/删除。源码模式把 `ex_m/Release/loader.release.exe` 放到项目根（或用 `MOMOLAUNCHER_EXM_DIR` 指向包含它的目录/其上级） |
| 启动【数据删除】报「路径无效或未设置」 | 在「桌面设置」填入存在的 `【数据删除】.exe` 完整路径并保存；确认 Ex_M `Release/config` 存在且可写；支持带引号的复制路径（保存时会去掉成对引号） |
| Ex_M 启动选项为空、置灰或保存失败 | 先看 `exm_available`/`exm_config_available`：未找到 Ex_M 或 `Release/config` 时整组禁用；配置存在但某个键缺失/非法时对应字段为空/未勾选，可按项填写保存。`fpsvalue` 必须是 1–1000 的整数，`ndither`/`hideuid` 只能是 0/1；写失败看 `Release/config` 是否可写或 API 返回的 400 信息。保存后需在下一次通过「启动【数据删除】」时生效 |
| 点击启动后没有反应 / 提示需要管理员授权 | Ex_M 的 loader 要求管理员权限；请在 Windows 弹出的 UAC 提示中选择「是」。取消后界面会提示已取消或未获授权，可再次点击重试；不要用「以管理员身份运行整个 MoMoLauncher」来绕过，程序自身不需要管理员权限 |
| 杀毒软件报毒/隔离 | PyInstaller 单文件与未签名 Ex_M 可能误报；只从公开 Release 下载并核对 SHA256。不要把安全软件完全关闭；确认为误报后再恢复到信任区 |
| 检查更新失败 | 确认能访问 GitHub API；网络/代理超时、GitHub 403/429 限流、尚未发布 Release 都有中文提示；稍后重试或直接打开 Releases 页面。`update --check` 同样只读 |
| 卸载后配置/账号没了 | 设计如此：卸载会删除程序目录下 `config.yaml`、`data/`、`logs/`、`desktop-state.json`、`desktop-ipc.json`、`ex_m/`；卸载前先把需要保留的文件抄出 |
| 想迁移到另一台电脑 | 退出程序后整体复制安装目录的程序文件与数据（`config.yaml`、`data/`、`logs/` 等）；注意账号凭据是明文且与新机器路径有关（【数据删除】路径需在「桌面设置」重设） |
| 源码模式无法启动桌面窗口 | 需要 `uv sync` 安装 `pywebview`/`pystray`；仅 Windows 可用 WebView2 后端。源码模式的 `autostart_supported=false`，开机自启仅在安装版可用 |

## 12. 维护参考

> 以下源码与测试链接是仓库内路径；安装包附带 `README.md`、本文（`docs/desktop.md`）与 `docs/privacy.md`，完整源码、测试与 `docs/daily-note.md` 请在 GitHub 仓库查看。

- 源码：[`../main.py`](../main.py)、[`../momolauncher/desktop/app.py`](../momolauncher/desktop/app.py)、[`../momolauncher/desktop/single_instance.py`](../momolauncher/desktop/single_instance.py)、[`../momolauncher/core/desktop.py`](../momolauncher/core/desktop.py)、[`../momolauncher/core/updater.py`](../momolauncher/core/updater.py)
- 构建与安装：[`../packaging/build_windows.py`](../packaging/build_windows.py)、[`../packaging/version_info.txt`](../packaging/version_info.txt)、[`../packaging/install-info.txt`](../packaging/install-info.txt)、[`../installer/MoMoLauncher.iss`](../installer/MoMoLauncher.iss)
- 配置与入口：[`../config.example.yaml`](../config.example.yaml)、[`../pyproject.toml`](../pyproject.toml)、[`../.gitignore`](../.gitignore)
- 测试：[`../tests/test_desktop_shell.py`](../tests/test_desktop_shell.py)（窗口几何、IPC、JS API、入口分发）、[`../tests/test_desktop_backend.py`](../tests/test_desktop_backend.py)（桌面 API、回环限制、Ex_M 启动选项/gamepath、自启、更新接口）、[`../tests/test_updater_release.py`](../tests/test_updater_release.py)（Release 解析/引导）、[`../tests/test_launcher.py`](../tests/test_launcher.py)（`local_app_url`、旧浏览器/密码符号与入口已移除）、[`../tests/test_preview_launcher_qa.py`](../tests/test_preview_launcher_qa.py)（首页预览契约、回环校验、端口顺延与文档一致性）、[`../tests/test_pruning.py`](../tests/test_pruning.py)（功能裁剪/旧配置兼容，含旧 `web` 段丢弃）；`tests/` 下其余便笺/预览用例。实际数量和通过情况以 `uv run python -m unittest discover -s tests` 输出为准
- 便笺协议与 `1034` 人工验证：[daily-note.md](https://github.com/MoMo-chan-987/MoMoL-r/blob/main/docs/daily-note.md)；许可与免责声明：[README.md](../README.md)
