# 启动后端与云控策略（Ex_M / GFU）

MoMoLauncher 默认使用随包 Ex_M 启动游戏；随包还携带自包含 GFU 备用启动器。用户可在
「设置 → 启动与游戏」选择后端；维护者可通过 GitHub 上的签名策略在应急时强制切换到
GFU，并在新版 Ex_M 发布后只让已更新的客户端切回 Ex_M。

云控只切换已经随包携带的两个启动后端，不会下载或执行远程程序，也不会改动账号、
签到、便笺或兑换逻辑。

## 1. 状态与优先级

| 输入 | 说明 |
| --- | --- |
| 本地偏好 | `config.yaml` 的 `desktop.launch_backend`：`exh`（默认）或 `gfu` |
| GFU FPS | `desktop.gfu_fps`，1–1000，默认 120；独立于 Ex_M 的 `fpsvalue` |
| 最近有效策略 | `data/launch-policy-state.json` 的 last-known-good；不是配置项 |
| 客户端版本 | `momolauncher.__version__` |
| 手动例外 | 当前云控 revision 内用户可在设置页「云控状态」选择“仍使用 Ex_M（我已知晓风险）”；保存在策略状态文件；启动通知弹窗不再提供例外按钮 |

解析顺序：

1. 校验策略签名、格式、key id 与 revision；无效或过旧策略不应用，保留上次有效策略。
2. 在规则表中按顺序查找第一条 `match` 命中的规则：
   - `force_gfu`：默认有效后端 = GFU。若本地偏好为 Ex_M 且用户在当前 revision 选择手动例外，
     有效后端 = Ex_M（持续显示风险横幅）。
   - `restore_exm`：撤销强制，有效后端 = 本地偏好（默认 Ex_M；手动选 GFU 的用户保持 GFU）。
3. 无匹配规则或无策略：使用本地偏好。
4. 例外仅对当前 revision 生效；新 revision 或恢复后清除。新 revision 即使仍是
   `force_gfu`，也会清除上一轮的手动例外。
5. 强制状态只影响下一次启动；不会打断正在运行的游戏。

### 通知去重

通知键是 `(revision, rule.id)`，不是单独 revision。恢复命令会在同一个 revision 中同时
放入 `restore_exm`（新版）与旧的 `force_gfu`（旧版）规则；旧版客户端看到 GFU 规则，
升级到新版后匹配到 `restore_exm` 规则。

恢复通知只发给**确实经历过强制**的客户端：策略状态文件保存 `forced_since_restore`，
命中 `force_gfu` 时置为 true，恢复通知确认后清为 false。全新安装、或此前未经历降级
而直接升级到恢复策略的客户端不会看到「插件已恢复兼容」；未来真实的
`force_gfu` → 恢复流程仍会正常提示一次。该判定只影响是否弹恢复通知，不改变规则匹配、
有效后端或强制路由。

## 2. 策略文件与签名

固定地址：

```text
https://raw.githubusercontent.com/MoMo-chan-987/MoMoL-r/control/launch-policy.json
```

文件是签名信封，`payload` 为规范化 UTF-8 JSON 的 base64url（无 padding）：

```json
{
  "format": "momo-launch-policy",
  "schema": 1,
  "key_id": "momo-launch-policy-2026-1",
  "payload": "<base64url>",
  "signature": "<base64url 64 字节 Ed25519 签名>"
}
```

payload 示例：

```json
{
  "schema": 1,
  "revision": 3,
  "issued_at": "2026-12-25T20:00:00Z",
  "rules": [
    {
      "id": "restore-12260-1",
      "match": { "min_app_version": "12260" },
      "action": "restore_exm",
      "reason": "新版 Ex_M 已适配",
      "notice": "新版 Ex_M 已适配当前游戏，已切回 Ex_M。"
    },
    {
      "id": "force-2",
      "match": {},
      "action": "force_gfu",
      "reason": "Ex_M 与当前游戏版本存在兼容风险",
      "notice": "Ex_M与当前游戏版本存在兼容问题，已临时切换到备用启动器GFU。"
    }
  ]
}
```

约束：

- 只签 `payload` 的原始字节；客户端先验签再解析 payload。
- `action` 仅允许 `force_gfu` / `restore_exm`；`restore_exm` 必须带 `min_app_version`。客户端同时接受历史别名 `restore_exh`（12252 已发布策略使用），新发布统一写 `restore_exm`。
- `match` 只支持 `min_app_version` / `max_app_version`（闭区间，可省略）；`match: {}` 表示所有版本。
- 规则按顺序第一条匹配；`id` 唯一；`reason` / `notice` 最长 300 字符，展示时转义。
- payload 最多 64 KiB、最多 32 条规则；无自动过期字段；revision 必须严格递增。
- 客户端内置公钥与 `key_id`；私钥只在 GitHub Actions Secrets 与离线备份中。

## 3. 客户端行为

- 启动时异步检查策略（若尚无有效缓存，启动路由最多等待初始检查约 3 秒）；之后每 30 分钟；
  设置页可“立即检查策略”。
- 离线/获取失败：保留上次有效策略并显示 `stale`；从未取得过策略时显示 `never` 并使用本地偏好。
- `force_gfu` 通知：启动时插件降级提醒（琥珀色标题） + 顶部持久横幅 + 设置页状态；同一 `(revision, rule.id)`
  只弹一次。通知弹窗仅保留“知道了”，不提供手动例外按钮；设置页「云控状态」仍可选择
  “仍使用 Ex_M（我已知晓风险）”保留当前 revision 的手动例外，新 revision 或恢复后清除。
- `restore_exm` 通知：已更新到满足 `min_app_version` 且本地 `forced_since_restore=true`
  （确实经历过强制）的客户端收到一次插件已恢复兼容提示（琥珀色标题），确认后清除标记；
  默认用户下一次启动使用 Ex_M，手动选 GFU 的用户仍使用 GFU（提示中说明）。未经历强制的
  新装或升级客户端不弹恢复通知，设置页仍显示恢复规则与有效后端。
- 旧状态没有 `forced_since_restore` 字段时默认 false；若缓存中最后有效策略仍命中
  `force_gfu`，加载时会补记 true，之后收到恢复策略仍会正常提示。
- GFU 模式下 `ndither` / `hideuid` 控件禁用并标注“仅 Ex_M 支持”，Ex_M 的 `Release/config`
  原值不变；GFU 使用独立 `desktop.gfu_fps`。
- GFU 不可用或启动失败（UAC 取消、文件缺失等）时显示明确错误，由用户选择“重试”或
  “仍用 Ex_M”；不自动静默回退。

## 4. GFU 随包后端

- 上游：`34736384/genshin-fps-unlock` v3.6.1，MIT License。
- 随包使用 `unlockfps_nc.self-contained.zip` 的自包含版本（不要求机器预装 .NET 8）；
  解压到 `gfu/`，固定入口 `unlockfps_nc.exe`，并以构建脚本校验入口 SHA-256。自包含入口为未签名构建；随包的 Microsoft 运行时 DLL 带有效签名。来源、ZIP 与入口 SHA-256 记录在 `gfu/PROVENANCE.txt`。
- 不把本地开发机的 `fps_config.json` 放进安装包；每次启动前由 MoMoLauncher 原子写入
  `gfu/fps_config.json`：`GamePath`、`AutoStart=true`、`FPSTarget=desktop.gfu_fps`；
  保留其它字段；`LastVersionNotify` 设为远期值以抑制上游的更新弹窗。
- 点击启动：MoMoLauncher 写 GFU 配置后以独立进程启动 `gfu/unlockfps_nc.exe`；Windows
  UAC 提示与 Ex_M 相同（通过 `ShellExecuteW("runas")` 处理 WinError 740）；GFU 的
  `AutoStart` 会自行启动游戏，随后沿用当前 game-status 轮询，并按 `desktop.post_launch_behavior` 设置处理窗口。
- GFU 启动后保持运行（上游 `AutoClose=false`）；不自动修改用户 `D:\Softwares` 下的本地
  GFU 目录。
- 随包附带 `gfu/LICENSE`（MIT）与 `gfu/PROVENANCE.txt`（来源、版本、SHA-256）；README
  不增加第三方字体/许可章节。

## 5. GitHub 控制分支与发布 workflow

- 分支 `control` 长期存在，唯一需要维护的文件是 `launch-policy.json`；初始策略
  `revision=1`、`rules=[]`，必须用生产私钥签名。
- 分支保护：禁止删除、禁止 force push；允许发布 workflow 写入（给 GitHub Actions
  配置 ruleset bypass；若仓库策略不允许，可用最小权限 fine-grained PAT secret
  `CONTROL_PUBLISH_TOKEN` 推送）。
- 工作流 `.github/workflows/publish-control.yml`：`workflow_dispatch` 输入
  `operation`（`force_gfu` / `restore_exm`）、`reason`、`notice`、`release_version`；
  读取当前策略、验证、revision+1、签名、提交到 `control` 分支。签名私钥来自
  `CONTROL_SIGNING_KEY` secret，不打印。
- 本地生成初始策略时使用同一脚本：

```text
POLICY_OPERATION=bootstrap_normal CONTROL_SIGNING_KEY=<secret> \
  .venv/Scripts/python.exe scripts/control/publish_policy.py \
  --output <path>/launch-policy.json
```

## 6. 云控发布步骤

### 6.1 一次性初始化

1. 离线生成 Ed25519 密钥对；公钥写入客户端常量，私钥备份并存入 GitHub Actions
   secret `CONTROL_SIGNING_KEY`（不要提交私钥）。
2. 创建 `control` 分支并放入签名后的初始 `launch-policy.json`（revision 1、rules []）。
3. 配置分支保护与 workflow 写入权限；确认 Actions 页面可运行 `Publish launch policy`。
4. 发布包含 GFU + 云控的新版本（能力基线为 12252；当前 12260 已包含）。旧于基线的
   客户端不包含云控客户端，不能接收云控，也没有 GFU。

### 6.2 应急强制 GFU（force_gfu）

1. GitHub → Actions → **Publish launch policy** → Run workflow：
   - `operation` = `force_gfu`
   - `reason` = 例：`Ex_M 与当前游戏版本存在兼容风险`
   - `notice` = 选填；留空使用默认“Ex_M与当前游戏版本存在兼容问题，已临时切换到备用启动器GFU。”
2. 等待 workflow 成功；记录输出中的新 `revision` 和 commit SHA。
3. 打开 raw 策略 URL 确认 revision 增加、规则只有一条 `force_gfu`、签名存在；不要手改文件。
4. 客户端在下次启动或最多 30 分钟后检查到策略（也可在设置页点“立即检查策略”）。
   用户收到“插件降级提醒”模态弹窗 + 顶部横幅，下一次启动默认 GFU；设置页仍可选择“仍使用 Ex_M（我已知晓风险）”。
5. 需要回滚时再次运行 `force_gfu` 产生更高 revision（客户端拒绝低 revision），不要改 raw 文件。

### 6.3 发布新版兼容 Ex_M

1. 更新 `ex_m/Release` 为兼容 Ex_M，按正常流程完成新版本构建、测试、SHA-256 校验，并发布新的
   公开 Release（含安装包与 `SHA256SUMS.txt`）；**先发布 Release，再发恢复云控**。
2. 旧版客户端继续匹配旧 `force_gfu` 规则，不会因 Release 发布而自动回 Ex_M。

### 6.4 恢复 Ex_M（restore_exm）

1. GitHub → Actions → **Publish launch policy** → Run workflow：
   - `operation` = `restore_exm`
   - `release_version` = 刚发布的新版本号（如 `12260`，必须与 Release tag `v<version>` 一致）
   - `reason` = 例：`新版 Ex_M 已适配`
   - `notice` = 选填；留空使用默认“已切回 Ex_M”
2. workflow 先通过 GitHub API 验证该版本 Release 已公开且含
   `MoMoLauncher-Setup-<version>.exe` 与 `SHA256SUMS.txt`；不满足则失败、不写入策略。
3. 成功后策略第一条是 `restore_exm`（`min_app_version=<release_version>`），
   其后保留旧 `force_gfu` 规则：
   - 更新到 `>= release_version` 的默认用户：收到“已切回 Ex_M”提示，下一次启动 Ex_M；
   - 已更新但手动选 GFU 的用户：保持 GFU，只提示 Ex_M 已兼容；
   - 未更新到新版的客户端：继续匹配 GFU 规则，保持 GFU；
   - 上一轮手动例外按新 revision 清除。
4. 验证设置页/云控状态显示的 revision 与规则；等待 raw 传播与客户端轮询；必要时手动检查。

### 6.5 版本发布与回滚注意

- 云控不改变应用版本、不触发应用更新；云控变化只改变下一次启动后端。
- 新版 Release 若自身有问题：重新运行 `force_gfu`（新 revision，会覆盖所有已受控版本，包括新版），
  待补丁版发布后再运行 `restore_exm`。
- 策略不自动过期；离线继续使用上次有效策略；恢复必须由维护者发布新 revision。
- 私钥丢失/泄露：使用离线备份或发布新公钥的新客户端版本完成轮换；旧客户端只认旧公钥。
- 当前最新版本为 12260；首个随包 GFU + 云控的能力基线版本为 12252。
