# 账号数据与隐私边界

本文说明 MoMoLauncher 的账号数据放在哪里、哪些代码会联网、以及为什么后续更新不会把账号数据带到 GitHub。

## 一句话结论

账号数据**只保存在本机**。应用本身没有任何 `git`、`push`、上传文件或遥测代码；更新检查只向 GitHub 发只读 `GET` 请求（Release API / releases.atom）；启用官方内容时，首页会向官方公开启动器接口发无 Cookie、无登录态的只读 `GET` 请求（见下）。这些请求都不会发送账号、Cookie、日志或本地文件。桌面窗口使用只监听 `127.0.0.1` 的本地回环界面服务，仅接受本机回环请求；从 12242 起不再有独立浏览器入口、外网/LAN 监听或 Web 密码。维护者在提交、推送、打包、上传 Release 时另有强制守卫，禁止运行数据进入 Git 或发布资产。

## 本机数据位置

安装版数据在程序目录（exe 所在目录，即 `%LOCALAPPDATA%\Programs\MoMoLauncher`）；源码方式运行则在项目根目录。包括：

| 位置 | 内容 | 是否进 Git / 安装包 |
| --- | --- | --- |
| `config.yaml` | 账号列表（非敏感字段）、任务/设备/桌面设置等；旧 `web` 段（监听地址/端口/密码）加载时自动丢弃 | 否；仅 `config.example.yaml` 模板入库 |
| `data/credentials.yaml` | Cookie、`stoken`、设备凭据、云游戏令牌等 | 否 |
| `data/webview/` | WebView2 桌面内嵌界面数据（缓存/本地存储） | 否 |
| `data/daily-status.json` | 首页「今日任务」当日状态（账号名/角色、奖励、进度；不含 Cookie/token） | 否 |
| `data/official-content/` | 官方内容缓存：`feed.json`（背景/banner/帖子公开字段及图片私有登记表）+ `images/`（按需下载的官方图片，总量上限 64 MiB）；不含账号、Cookie 或登录态 | 否 |
| `logs/` | 运行日志（可能含账号名、UID、接口信息） | 否 |
| `desktop-state.json` | 窗口位置/大小等 | 否 |
| `desktop-ipc.json` | 单实例 IPC 端口与随机令牌（仅本机回环） | 否 |
| `qrcode.png` | 登录二维码临时文件 | 否 |
| `ex_m/` | 第三方启动辅助组件（仅随安装包分发，不入 Git） | 否 |

这些路径都写入了 `.gitignore`；`scripts/privacy_guard.py` 也会按路径拦截，即使 `.gitignore` 被改动也不会被静默提交。

## 应用会联网做什么

- 登录、签到、便笺、云游戏、兑换等：只调用对应的官方游戏/社区接口，用你本机保存的凭据完成你主动发起的操作。
- 官方内容（当前仅一款游戏）：默认启用；从 `hyp-api.mihoyo.com` 的两个公开启动器接口读取背景、banner 与活动/公告/资讯，并从 `mihoyo.com` / `miyoushe.com`（含子域名）官方 CDN 按需下载图片。**不发送 Cookie、Authorization 或账号信息**；只在设置「官方内容」启用时运行，关闭后既不联网也不读该缓存。图片只接受 https、webp/png/jpeg、校验 magic/类型且单张 ≤8 MiB，缓存到 `data/official-content/`，可在界面「清除缓存」随时删除。公开 feed 只返回本机 `/api/official/media/<media_id>`，不暴露原始 CDN 地址；点击官方资讯/仓库链接只用系统默认浏览器打开。
- 本机界面：桌面窗口通过 `127.0.0.1` 的随机端口加载 `momolauncher/webui/` 静态资源并调用本机 API；`Handler` 在任何路由前统一拒绝非回环请求（`403 {"ok": false, "error": "仅允许本机访问"}`），不监听 LAN/外网，也没有独立浏览器入口、密码登录或会话 Cookie。`momolauncher/webui/` 与 `service/web.py` 是桌面界面本体，仍随安装包发布。
- 检查更新：只向 GitHub 公开仓库发送 **GET** 请求读取最新 Release；失败时回退读取公开 Atom feed。请求不携带 Cookie、账号、日志、设备信息或本机文件。
- 安装版一键更新：只有你点击「一键更新」后，才会向 GitHub Release 下载安装包和 `SHA256SUMS.txt` 到系统临时目录并校验 SHA-256；随后启动安装器覆盖安装并重启。下载去程不携带任何账号/日志/本机数据，更新完成后临时目录由辅助脚本清理；不会上传任何文件。
- **没有** 遥测、崩溃上报、分析统计、自动上传日志、Git 推送或把本地文件发到 GitHub 的功能。

## 防止数据进入 GitHub 的守卫

1. **Git 忽略**：`.gitignore` 覆盖 `config.yaml`、`config.local.yaml`、`config-*.yaml`、`data/`、`logs/`、`desktop-state.json`、`desktop-ipc.json`、`qrcode.png`、`*.log`、`*.har`、`*.cookie`、`credentials*`、`.env*`、`backups/`、`exports/`、`*.db`、`ex_m/`、`release/`、`dist/`、`build/` 等。
2. **提交/推送钩子**：仓库自带 `.githooks/pre-commit` 与 `.githooks/pre-push`；本仓库已执行 `git config core.hooksPath .githooks`。新克隆后运行一次同样命令即可启用。
3. **隐私守卫** `scripts/privacy_guard.py`：
   - `--staged`：提交前检查暂存区路径与内容；
   - `--all`：检查已跟踪文件和未忽略的新文件；
   - `--tracked` / `--history`：检查当前提交与全部可达提交历史；
   - `--git-range A..B`：推送前检查新增提交；
   - `--release`：发布前检查仓库、`release/` 白名单、`SHA256SUMS.txt` 哈希与 `dist/` 是否混入运行数据。
   - 路径规则拦截运行配置、数据/日志/备份目录、凭证/二维码/状态文件和构建目录；内容规则拦截长 Token/Cookie、长账号 UID、GitHub 令牌、私钥等。命中只打印文件/规则名，不打印敏感值。
   - 钩子可被 `--no-verify` 跳过，因此发布前还必须单独运行 `--all`、`--history`、`--release` 以及下面的构建检查。
4. **构建强制检查**：`packaging/build_windows.py` 在打包前后调用 `assert_clean_dist()`，一旦 `dist/MoMoLauncher` 里出现 `config.yaml`、`data/`、`logs/`、`desktop-ipc.json`、`*.log`、`credentials*` 等立即中止；构建器会先删除并重建 `dist/MoMoLauncher`。
5. **安装包纵深防御**：`installer/MoMoLauncher.iss` 的 `[Files]` 明确 `Excludes` 运行配置/数据/日志/凭证；安装包只打进 `dist/MoMoLauncher/*`、`README.md`、`docs/desktop.md`、`docs/privacy.md`，不打包 `release/`、`dist/` 之外的用户目录。
6. **Release 白名单**：`release/` 只允许 `MoMoLauncher-Setup-<版本>.exe` 与 `SHA256SUMS.txt`；构建脚本生成 SHA 前会清掉旧安装包并拒绝白名单外文件；`privacy_guard.py --release` 还要求工作区干净、哈希一致、历史与工作区均无命中。上传 Release 时只上传这两个文件。
7. **自动化回归**：`tests/test_privacy_guard.py` 覆盖路径规则、凭证形状拦截、`.gitignore`、钩子、构建/安装器守卫与当前仓库扫描；`tests/test_momo_qa.py` 覆盖 GitHub-facing 文案脱敏。

## 更新与卸载时数据会怎样

- **覆盖安装/升级（同目录，包括一键更新）不会删除或覆盖已有账号数据**：安装包不包含 `config.yaml`、`data/`、`logs/`、`desktop-state.json`，升级只替换程序文件、文档与 `ex_m/`。之前实测：覆盖安装前后 `config.yaml`、`data/credentials.yaml` 保持原时间戳；构建前也已确认安装包源目录没有任何运行数据。一键更新仅把安装包与校验文件放在系统临时目录（不含账号数据），辅助脚本完成后清理。
- **卸载会删除** `config.yaml`、`data/`、`logs/`、`desktop-state.json`、`desktop-ipc.json` 与 `ex_m/`（见安装脚本 `[UninstallDelete]`）。卸载前如需保留，请先自行备份整个程序目录；注意备份文件不要放进 Git 仓库或发给他人。
- 账号数据目前以本机用户配置文件形式明文保存（依赖 Windows 用户账户权限保护），请勿把程序目录、`data/` 或日志复制到公开仓库、网盘公开链接或聊天群；如需分享排错信息，请只截取脱敏后的片段。

## 每次发版的强制顺序

1. 不在仓库内放入任何运行数据；不执行 `git add -f`，不绕过钩子。
2. `git add` 后提交钩子自动跑 `--staged`；再手动跑 `--all`、`--history`。
3. 重新构建：`python packaging/build_windows.py`（自动清 `dist`、重建 exe、硬检查、排除数据、生成新 SHA）。
4. `python scripts/privacy_guard.py --release`（须通过；要求工作区干净）。
5. 提交并推送（pre-push 会检查新增提交）；创建/更新 Release 时**只上传** `release/MoMoLauncher-Setup-<版本>.exe` 与 `release/SHA256SUMS.txt`，并更新说明中的 SHA。
6. 上传后抽查公开资产列表与安装包 SHA-256，确认无多余文件。

## 当前审计记录（2026-12-26，12261）

- `git ls-files` 无 `config.yaml`、`data/`、`logs/`、`credentials*`、桌面状态文件；仅 `config.example.yaml` 模板。
- 提交历史无上述运行数据；`privacy_guard.py --history` 通过。
- 公开 Release 每个版本仅含 `MoMoLauncher-Setup-<版本>.exe`、`SHA256SUMS.txt`；历史版本保留（`v12240`、`v12241`、`v12242`…），`dist/MoMoLauncher` 无运行数据。
- 已安装版的 `config.yaml` / `data/credentials.yaml` 位于你选择的安装目录（默认 `%LOCALAPPDATA%\Programs\MoMoLauncher`，也可安装到 `D:\Softwares\MoMoLauncher`），不在仓库目录中；核对只查看文件是否存在与大小/时间，不读取或输出内容。
- 12242 起独立浏览器 Web UI 已移除：本地回环服务只服务桌面窗口，非回环请求 403；旧 `web` 配置段（含旧密码哈希）加载时丢弃；`momolauncher/webui/` 是桌面内嵌界面本体，不是可删除的独立站点。
- 12252 界面重构新增 `data/official-content/` 本机缓存（公开 feed + 按需下载的官方图片，上限 64 MiB，不含账号/凭证；关闭官方内容后不联网也不读缓存）；仅从官方公开启动器接口与官方 CDN（mihoyo.com / miyoushe.com）无 Cookie 读取；`official` 设置只能通过 `/api/official/settings` 修改，普通 `/api/config` 保存会保留服务端值。字体目录包含默认界面字体 HarmonyOS Sans SC（Regular / Medium / Bold 未修改字重，随官方许可文本）与仅用于品牌装饰的得意黑 Smiley Sans（OFL-1.1）；字体通过本机回环静态资源提供，不请求外部字体服务，也不包含账号数据。
- 启动策略云控：客户端启动时及约每 30 分钟只读 GET `https://raw.githubusercontent.com/MoMo-chan-987/MoMoL-r/control/launch-policy.json`，校验 Ed25519 签名，不发送 Cookie、Authorization 或账号信息；最近有效策略、手动例外、已确认通知及“是否经历过强制”的本地提示标记缓存在 `data/launch-policy-state.json`。不新增遥测。随包 GFU 自身启动时仍会向其上游 `ys.ex-m.net` 请求版本信息（无账号数据）；MoMoLauncher 仅通过 `LastVersionNotify` 抑制其更新弹窗，不阻止该请求。GFU 不读取账号/凭证。
- 12260 的安装版一键更新下载阶段可取消：取消会关闭当前下载响应并删除系统临时更新目录里未完成的安装包/校验文件；不新增网络请求、遥测或本地数据文件。
- 12260 起点击「启动【数据删除】」时 Ex_M 的黑色控制台窗口隐藏；Ex_M 的 stdout/stderr 只写入系统临时目录 `MoMoLauncher-launch-*/launch.log`（最多读取 64 KiB）并转换为应用内「Ex_M 启动信息」提醒，下一次 Ex_M 启动或程序退出时清理；若未捕获到文字，则仅使用本地配置已有的游戏目录/路径与 loader 工作目录生成回退行。不会发送到网络，也不包含账号/凭证。
- 12261 只调整界面字体（默认 HarmonyOS Sans SC，随官方许可文本）、文字字号/颜色、头像展示与设置导航对齐，不新增网络请求、遥测或本地数据文件；升级保留已有 `ex_m/Release/config`（含游戏路径），启动时只把 `config.yaml` 中已有的有效游戏路径补回 ExM 配置，不上传任何配置。

如发现任何疑似泄漏或对守卫有疑问，请先不要推送/上传，人工确认后再继续。
