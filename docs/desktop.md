# MoMoLauncher 桌面版说明

> 本文面向使用、排查和维护 MoMoLauncher 桌面版的用户与开发者。当前版本 `12240`，仅支持 Windows 11 x64。安装包未做代码签名，首次运行可能触发 SmartScreen；内置的 `Ex_M` 是第三方未签名程序，详见 §5 与 §8。账号数据只保存在本机、不会上传 GitHub；防泄漏机制与每次发版检查见 [privacy.md](privacy.md)。

## 1. 它是什么

MoMoLauncher 是 [MiyoQian](https://github.com/MoMo-chan-987/MiyoQian) 的独立桌面衍生项目，原项目与旧快捷方式保持不动。它保留【数据删除】的账号、国服游戏社区签到（【数据删除】、【数据删除】、【数据删除】）、云游戏签到（【数据删除】、【数据删除】）、【数据删除】任务、商品兑换、【数据删除】实时便笺（含 `1034` 人工验证与首页预览）、每日调度、设备管理、Web 控制台与 CLI，并新增：

- WebView2 原生窗口（不是浏览器标签页），保留现有的浅色 Web UI；
- 托盘图标、单实例唤醒、窗口大小/位置记忆、关闭行为选择、可选开机自启；
- 顶部「启动【数据删除】」按钮与「桌面设置」面板，内置 Ex_M 启动器；
- 基于公开 GitHub Release 的版本检查（只提示并打开下载页，不自动安装）；
- 自包含的 PyInstaller onedir 构建与 Inno Setup 安装包。

已从本桌面版移除的功能：国际服（【数据删除】）、【数据删除】、【数据删除】、【数据删除】、【数据删除】、全部推送渠道（含 QQ/OneBot/QQ 官方机器人等）、旧版 Git/GHCR/Docker 自更新与镜像加速。完整的移除清单见 §9。

## 2. 运行模式与入口

统一入口是 `main.py`（安装版为 `MoMoLauncher.exe`）。打包态会先切到 exe 所在目录，`config.yaml`、`data/`、`logs/`、`desktop-state.json` 等都以 exe 目录为基准（便携模式）；从源码运行时以项目根为基准。

| 启动方式 | 行为 |
| --- | --- |
| `MoMoLauncher.exe`（无参数）/ `desktop` / `--desktop` | 打开桌面窗口：`pywebview` + WebView2，后端在 `127.0.0.1` 随机端口运行，设置 `MOMOLAUNCHER_DESKTOP=1` |
| `MoMoLauncher.exe --autostart` | 由开机自启注册表调用：启动桌面后端并隐藏到系统托盘；若托盘启动失败会退回显示窗口 |
| `MoMoLauncher.exe serve --open-browser`（或 `--open`） | 浏览器控制台模式：按 `web.host`/`web.port`（默认 `127.0.0.1:5890`，被占用会自动顺延）启动后端并在就绪后用默认浏览器打开 |
| `MoMoLauncher.exe serve` | 只启动浏览器控制台，不自动打开浏览器 |
| `MoMoLauncher.exe note`、`run`、`login`、`show`、`update` | 命令行子命令（见 §2.1）；不启动桌面窗口 |
| 源码：`uv run python main.py`（或 `desktop`/`--desktop`/`--autostart`） | 与安装版相同的桌面入口；需要 `uv sync` 装好 `pywebview`/`pystray` 等依赖 |
| 源码：`uv run python main.py serve --open-browser`、`note`、`run`、`login`、`show`、`update` | 与安装版相同的浏览器/CLI 入口 |

安装版是窗口程序（PyInstaller `--windowed`）。从终端执行带子命令的 `MoMoLauncher.exe` 时，入口会尝试附加到父控制台，让 `note`/`run`/`update` 的输出可见；没有控制台或输出被重定向时会改用空输出，避免崩溃。

### 2.1 CLI 子命令

```powershell
# 安装版（在包含 MoMoLauncher.exe 的目录，或已加入 PATH）
.\MoMoLauncher.exe note --json
.\MoMoLauncher.exe run --account main
.\MoMoLauncher.exe serve --open-browser
.\MoMoLauncher.exe show
.\MoMoLauncher.exe update --check

# 源码模式
uv run python main.py note
uv run python main.py run
uv run python main.py login --account main
uv run python main.py serve --open-browser
uv run python main.py show
uv run python main.py update --check
```

- `note`（别名 `daily-note`）：只读查询【数据删除】便笺，`--account` 与 `--json` 见 [daily-note.md](https://github.com/MoMo-chan-987/MoMoL-r/blob/main/docs/daily-note.md)。它不启动桌面窗口，也不弹验证；`1034` 时提示先到 Web 便笺页完成人工验证或在【数据删除】 App 打开一次便笺。
- `run`：执行启用的签到任务（`--account`、`--games-only`、`--bbs-only`、`--game`）；`login`：扫码登录并写入凭证；`show`：打印配置摘要；`update`：只检查并打印 Release 信息，不下载、不安装（`--check` 仅检查）。
- 安装版未显式传 `-c/--config` 时，CLI 默认使用 exe 目录下的 `config.yaml`。
- 源码模式仓库根仍带有 `run.bat`，它执行的是浏览器模式 `serve --open-browser`，不是桌面窗口入口。

## 3. 桌面架构

```text
main.py
  └─ 无参数 / desktop / --autostart
       └─ momolauncher.desktop.app.run_desktop()
            ├─ 单实例：命名互斥量 Local\MoMoLauncher.SingleInstance
            │    └─ 首实例：回环控制套接字 + desktop-ipc.json（port/token/pid）
            │    └─ 次实例：读取 IPC 发送 {"action":"show","token":…} 后退出
            ├─ 本地后端：WebApp + create_server("127.0.0.1", 随机端口)
            │    ├─ HTTP 线程：serve_forever（复用完整 Web 控制台 / API）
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

- 由 `pywebview` 的 `edgechromium` 后端（系统 Microsoft Edge WebView2 Runtime）承载本地 Web 控制台；`private_mode=False`，WebView2 数据放在 `data/webview/`。
- 默认尺寸 `1280×820`，最小 `980×660`；标题 `MoMoLauncher`，原生边框/标题栏，背景色 `#f4f8fc`，图标取 `assets/momo.ico`。窗口可缩放、可选中文本、禁用页面缩放。
- 窗口加载完成后，由注入的脚本把 `target="_blank"` 链接与 `window.open(http(s)…)` 改为调用 `window.pywebview.api.open_external(url)`；`open_external` 只接受 `http://` 或 `https://`，交给系统默认浏览器打开，不把外部页面加载进桌面窗口。
- 若 `pywebview`/WebView2 启动失败：写入 `logs/desktop-error.log`，弹出 Windows 消息框说明原因并退出；WebView2 Runtime 缺失的排查见 §11。

### 3.2 本地回环后端

- 桌面壳在启动时创建一个临时探测套接字取得空闲端口，再用 `WebApp` + `create_server("127.0.0.1", port)` 绑定；端口只在本机回环上监听，不对局域网暴露。`WebApp` 与浏览器模式是同一套实现，因此账号、设备、便笺、调度、兑换、更新 API 完全一致。
- 桌面模式设置 `MOMOLAUNCHER_DESKTOP=1`，供 `/api/desktop/info` 报告 `desktop_mode: true`，并让更新状态里的 `local.mode` 显示为 `desktop`。
- 本机回环访问不要求先设置 Web 密码；只有监听非回环地址（如 `0.0.0.0`）时才走密码认证。`GET /api/desktop/info` 在外部监听时仍需先通过 Web 登录（与其它 `/api/*` 一致）；登录后非回环客户端可读，但会返回 `local: false`。桌面写操作更严格：`POST /api/desktop/settings`、`POST /api/desktop/launch-game` 仅接受回环客户端，其它来源返回 `403 {"error":"仅允许本机操作"}`。详见 §4。
- Web 控制台的浏览器模式（`serve`）仍按 `web.host`/`web.port` 监听；默认 `127.0.0.1:5890`。若被占用，`create_server()` 会尝试后续端口并打开/打印实际端口。

### 3.3 托盘与关闭行为

关闭窗口时，`DesktopApp` 读取 `config.yaml` 的 `desktop.close_behavior`（每次关闭重新读取，非法值回退默认）：

| 值 | 行为 |
| --- | --- |
| `minimize_to_taskbar`（默认） | 拦截关闭并最小化到任务栏；窗口、后端、调度器继续运行，可再次点击任务栏图标恢复 |
| `minimize_to_tray` | 拦截关闭并隐藏窗口到系统托盘；后端与调度继续运行 |
| `exit` | 真正关闭窗口，退出主循环，并在 `finally` 中停止托盘、单实例 IPC、调度器与 HTTP 服务 |

托盘由 `pystray` 独立线程运行，菜单固定为「打开主界面」（默认项，点击还原并置前）和「退出 MoMoLauncher」（真正退出并停止后端）。托盘在窗口 `loaded` 后或 GUI 主循环启动后创建；`--autostart` 启动时窗口初始隐藏，但托盘启动失败会自动显示主窗口，避免用户找不到界面。

注意：选择「最小化到任务栏/托盘」时程序仍在运行，每日调度会继续；要完全停止请退出（托盘「退出 MoMoLauncher」或把关闭行为设为 `exit` 后关闭窗口）。从托盘退出不依赖关闭行为设置。

### 3.4 单实例与唤醒

- 使用 Windows 命名互斥量 `Local\MoMoLauncher.SingleInstance`；首个实例成为主实例，并在 `127.0.0.1` 的随机端口上启动一个仅用于 IPC 的小型 TCP 服务。
- 主实例把 `{"port":…,"token":…,"pid":…}` 写入程序目录的 `desktop-ipc.json`（token 每次启动随机生成，文件权限随目录）。第二个桌面实例启动时发现互斥量已存在，会读取该文件并向主实例发送 `{"token":…,"action":"show"}`；主实例校验 token 后还原、显示并置前窗口，次实例直接退出。
- 若 IPC 不可用（文件缺失、主实例还在启动等），会重试约 5–6 秒，并尝试按窗口标题 `MoMoLauncher` 调用 Win32 `ShowWindow`/`SetForegroundWindow` 兜底；仍失败则弹出提示框让用户从任务栏/托盘打开，然后退出。
- 单实例只约束**桌面窗口**。`serve` 浏览器模式没有该互斥量，可单独启动；同一份 `config.yaml`/`data/` 不应被两个写配置的进程同时使用，避免端口或配置冲突。

### 3.5 窗口大小与位置记忆

- `desktop-state.json` 保存 `{"width","height","x","y"}`；窗口 `resized`/`moved` 后约 0.45 秒防抖写入，关闭前也会保存。
- 启动时读取并校正：小于最小尺寸会被抬高到 `980×660`；超出屏幕工作区的宽高会被裁剪；位置若离工作区太远（不足以露出 200×120）则重新居中；损坏/缺失的 JSON 回退为默认 `1280×820` 居中。多显示器拔插后坐标不合适会自动回到可见区域。
- WebView2 自身的缓存/存储位于 `data/webview/`，与窗口几何文件分开。

### 3.6 运行数据与日志

安装版（默认 `%LOCALAPPDATA%\Programs\MoMoLauncher`）与源码模式均采用「程序目录旁的数据」：

| 路径（相对程序目录） | 内容 |
| --- | --- |
| `config.yaml` | 普通配置（首次启动不存在时自动创建空白配置） |
| `data/credentials.yaml` | 账号 Cookie/stoken/mid 等敏感凭据（明文 YAML，不要分享） |
| `data/webview/` | WebView2 的用户数据目录 |
| `logs/momolauncher.log` | Web/任务/便笺/桌面日志（`WebApp.log` 写入） |
| `logs/desktop.log` | 后端尚未就绪时的桌面兜底日志 |
| `logs/desktop-error.log` | 桌面窗口启动失败的异常信息 |
| `desktop-state.json` | 窗口大小与位置 |
| `desktop-ipc.json` | 单实例 IPC 的端口/token/pid（仅运行时；正常退出会清理） |
| `ex_m/Release/` | 随安装包分发的 Ex_M（`loader.release.exe` + `config` 等；源码仓库不提交） |

`data/`、`logs/`、`config.yaml`、`desktop-state.json`、`desktop-ipc.json` 都是本机隐私数据；日志可能包含账号名、角色昵称、UID 等，请勿公开分享。首次启动是全新空白配置，不会复制旧 MiyoQian 的数据。

## 4. 桌面设置与 API

「桌面设置」面板位于 Web 控制台左列（`details[data-panel="desktop"]`，容器 `#desktopSettings`），加载 `GET /api/desktop/info`：

- **关闭窗口时**：`#desktopCloseBehavior` 下拉框，选项由 `close_behavior_options` 给出（见 §3.3）；
- **开机自启动**：`#desktopAutostart` 复选框；`autostart_supported=false` 时禁用并提示「安装版可用」；
- **【数据删除】游戏路径**：`#desktopGamePath` 文本框，保存时写入 Ex_M 的 `gamepath` 行；
- **状态与操作**：显示 Ex_M 是否可用、保存/重新读取按钮；`local=false`（非回环访问）时输入禁用并提示仅本机可修改；错误直接显示 API 返回的信息。

顶部「启动【数据删除】」按钮（`#launchGameBtn`）在桌面窗口与浏览器控制台都显示：`exm_available=false` 或 `local=false` 时禁用；点击 `POST /api/desktop/launch-game`，成功后提示「正在启动【数据删除】…」。桌面窗口随后每 1.2 秒轮询 `GET /api/desktop/game-status`（后端用 `tasklist` 检测游戏进程）；检测到游戏已启动后调用桌面壳 JS API `minimize_window()` 自动把窗口最小化到任务栏（不改关闭行为、不停止调度；浏览器模式不轮询/不最小化；最多等待 180 秒）。`loader.release.exe` 清单要求管理员权限：后端先尝试普通 `Popen`，遇到 `WinError 740` 时回退到 `ShellExecuteW("runas")`，由 Windows 弹出 UAC 授权；选择「是」后继续启动，取消时 API 返回 400（提示已在 UAC 中取消或未获授权）。

### 4.1 `GET /api/desktop/info`

读取不要求写权限；本机回环免密。外部监听时仍按 `/api/*` 要求 Web 登录，登录后非回环客户端可读，但 `local=false`；示例：

```json
{
  "local": true,
  "desktop_mode": true,
  "version": "12240",
  "repo": "MoMo-chan-987/MoMoL-r",
  "release_url": "https://github.com/MoMo-chan-987/MoMoL-r/releases",
  "close_behavior": "minimize_to_taskbar",
  "close_behavior_options": [
    {"value": "minimize_to_taskbar", "label": "最小化到任务栏（默认）"},
    {"value": "minimize_to_tray", "label": "最小化到系统托盘"},
    {"value": "exit", "label": "直接退出程序"}
  ],
  "autostart": false,
  "autostart_supported": true,
  "game_path": "E:\\...\\【数据删除】.exe",
  "exm_available": true,
  "exm_loader": "loader.release.exe"
}
```

- `local`：请求客户端地址是否为回环（`127.0.0.0/8`、`::1`、`::ffff:127.x` 等）；非回环为 `false`。
- `desktop_mode`：`MOMOLAUNCHER_DESKTOP=1`（桌面壳）时为 `true`；浏览器/CLI 为 `false`。
- `autostart_supported`：仅 Windows 且 PyInstaller 打包态为 `true`；源码模式恒为 `false`。
- `autostart`：安装版读 HKCU Run 下 `MoMoLauncher` 值，读失败回退配置；源码模式读 `config.desktop.autostart`。
- `game_path`：优先 `config.desktop.game_path`，否则读 Ex_M `config` 的 `gamepath`；都可能为空。
- `exm_available`：解析到 `ex_m/Release/loader.release.exe` 为 `true`；`exm_loader` 固定报告该文件名。
- `close_behavior`：非法值回退 `minimize_to_taskbar`。

### 4.2 `POST /api/desktop/settings`

只允许回环访问（非回环 `403 {"error":"仅允许本机操作"}`）。请求可以只包含要修改的字段（任意子集）：

```json
{"close_behavior": "minimize_to_tray", "autostart": true, "game_path": "E:\\...\\【数据删除】.exe"}
```

- `close_behavior` ∈ `minimize_to_taskbar` / `minimize_to_tray` / `exit`，保存到 `config.desktop.close_behavior`。
- `autostart`：`autostart_supported=false` 且要求开启时返回 `400 {"error":"开机自启仅在安装版中可用"}`。支持时写/删 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下 `MoMoLauncher`，值为 `"<sys.executable>" --autostart`，并保存 `config.desktop.autostart`；关闭时删除该值。
- `game_path`：去掉首尾空白与成对引号后，必须是**存在的 `.exe` 文件**；否则 `400 {"error":"【数据删除】游戏路径无效，请选择 【数据删除】.exe"}`。通过后写入 Ex_M `config` 的 `gamepath=` 行（保留其余行、注释、参数与换行风格），再保存 `config.desktop.game_path`。Ex_M `config` 不存在时返回 400。
- 成功返回 `200 {"ok": true, ...}`，其余字段与 `GET /api/desktop/info` 相同；保存后前端用返回值重渲染并提示。失败使用 `{"error":"..."}` + HTTP 400（鉴权失败仍沿用 `/api/*` 的 401 规则）。

### 4.3 `POST /api/desktop/launch-game`

只允许回环访问（否则 `403`）；请求体 `{}`，成功返回：

```json
{"ok": true, "started": true, "message": "正在启动【数据删除】…"}   // 需要 UAC 时 message 为「正在启动【数据删除】（请在 Windows 管理员授权提示中允许）…」
```

处理顺序：解析 Ex_M Release 目录（§5）→ 检查 `loader.release.exe` 存在 → 读取有效游戏路径（`config.desktop.game_path` 优先，否则 Ex_M 的 `gamepath`）并确认文件存在 → 以独立进程启动 `loader.release.exe`（工作目录 `ex_m/Release`，无参数，`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`，不等待、不捕获输出）。Ex_M 缺失或游戏路径未设置/无效时返回 400 并提示先在「桌面设置」设置；启动失败为 400/500 + `{"error":"..."}`。应用不会等待或控制游戏进程；UAC 取消/授权失败时前端不会开始轮询。

### 4.4 `GET /api/desktop/game-status`

供桌面窗口在点击启动后轮询，只检测进程，不启动/关闭/控制游戏：

```json
{"running": true, "processes": ["GameProcess.exe"]}
```

后端读取 Windows `tasklist /FO CSV /NH`，仅匹配游戏进程映像名（不区分大小写）；无匹配或检测失败返回 `{"running": false, "processes": []}`。`running=true` 时，桌面窗口前端调用 `window.pywebview.api.minimize_window()` → 桌面壳 `DesktopApp.minimize_after_game_start()` → 最小化到任务栏并记录「检测到【数据删除】进程已启动，自动最小化窗口到任务栏」。桌面壳通过 pywebview 的 JS API 暴露 `minimize_window`；浏览器控制台没有该 API，因此不轮询也不最小化。检测轮询最多 180 秒；再次点击启动会重置轮询。

### 4.5 权限与鉴权边界

- 本机回环（桌面窗口、本机浏览器）无需 Web 密码，可直接读取桌面信息、保存桌面设置、启动游戏。
- 监听外网（`web.host` 非回环）时，`/api/*` 仍先要求 Web 会话登录；但即使已登录，`POST /api/desktop/settings` 和 `POST /api/desktop/launch-game` 对非回环客户端也返回 403；`GET /api/desktop/info` 登录后可读，但 `local=false`，前端据此禁用按钮/输入。
- 不要把桌面窗口或回环 Web 控制台通过端口转发、反向代理暴露给不可信网络；也不要在不可信网络使用 `--host 0.0.0.0`。
- `local` 取决于 HTTP 连接的对端地址（`client_address`）；若由本机反向代理接入，代理看到的来源可能是回环地址，不会自动变成 `local=false`。因此安全边界是「不要把回环端口交给不可信代理」，而不是只依赖 `local` 标记。

## 5. Ex_M 集成

Ex_M 是随安装包/Release 附带的第三方【数据删除】启动辅助程序；它不是本项目源码的一部分：

- 源码仓库 **不包含** `ex_m/`（`.gitignore` 已忽略）；开发机需要本地准备 `ex_m/Release/`（至少 `loader.release.exe` 与 `config`）；
- 构建时 `packaging/build_windows.py` 会把本地 `ex_m/Release` 复制到 `dist/MoMoLauncher/ex_m/Release`，Inno Setup 再把它放进安装包；公开 Release 的安装包因此包含 Ex_M；
- Ex_M 未签名，可能触发杀毒软件/SmartScreen 提示；请只从本项目公开 Release 获取，自行评估第三方程序风险。应用不会修改 Ex_M 除 `gamepath` 外的配置，也不自动更新它。

**目录解析顺序**（`core/desktop.py`）：

1. 环境变量 `MOMOLAUNCHER_EXM_DIR`：先试该目录本身，再试其下 `Release`（需含 `loader.release.exe`）；用于开发/测试覆盖；
2. 打包态：`<exe 所在目录>/ex_m/Release`、`<exe 所在目录>/ex_m`；
3. 源码态：项目根 `ex_m/Release`、`ex_m`。

第一个含 `loader.release.exe` 的目录生效；找不到时 `exm_available=false`，启动按钮禁用并在桌面设置里提示。

**`Release/config` 的 `gamepath`**：`key=value` 文本格式。读取取第一条 `gamepath`（去掉引号）；写入时只替换该行（重复行合并为第一条），没有则追加；保留其它行、注释与 CRLF/LF 风格。文件不存在时不会创建，API 返回 400。默认随包配置可能含开发机路径，朋友使用前需要在「桌面设置」改成自己的 `【数据删除】.exe` 路径。

**启动参数**：等价于在 `ex_m/Release` 目录直接运行 `loader.release.exe`（无参数、独立进程）；应用不向它传游戏路径参数，路径由 Ex_M 读取自身 `config` 的 `gamepath` 决定。

## 6. 更新机制（公开 Release，只提示不自动安装）

- 更新源固定为公开仓库 `MoMo-chan-987/MoMoL-r` 的 GitHub Releases：`https://api.github.com/repos/MoMo-chan-987/MoMoL-r/releases/latest`，请求头 `User-Agent: MoMoLauncher-Updater`、`Accept: application/vnd.github+json`，超时 10 秒（连接 5 秒）；不读取 draft/prerelease。
- 版本取 `momolauncher.__version__`（当前 `12240`），采用日期式编号「月日 + 当日修订序号」：`12240`、`12241`…（`tag_name` 为 `v12240`）；`has_update = latest > current`，同时兼容旧式 `vMAJOR.MINOR.PATCH` 语义版本。跨年时为保持单调，可改用 7 位 `YYMMDD + 序号` 写法（例如 `2701010`），解析器已支持 5–7 位纯数字版本。Release 的 `tag_name`/`name` 用来识别版本，`body` 取纯文本前 1500 字符，`assets` 优先选择文件名含 `setup`/`installer`/`安装` 的 `.exe`，否则任一 `.exe`，再否则回落到 `html_url`/Release 页。
- Web 界面（更新面板/顶部徽标/横幅）显示当前版本、最新版本、Release 名称、发布时间、更新说明与「前往下载」；下载/外部链接通过 `window.pywebview.api.open_external`（桌面窗口）或新标签页（浏览器）打开。`GET /api/update/status` 返回 `local`（version/mode/repo）、`status`、`message`、`last_error`、`next_check_at`、`config`（check_on_start/check_interval_hours）与 `check`（has_update/current/latest/release_name/published_at/html_url/release_url/download_url/notes/published 等）；`POST /api/update/check` 执行检查并返回 `{ok:true,...status}`；`POST /api/update/apply` 不再安装，只返回 `manual: true` 与 `release_url`/`download_url`/提示。
- 启动时若 `update.check_on_start=true` 会做一次静默检查，之后按 `check_interval_hours`（默认 6）后台检查；仅记录/展示，不推送、不下载、不自动重启。`update` 配置只保留 `check_on_start` 与 `check_interval_hours`，旧的 `github_mirror`/`ghcr_mirror`/`notify_on_update` 等已移除。
- 命令行：`MoMoLauncher.exe update`（或源码 `uv run python main.py update`）打印当前版本、最新版本与 Release/下载地址；`update --check` 只检查。没有 `--mirror`/`--ghcr-mirror`/`--force` 等旧选项。
- 发现新版本后：先备份 `config.yaml`、`data/` 等；从 Release 下载新安装包，运行安装程序覆盖安装（默认会沿用原安装目录），再启动新版本。旧版本不会自动下载或安装任何文件。
- 检查失败（断网、代理、GitHub 403/429 限流、仓库尚无 Release、接口返回异常）会在界面/CLI 显示中文错误；可稍后重试，或直接打开 `https://github.com/MoMo-chan-987/MoMoL-r/releases` 手动查看。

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
2. 将本地 `ex_m/Release` 复制到 `dist/MoMoLauncher/ex_m/Release`（缺失会报错退出）。
3. 编译 `installer/MoMoLauncher.iss`，生成 `release/MoMoLauncher-Setup-<version>.exe`，并写 `release/SHA256SUMS.txt`（对 `release/*.exe` 逐个计算 SHA-256）。

构建产物：`dist/MoMoLauncher/`（onedir 目录）、`release/MoMoLauncher-Setup-12240.exe`、`release/SHA256SUMS.txt`。`dist/`、`build/`、`release/`、`ex_m/`、`installer/output/` 都被 `.gitignore` 忽略。

### 7.3 Inno Setup 安装包

`installer/MoMoLauncher.iss` 的关键行为：

- 默认目录 `{localappdata}\Programs\MoMoLauncher`（当前用户安装，`PrivilegesRequired=lowest`，无需管理员）；`ArchitecturesAllowed=x64compatible`；`AppId` 固定 GUID，`UsePreviousAppDir=yes`；
- 安装 `dist/MoMoLauncher/*`，并复制 `README.md`、`docs/desktop.md`；许可页为 `LICENSE`，安装前说明为 `packaging/install-info.txt`；中文/英文语言；
- 创建开始菜单快捷方式；桌面快捷方式为可选任务（默认勾选/`checkedonce`）；`AppMutex=Local\MoMoLauncher.SingleInstance` 与桌面单实例互斥量一致；安装结束可选启动程序；
- 卸载时删除 `{app}\data`、`{app}\logs`、`{app}\config.yaml`、`{app}\desktop-state.json`、`{app}\desktop-ipc.json` 与 `{app}\ex_m`（连同程序文件）。**卸载会删除账号、配置、日志与窗口状态；请先备份。**

安装包未签名，首次运行可能被 SmartScreen 拦截：点击「更多信息」→「仍要运行」；不要关闭 Windows Defender 或绕过企业策略。安装包内 Ex_M 同样未签名。

### 7.4 发布流程（当前为手动）

1. 确认版本号一致：`pyproject.toml` 的 `version`、`momolauncher/__init__.py` 的 `__version__`、`installer/MoMoLauncher.iss` 的 `MyAppVersion`/`VersionInfoVersion`、`packaging/version_info.txt` 与 `packaging/install-info.txt`。当前为 `12240`，安装包文件名由 `pyproject.toml` 的 `version` 拼出；
2. 运行测试（§7.1）并清理/确认不提交 `ex_m/`、`config.yaml`、`data/`、`logs/`、`release/` 等；
3. 执行 `uv run python packaging/build_windows.py`，核对 `release/MoMoLauncher-Setup-<version>.exe` 与 `release/SHA256SUMS.txt`；
4. 提交版本改动，创建并推送 tag（例如 `v12240`）；在 GitHub 上创建对应公开 Release，上传安装包与 `SHA256SUMS.txt`，填写更新说明（Release body 的前 1500 字符会显示在应用更新面板）；
5. 应用内更新检查读取 `/releases/latest`；发布后打开「版本更新」面板或运行 `update --check` 验证。旧的 Docker/GHCR/GitHub Actions 部署与自更新不参与本桌面版的发布链路。

## 8. 安全与隐私边界

- **本机工具**：桌面后端只绑定 `127.0.0.1`；桌面写 API（保存设置、启动游戏）只接受回环客户端，非回环请求 403。`serve` 若监听外网必须设置 Web 密码，且桌面写 API 对外网登录用户仍不可用；不要把回环端口转发到公网。
- **无遥测**：本项目不设服务器、不上传账号/日志/设备信息到作者；唯一的外部请求是【数据删除】/【数据删除】官方接口、GitHub Releases 更新检查、Web 端 Geetest（`static.geetest.com`）与用户在浏览器中打开的外部链接。Ex_M 的联网行为由该第三方程序自身决定，请自行评估。
- **本地明文数据**：`config.yaml`、`data/credentials.yaml`、`logs/`、`desktop-state.json` 等都是本地明文/普通文件；请限制 Windows 账户访问、不要把程序目录放在共享位置。发布 issue/日志前脱敏账号名、UID、昵称、Cookie、stoken、device_fp 等。
- **公开仓库与公开 Release**：仓库只包含源码、文档与构建脚本，不包含 `ex_m/`、真实配置/凭证或用户数据；Release 的安装包会附带 Ex_M（第三方未签名）。下载时请核对 `SHA256SUMS.txt`（`certutil -hashfile MoMoLauncher-Setup-12240.exe SHA256` 或 PowerShell `Get-FileHash`）；只从本项目公开 Release 获取。
- **外部链接**：桌面窗口只通过 `open_external` 把 `http(s)` 链接交给系统浏览器；不会在桌面 WebView 中打开任意网页。更新检查只读取公开 Release API，不执行 Release 中的任何脚本。
- **账号风险**：自动化签到、验证码/风控与「启动【数据删除】」涉及第三方程序，使用风险自担；本项目不承诺绕过【数据删除】风控。Ex_M 仅随安装包提供，不从源码仓库获取。

## 9. 与原版 MiyoQian 的差异

| 项目 | MoMoLauncher |
| --- | --- |
| 形态 | 独立桌面版（WebView2 窗口 + 托盘 + 安装包），原项目与旧快捷方式不动 |
| 入口 | 无参数/`desktop`/`--autostart` 进桌面；`serve --open-browser` 保留浏览器控制台；CLI 保留 |
| 数据位置 | 程序目录旁（便携）；首次全新空白，不复制旧项目配置/凭证/日志 |
| 保留游戏 | 国服【数据删除】、【数据删除】、【数据删除】；云游戏：【数据删除】、【数据删除】；BBS 保留【数据删除】、大别野、【数据删除】、【数据删除】、【数据删除】 |
| 移除内容 | 国际服 【数据删除】；【数据删除】、【数据删除】、【数据删除】、【数据删除】；全部推送/QQ/OneBot；旧 Git/GHCR/Docker 自更新与镜像；旧上游 Docker/GitHub Actions 部署不再是本桌面版安装方式 |
| 新增桌面能力 | 关闭行为、托盘、单实例、窗口记忆、开机自启（安装版）、桌面设置、启动【数据删除】（Ex_M）、首页便笺预览（见 daily-note） |
| 更新 | 公开 Release 检查、提示下载页、手动安装；`update` CLI 只读；无自动安装 |
| 验证码 | 自动识别（打码狗/自定义接口）已移除；Web 人工 Geetest 仍保留（便笺 `1034` 与登录 AIGIS；说明见 daily-note） |

## 10. 已知限制

- 仅 Windows 11 x64；依赖系统 Edge WebView2 Runtime（未随包内置固定版本）；安装包与 Ex_M 均未签名，SmartScreen/杀毒软件可能提示。
- 桌面单实例只约束桌面入口；`serve` 浏览器模式可另开，但共享同一目录数据时不要同时修改配置/账号。端口被占用时浏览器模式会顺延；桌面模式使用随机回环端口。
- 托盘依赖 Windows 通知区域；图标可能被折叠到溢出面板。托盘创建失败时只记录日志；`--autostart` 下会退化显示主窗口。
- `gamepath` 以 Ex_M 读取的值为准；路径必须是本机存在的 `.exe`。修改只在保存时写入 Ex_M `config`；不校验该 exe 是否真是【数据删除】、不保证与 Ex_M 版本兼容。
- Ex_M 是第三方程序：源码仓库不含、行为/更新/兼容性不由本项目保证；缺失或被删除时启动按钮禁用。
- 更新检查依赖 GitHub API 可达与仓库已有公开 Release；不检查 prerelease/draft，不自动下载；网络/API 失败只提示。
- 仅提供「当前版本/最新版本」的 Release 级提示，不做增量更新、签名校验或自动回滚；覆盖安装前请自行备份数据。
- 首次启动/卸载的行为与数据位置见 §3.6、§7.3。`desktop-state.json` 只保存窗口几何，可删除以重置窗口位置；`config.yaml`/`data/` 保存账号与设置，不要随意删除。

## 11. 排错

| 现象 | 排查 |
| --- | --- |
| SmartScreen 提示「Windows 已保护你的电脑」 | 安装包未签名；点「更多信息」→「仍要运行」。核实来自本项目公开 Release 与 `SHA256SUMS.txt`；不要关闭系统防护 |
| 双击没窗口、只有托盘图标（或什么都没有） | 检查任务栏/通知区域溢出面板；托盘菜单「打开主界面」。`--autostart` 启动会隐藏到托盘；托盘失败会显示窗口。查看 `logs/desktop.log`、`logs/desktop-error.log` |
| 提示缺少 WebView2 / 窗口白屏 | Win11 通常自带 Edge WebView2 Runtime；缺失或损坏时安装 Microsoft Edge WebView2 Runtime 后重启。查看 `logs/desktop-error.log` |
| 再次双击启动没反应/旧窗口不出现 | 桌面版是单实例：第二次启动应唤醒已有窗口；在任务栏/托盘找。若仍不行，先退出旧实例（托盘「退出 MoMoLauncher」或任务管理器），再启动；`desktop-ipc.json` 是运行时文件，勿手工伪造 token |
| 端口被占用 | 桌面模式每次取随机空闲回环端口，通常不会冲突；浏览器 `serve` 会从 `web.port`（默认 5890）向后尝试并打印实际地址。不要同时启动两个会写同一份配置的进程 |
| 浏览器控制台访问 `http://127.0.0.1:5890` 无响应 | 看终端日志/启动横幅中的实际端口；确认程序未退出；`serve` 未被其它程序占用端口 |
| 外网打开控制台却点不了桌面设置/启动【数据删除】 | 桌面写 API 仅允许回环；登录后 `GET /api/desktop/info` 会显示 `local=false`。请在桌面窗口或本机浏览器操作，或不要通过反向代理暴露 |
| 启动【数据删除】按钮灰色或提示 Ex_M 未找到 | 安装版应带 `ex_m/Release`；检查安装目录是否被杀软隔离/删除。源码模式把 `ex_m/Release/loader.release.exe` 放到项目根（或用 `MOMOLAUNCHER_EXM_DIR` 指向包含它的目录/其上级） |
| 启动【数据删除】报「路径无效或未设置」 | 在「桌面设置」填入存在的 `【数据删除】.exe` 完整路径并保存；确认 Ex_M `Release/config` 存在且可写；支持带引号的复制路径（保存时会去掉成对引号） |
| 点击启动后没有反应 / 提示需要管理员授权 | Ex_M 的 loader 要求管理员权限；请在 Windows 弹出的 UAC 提示中选择「是」。取消后界面会提示已取消或未获授权，可再次点击重试；不要用「以管理员身份运行整个 MoMoLauncher」来绕过，程序自身不需要管理员权限 |
| 杀毒软件报毒/隔离 | PyInstaller 单文件与未签名 Ex_M 可能误报；只从公开 Release 下载并核对 SHA256。不要把安全软件完全关闭；确认为误报后再恢复到信任区 |
| 检查更新失败 | 确认能访问 GitHub API；网络/代理超时、GitHub 403/429 限流、尚未发布 Release 都有中文提示；稍后重试或直接打开 Releases 页面。`update --check` 同样只读 |
| 卸载后配置/账号没了 | 设计如此：卸载会删除程序目录下 `config.yaml`、`data/`、`logs/`、`desktop-state.json`、`desktop-ipc.json`、`ex_m/`；卸载前先把需要保留的文件抄出 |
| 想迁移到另一台电脑 | 退出程序后整体复制安装目录的程序文件与数据（`config.yaml`、`data/`、`logs/` 等）；注意账号凭据是明文且与新机器路径有关（【数据删除】路径需在「桌面设置」重设） |
| 源码模式无法启动桌面窗口 | 需要 `uv sync` 安装 `pywebview`/`pystray`；仅 Windows 可用 WebView2 后端。源码模式的 `autostart_supported=false`，开机自启仅在安装版可用 |

## 12. 维护参考

> 以下源码与测试链接是仓库内路径；安装包只附带 `README.md` 与本文（`docs/desktop.md`），完整源码、测试与 `docs/daily-note.md` 请在 GitHub 仓库查看。

- 源码：[`../main.py`](../main.py)、[`../momolauncher/desktop/app.py`](../momolauncher/desktop/app.py)、[`../momolauncher/desktop/single_instance.py`](../momolauncher/desktop/single_instance.py)、[`../momolauncher/core/desktop.py`](../momolauncher/core/desktop.py)、[`../momolauncher/core/updater.py`](../momolauncher/core/updater.py)
- 构建与安装：[`../packaging/build_windows.py`](../packaging/build_windows.py)、[`../packaging/version_info.txt`](../packaging/version_info.txt)、[`../packaging/install-info.txt`](../packaging/install-info.txt)、[`../installer/MoMoLauncher.iss`](../installer/MoMoLauncher.iss)
- 配置与入口：[`../config.example.yaml`](../config.example.yaml)、[`../pyproject.toml`](../pyproject.toml)、[`../.gitignore`](../.gitignore)
- 测试：[`../tests/test_desktop_shell.py`](../tests/test_desktop_shell.py)（窗口几何、IPC、JS API、入口分发）、[`../tests/test_desktop_backend.py`](../tests/test_desktop_backend.py)（桌面 API、回环限制、Ex_M/gamepath、自启、更新接口）、[`../tests/test_updater_release.py`](../tests/test_updater_release.py)（Release 解析/引导）、[`../tests/test_launcher.py`](../tests/test_launcher.py)（`web_console_url`、`--open-browser`、启动器）、[`../tests/test_pruning.py`](../tests/test_pruning.py)（功能裁剪/旧配置兼容）；`tests/` 下其余便笺/预览用例。实际数量和通过情况以 `uv run python -m unittest discover -s tests` 输出为准
- 便笺协议与 `1034` 人工验证：[daily-note.md](https://github.com/MoMo-chan-987/MoMoL-r/blob/main/docs/daily-note.md)；许可与免责声明：[README.md](../README.md)
