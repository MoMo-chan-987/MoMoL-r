const gameOptions = [
  ["genshin", "原神"],
  ["zzz", "绝区零"],
  ["planet", "星布谷地"],
];

const cloudGameOptions = [
  ["genshin", "云原神", false, ""],
  ["zzz", "云绝区零", false, ""],
];

const bbsForumOptions = [
  ["5", "大别野"],
  ["2", "原神"],
  ["8", "绝区零"],
  ["9", "崩坏：因缘精灵"],
  ["10", "星布谷地"],
];
const defaultBbsForums = ["5", "2"];

// 任务配置里的三个模块，用按钮 + 弹窗配置
const taskModules = [
  ["game", "游戏社区签到"],
  ["cloud", "云游戏签到"],
  ["bbs", "米游币任务"],
];
let config = null;
let toastTimer = null;
let autoSaveTimer = null;
let isSavingConfig = false;
let lastLoginStatus = "";
let activeLoginIndex = null;
let localLoginPanel = null;
let loginCountdownTimer = null;
let loginErrorCollapseTimer = null;
let editingAccountIndex = null;
let expandedCloudAccounts = new Set();
let taskModalKind = null;     // 当前在弹窗里配置的任务（game / cloud / bbs）
let taskModalEl = null;
let logsPinnedToBottom = true;
let activeView = "home";
let lastStatus = null;
const ACCOUNTS_VISIBLE = 3;      // 账号栏最多同时露出几个账号，其余在列表里滚动
const PANEL_STATE_KEY = "momolauncher.panels";
const GITHUB_REPO_URL = "https://github.com/MoMo-chan-987/MoMoL-r";
const GITHUB_RELEASE_URL = "https://github.com/MoMo-chan-987/MoMoL-r/releases";
const LOG_PANEL_GAP = 16;        // 日志栏贴着窗口底部时留的边距（与桌面端 .shell 上下边距对齐）
const LOG_PANEL_TOP = 16;        // 同 CSS 里 .side-column 的 sticky top
let logFitQueued = false;
const DEFAULT_AVATAR = "/assets/momo-avatar.png";
let accountAvatars = {};         // 账号 UID -> 米游社头像地址，取到才有
const avatarRequested = new Set(); // 已经问过后端的 UID，一次打开页面只问一次
let deviceInfo = null;           // GET /api/device 的结果，没取到是 null
let deviceError = "";            // 读取设备信息失败的原因
let deviceBusy = "";             // 正在进行的操作（fp / import / reset），空表示空闲
let deviceImportDraft = "";      // 导入框里还没提交的文字，面板重绘时保留
let updateState = null;          // GET /api/update/status 的结果
let updateError = "";            // 读取或检查更新失败的原因
let updateBusy = "";             // 正在进行的操作（check / auto-check / install），空表示空闲
let updateStatusPollTimer = 0;   // 后端后台检查中时的轻量轮询
let updateStartupWaitTimer = 0;  // 等待后台线程完成首次检查（页面不重复打 GitHub）
let updatePageChecked = false;
let updateInstallPollTimer = 0;  // 安装版一键更新状态轮询（与后台检查轮询互不复用）
let updateInstallPollInFlight = false;
let updateInstallPollFailures = 0;
let updateInstallExitPending = false; // 应用退出安装导致轮询失败：保持“正在安装并重启…”，不报错误
let updateInstallStarting = false;    // /api/update/install 请求尚未返回：先不允许取消
let updateInstallCancelPending = false; // 正在提交取消下载请求
let updateInstallRequestEpoch = 0;    // 丢弃取消前后已经过期的轮询响应
const UPDATE_BANNER_DISMISS_KEY = "momolauncher.dismissed_update_release_v1";
const UPDATE_INTERVAL_OPTIONS = [1, 3, 6, 12, 24];
let desktopInfo = null;          // GET /api/desktop/info 的结果
let desktopLoading = false;
let desktopLoadError = "";
let desktopSaving = false;
let desktopSaveMessage = { tone: "", text: "" };
let desktopDraft = null;         // 保存失败时保留用户输入，避免输入框被旧值冲掉
let unsavedSettingsDialogPromise = null;
let unsavedSettingsDialogResolve = null;
let unsavedSettingsReturnFocus = null;
let launchingGame = false;
let gameStartPollTimer = 0;
let gameStartPollSeq = 0;
let launchFeedbackTimer = 0;
let launchFeedbackSeq = 0;
let launchFeedbackLines = [];
let launchFeedbackReturnFocus = null;
let launchFeedbackGameStarted = false;
const GAME_START_POLL_INTERVAL = 1200;
const GAME_START_POLL_TIMEOUT = 180000;
const LAUNCH_FEEDBACK_POLL_INTERVAL = 500;
const LAUNCH_FEEDBACK_POLL_TIMEOUT = 20000;
let desktopInfoSeq = 0;
let dailyTasksState = null;      // GET /api/status 的 daily_tasks
let dailyTasksSignature = "";    // 避免 3 秒轮询无变化时反复重建 DOM
let taskVerificationHandling = false; // 正在处理 task_verification（防重复弹窗）
let taskVerificationSkippedId = "";   // 本次已取消/失败/完成的 id，后端清掉 pending 前不再弹


const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error || "请求失败");
    error.status = response.status;
    error.code = data.code || "";
    error.aigis = data.aigis;
    error.data = data;
    throw error;
  }
  return data;
}

function momoEmit(name, detail) {
  try {
    if (typeof document !== "undefined" && typeof CustomEvent === "function") {
      document.dispatchEvent(new CustomEvent(name, { detail }));
    }
  } catch {
    // 事件只是新壳层的刷新信号，失败不影响原有逻辑
  }
}

function showToast(message) {
  const toast = $("toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), Math.min(15000, Math.max(2600, String(message).length * 90)));
}

async function loadConfig({ checkUpdate = false } = {}) {
  config = await api("/api/config");
  config.accounts = (config.accounts || []).map((account) => ({
    ...account,
    _draft: false,
  }));
  shopMetaCache.clear();
  renderConfig();
  loadAllPlanAddresses();
  loadDevice();
  loadDesktopInfo();
  if (checkUpdate) {
    updatePageChecked = true;
    checkForUpdate({ silent: true });
  } else {
    loadUpdateStatus({ triggerAutoCheck: true });
  }
  momoEmit("momo:config", config);
}

function renderConfig() {
  $("scheduleEnable").checked = Boolean(config.schedule?.enable ?? true);
  $("scheduleTime").value = config.schedule?.time || "09:00";
  $("scheduleJitter").value = config.schedule?.jitter_minutes ?? 45;
  $("runOnStart").checked = Boolean(config.schedule?.run_on_start ?? false);

  // 任务开关都在「任务配置」的弹窗里，这里刷新按钮和（如果开着的）弹窗内容
  renderTaskButtons();
  renderGames();
  renderCloudGames();
  renderBbsForums();
  updateTaskDependencyState();
  renderTaskModalBody();
  renderAccounts();
  renderShopConfig();
  renderDailyTasks();
}

function renderGames() {
  const host = $("gameChips");
  if (!host) return;
  const enabled = new Set(config.games?.enabled || []);
  host.innerHTML = gameOptions
    .map(
      ([key, label]) => `
        <label class="choice-toggle">
          <input type="checkbox" data-game="${key}" ${enabled.has(key) ? "checked" : ""} />
          <span>${label}</span>
        </label>
      `,
    )
    .join("");
  updateTaskDependencyState();
}

function renderCloudGames() {
  const host = $("cloudGameChips");
  if (!host) return;
  const enabled = new Set(config.cloud_games?.enabled || []);
  host.innerHTML = cloudGameOptions
    .map(([key, label, disabled, reason]) => {
      const title = reason ? ` title="${escapeAttr(reason)}"` : "";
      return `
        <label class="choice-toggle ${disabled ? "is-disabled" : ""}"${title}>
          <input type="checkbox" data-cloud-game="${key}" ${enabled.has(key) ? "checked" : ""} ${disabled ? 'data-cloud-game-disabled="1" disabled' : ""} />
          <span>${label}</span>
        </label>
      `;
    })
    .join("");
  updateTaskDependencyState();
}

function renderBbsForums() {
  const host = $("bbsForumChips");
  if (!host) return;
  const enabled = new Set(
      (config.bbs?.forums || defaultBbsForums).map((id) => String(id)),
  );
  host.innerHTML = bbsForumOptions
      .map(
          ([key, label]) => `
        <label class="choice-toggle">
          <input type="checkbox" data-bbs-forum="${key}" ${enabled.has(key) ? "checked" : ""} />
          <span>${label}</span>
        </label>
      `,
      )
      .join("");
  updateTaskDependencyState();
}

// 任务开关只在弹窗里存在；关掉对应开关时把下面的选项置灰
function updateTaskDependencyState() {
  const gameToggle = $("gameCheckin");
  const cloudToggle = $("cloudGameCheckin");
  const bbsToggle = $("bbsTasks");

  if (gameToggle) {
    setTaskGroupDisabled("gameTaskGroup", "[data-game]", !gameToggle.checked);
  }
  if (cloudToggle) {
    setTaskGroupDisabled(
      "cloudGameTaskGroup",
      "[data-cloud-game]:not([data-cloud-game-disabled])",
      !cloudToggle.checked,
    );
  }
  if (bbsToggle) {
    const smart = $("bbsSmartMode");
    smart.disabled = !bbsToggle.checked;
    setTaskGroupDisabled(
      "bbsTaskChoices",
      "input",
      !bbsToggle.checked || smart.checked,
    );
    $("bbsTaskChoices").classList.toggle("is-smart", smart.checked);
    $("bbsModeNote").textContent = smart.checked
      ? "按每个国服账号的进度执行未完成的任务，可在上方选择版块。"
      : "按手动勾选的选项执行米游币任务。";
    // 看帖 / 点赞 / 分享也要用版块列表，所以只要米游币任务开着就显示
    $("bbsForumChips")?.classList.toggle("is-hidden", !bbsToggle.checked);
    setTaskGroupDisabled("bbsForumChips", "[data-bbs-forum]", !bbsToggle.checked);
    const state = taskModalEl?.querySelector("[data-task-modal-state]");
    if (state) {
      const count = $("bbsForumChips").querySelectorAll("input:checked").length;
      state.textContent = bbsToggle.checked ? bbsStateText(smart.checked, count) : "已关闭";
    }
  }
}

function setTaskGroupDisabled(groupId, selector, disabled) {
  const group = $(groupId);
  if (!group) return;
  group.classList.toggle("is-disabled", disabled);
  group.querySelectorAll(selector).forEach((input) => {
    input.disabled = disabled;
  });
}

function taskModuleLabel(kind) {
  const item = taskModules.find(([key]) => key === kind);
  return item ? item[1] : kind;
}

function taskModuleEnabled(kind) {
  if (kind === "game") return Boolean(config.features?.game_checkin ?? true);
  if (kind === "cloud") {
    return Boolean(config.features?.cloud_game_checkin ?? false);
  }
  return Boolean(config.features?.bbs_tasks ?? false);
}

function taskModuleStateText(kind) {
  if (!taskModuleEnabled(kind)) return "已关闭";
  if (kind === "game") {
    return `已启用 · ${(config.games?.enabled || []).length} 个游戏`;
  }
  if (kind === "cloud") {
    return `已启用 · ${(config.cloud_games?.enabled || []).length} 个云游戏`;
  }
  const forums = (config.bbs?.forums || defaultBbsForums).length;
  return bbsStateText(config.bbs?.smart_mode !== false, forums);
}

function bbsStateText(smart, count) {
  return `${smart ? "智能模式" : "手动模式"} · ${count} 个版块`;
}

function renderTaskButtons() {
  const host = $("taskButtons");
  if (!host) return;
  host.innerHTML = taskModules
    .map(([kind, label]) => {
      const classes = ["choice-button"];
      if (taskModuleEnabled(kind)) classes.push("is-on");
      return `
        <button class="${classes.join(" ")}" type="button" data-open-task="${kind}" title="配置${escapeAttr(label)}">
          <span class="choice-button-name">${escapeHtml(label)}</span>
          <span class="choice-button-state">${taskModuleStateText(kind)}</span>
        </button>
      `;
    })
    .join("");
  host.querySelectorAll("[data-open-task]").forEach((button) => {
    button.addEventListener("click", () => openTaskModal(button.dataset.openTask));
  });
}

// 只有点遮罩本身才关：在输入框里按下、拖到遮罩上松手也会触发 click，那样会丢掉已填的内容
function closeOnBackdropClick(overlay, close) {
  let pressedOnBackdrop = false;
  overlay.addEventListener("mousedown", (event) => {
    pressedOnBackdrop = event.target === overlay;
  });
  overlay.addEventListener("click", (event) => {
    if (pressedOnBackdrop && event.target === overlay) close();
  });
}

// ---------------------------------------------------------------------------
// 任务配置弹窗：游戏社区签到 / 云游戏签到 / 米游币任务
// ---------------------------------------------------------------------------
function openTaskModal(kind) {
  if (!kind) return;
  if (taskModalEl) closeTaskModal();
  taskModalKind = kind;
  const label = taskModuleLabel(kind);
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.innerHTML = `
    <div class="modal-card choice-dialog task-modal-dialog" data-task-kind="${escapeAttr(kind)}" role="dialog" aria-modal="true" aria-labelledby="taskModalTitle">
      <div class="modal-head">
        <div>
          <strong id="taskModalTitle">${escapeHtml(label)}</strong>
          <p data-task-modal-state>${taskModuleStateText(kind)}</p>
        </div>
        <button class="ghost icon-only" type="button" data-task-modal-close title="关闭">
          <svg><use href="#i-x"></use></svg>
        </button>
      </div>
      <div class="choice-modal-body" data-task-modal-body></div>
      <div class="modal-actions">
        <button class="ghost" type="button" data-task-modal-close>取消</button>
        <button class="primary" type="button" data-task-modal-save>
          <svg><use href="#i-save"></use></svg>
          <span>保存</span>
        </button>
      </div>
    </div>
  `;
  const toast = document.querySelector(".toast");
  document.body.insertBefore(overlay, toast || null);
  taskModalEl = overlay;
  closeOnBackdropClick(overlay, closeTaskModal);
  overlay.querySelectorAll("[data-task-modal-close]").forEach((button) => {
    button.addEventListener("click", () => closeTaskModal());
  });
  overlay.querySelector("[data-task-modal-save]").addEventListener("click", () => {
    saveTaskModal().catch((error) => showToast(error.message));
  });
  // 开关一动，下面的选项立刻跟着置灰 / 显示
  overlay.addEventListener("change", () => updateTaskDependencyState());
  document.addEventListener("keydown", taskModalKeydown);
  renderTaskModalBody();
}

function taskModalKeydown(event) {
  if (event.key === "Escape") closeTaskModal();
}

function closeTaskModal() {
  if (!taskModalEl) return;
  document.removeEventListener("keydown", taskModalKeydown);
  taskModalEl.remove();
  taskModalEl = null;
  taskModalKind = null;
}

function renderTaskModalBody() {
  if (!taskModalKind || !taskModalEl) return;
  const kind = taskModalKind;
  const body = taskModalEl.querySelector("[data-task-modal-body]");
  if (!body) return;
  const state = taskModalEl.querySelector("[data-task-modal-state]");
  if (state) state.textContent = taskModuleStateText(kind);

  if (kind === "game") {
    body.innerHTML = `
      <label class="check-row">
        <input id="gameCheckin" type="checkbox" ${taskModuleEnabled("game") ? "checked" : ""} />
        <span>启用游戏社区签到</span>
      </label>
      <div class="task-group" id="gameTaskGroup">
        <div class="choice-toggles cols-3" id="gameChips"></div>
      </div>
      <p class="task-note">勾选需要执行游戏社区签到的游戏；未勾选的游戏会自动跳过。</p>
    `;
    renderGames();
    return;
  }
  if (kind === "cloud") {
    body.innerHTML = `
      <label class="check-row">
        <input id="cloudGameCheckin" type="checkbox" ${taskModuleEnabled("cloud") ? "checked" : ""} />
        <span>启用云游戏签到</span>
      </label>
      <div class="task-group" id="cloudGameTaskGroup">
        <div class="choice-toggles cols-3" id="cloudGameChips"></div>
      </div>
      <p class="task-note">在账号卡片的「云游戏凭证」中勾选对应游戏，凭证会通过米游社登录自动获取与刷新。</p>
    `;
    renderCloudGames();
    return;
  }
  body.innerHTML = `
    <div class="check-row bbs-controls">
      <label>
        <input id="bbsTasks" type="checkbox" ${taskModuleEnabled("bbs") ? "checked" : ""} />
        <span>启用米游币任务</span>
      </label>
      <label class="bbs-switch">
        <span>智能模式</span>
        <input id="bbsSmartMode" type="checkbox" role="switch" aria-describedby="bbsModeNote" ${config.bbs?.smart_mode !== false ? "checked" : ""} />
      </label>
    </div>
    <div class="task-group" id="bbsTaskGroup">
      <div class="choice-toggles cols-4" id="bbsTaskChoices">
        <label class="choice-toggle">
          <input id="bbsCheckin" type="checkbox" ${config.bbs?.checkin !== false ? "checked" : ""} />
          <span>社区签到</span>
        </label>
        <label class="choice-toggle">
          <input id="bbsRead" type="checkbox" ${config.bbs?.read ? "checked" : ""} />
          <span>看帖</span>
        </label>
        <label class="choice-toggle">
          <input id="bbsLike" type="checkbox" ${config.bbs?.like ? "checked" : ""} />
          <span>点赞</span>
        </label>
        <label class="choice-toggle">
          <input id="bbsShare" type="checkbox" ${config.bbs?.share ? "checked" : ""} />
          <span>分享</span>
        </label>
      </div>
      <div class="choice-toggles cols-3" id="bbsForumChips"></div>
    </div>
    <p class="task-note" id="bbsModeNote"></p>
  `;
  renderBbsForums();
}

function checkedInputValues(selector, read) {
  return Array.from(document.querySelectorAll(`${selector}:checked`)).map(read);
}

async function saveTaskModal() {
  if (!taskModalKind || !taskModalEl) return;
  const kind = taskModalKind;
  const label = taskModuleLabel(kind);
  const before = JSON.parse(
    JSON.stringify({
      features: config.features || {},
      games: config.games || {},
      cloud_games: config.cloud_games || {},
      bbs: config.bbs || {},
    }),
  );
  config.features = { ...(config.features || {}) };
  config.games = { ...(config.games || {}) };
  config.cloud_games = { ...(config.cloud_games || {}) };
  config.bbs = { ...(config.bbs || {}) };
  if (kind === "game") {
    config.features.game_checkin = Boolean($("gameCheckin")?.checked);
    config.games.enabled = checkedInputValues(
      "[data-game]",
      (input) => input.dataset.game,
    );
  } else if (kind === "cloud") {
    config.features.cloud_game_checkin = Boolean($("cloudGameCheckin")?.checked);
    config.cloud_games.enabled = checkedInputValues(
      "[data-cloud-game]",
      (input) => input.dataset.cloudGame,
    );
  } else {
    config.features.bbs_tasks = Boolean($("bbsTasks")?.checked);
    config.bbs.smart_mode = $("bbsSmartMode").checked;
    config.bbs.checkin = Boolean($("bbsCheckin")?.checked);
    config.bbs.read = Boolean($("bbsRead")?.checked);
    config.bbs.like = Boolean($("bbsLike")?.checked);
    config.bbs.share = Boolean($("bbsShare")?.checked);
    config.bbs.forums = checkedInputValues(
      "[data-bbs-forum]",
      (input) => Number(input.dataset.bbsForum),
    );
  }
  try {
    await autoSaveConfig();
  } catch (error) {
    config.features = before.features;
    config.games = before.games;
    config.cloud_games = before.cloud_games;
    config.bbs = before.bbs;
    showToast(error.message);
    return;
  }
  closeTaskModal();
  renderTaskButtons();
  showToast(`${label} 已保存`);
  renderDailyTasks();
  refreshStatus().catch(() => {});
}

// 账号列表有高度上限，展开或编辑的卡片可能被截断，这里把它滚到完整可见
function revealAccount(index) {
  const row = document.querySelector(`.account-row[data-index="${index}"]`);
  const list = row?.closest(".acc-list");
  if (!list) return;
  const rowRect = row.getBoundingClientRect();
  const listRect = list.getBoundingClientRect();
  const inset = 3; // 与 .acc-list 的内边距一致，别让卡片阴影贴边被裁
  const above = rowRect.top - listRect.top - inset;
  const below = rowRect.bottom - listRect.bottom + inset;
  // 卡片比列表还高时，以顶边为准
  if (above < 0 || rowRect.height + inset * 2 > listRect.height) list.scrollTop += above;
  else if (below > 0) list.scrollTop += below;
}

const accountBalances = new Map();
let balanceTasksRunning = false;

function refreshAccountBalances() {
  accountBalances.clear();
  loadAccountBalances();
}

function loadAccountBalances() {
  document.querySelectorAll("[data-balance-uid]").forEach(async (label) => {
    const uid = label.dataset.balanceUid;
    if (!accountBalances.has(uid)) {
      const request = api(`/api/account/points?uid=${encodeURIComponent(uid)}`)
        .then(shopBalance)
        .catch(() => null);
      accountBalances.set(uid, request);
    }
    const request = accountBalances.get(uid);
    const balance = await request;
    if (accountBalances.get(uid) === request) label.textContent = `米游币 ${balance ?? "—"}`;
  });
}

function renderAccounts() {
  const accounts = config.accounts || [];
  const cards = accounts
    .map((account, index) => accountCard(account, index))
    .join("");
  // 账号多了只在列表里滚动，「添加账号」放在列表外面，始终固定在底部
  const scrollable = accounts.length > ACCOUNTS_VISIBLE ? " is-scrollable" : "";
  // 重绘会重置列表的滚动位置，先记下来，操作某个账号后不要跳回顶部
  const previousScroll = document.querySelector("#accounts .acc-list")?.scrollTop || 0;
  $("accounts").innerHTML = accounts.length
    ? `<div class="acc-list${scrollable}">${cards}</div>
       <button class="acc-add-card" type="button" data-add-account>
         <svg><use href="#i-plus"></use></svg>
         <span>添加账号</span>
       </button>`
    : `<div class="acc-empty">
        <svg><use href="#i-user"></use></svg>
        <strong>还没有账号</strong>
        <span>使用米游社 App 扫码或手机验证码登录</span>
        <button class="primary" type="button" data-add-account>
          <svg><use href="#i-plus"></use></svg>
          <span>添加账号</span>
        </button>
      </div>`;
  const list = document.querySelector("#accounts .acc-list");
  if (list && previousScroll) list.scrollTop = previousScroll;

  document.querySelectorAll("[data-add-account]").forEach((button) => {
    button.addEventListener("click", addAccount);
  });
  document.querySelectorAll("[data-login]").forEach((button) => {
    button.addEventListener("click", () => {
      showLoginMethods(Number(button.dataset.login)).catch((error) =>
        showToast(error.message),
      );
    });
  });
  document.querySelectorAll("[data-edit-account]").forEach((button) => {
    button.addEventListener("click", () => {
      collectConfig();
      editingAccountIndex = Number(button.dataset.editAccount);
      renderAccounts();
      const row = document.querySelector(
        `.account-row[data-index="${editingAccountIndex}"]`,
      );
      row?.querySelector('[data-field="name"]')?.focus();
      revealAccount(editingAccountIndex);
    });
  });
  document.querySelectorAll("[data-toggle-cloud]").forEach((button) => {
    button.addEventListener("click", () => {
      collectConfig();
      const index = Number(button.dataset.toggleCloud);
      if (expandedCloudAccounts.has(index)) {
        expandedCloudAccounts.delete(index);
      } else {
        expandedCloudAccounts.add(index);
      }
      renderAccounts();
      revealAccount(index);
    });
  });
  document.querySelectorAll("[data-cancel-account]").forEach((button) => {
    button.addEventListener("click", async () => {
      const index = Number(button.dataset.cancelAccount);
      if (activeLoginIndex === index) {
        await api("/api/login/cancel", { method: "POST", body: "{}" }).catch(() => {});
        clearLoginCountdown();
        localLoginPanel = null;
        activeLoginIndex = null;
        renderLoginSlot({ running: false, status: "idle" });
      }
      if (config.accounts[index]?._draft) {
        config.accounts.splice(index, 1);
        editingAccountIndex = null;
        activeLoginIndex = null;
        clearLoginCountdown();
        localLoginPanel = null;
        expandedCloudAccounts = shiftExpandedCloudAccounts(index);
        renderAccounts();
        renderLoginSlot({ running: false, status: "idle" });
        return;
      }
      editingAccountIndex = null;
      await loadConfig();
    });
  });
  document.querySelectorAll("[data-save-account]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        editingAccountIndex = null;
        await saveConfig("账号已保存");
      } catch (error) {
        showToast(error.message);
      }
    });
  });
  document.querySelectorAll("[data-remove]").forEach((button) => {
    button.addEventListener("click", async () => {
      const index = Number(button.dataset.remove);
      if (activeLoginIndex === index) {
        await api("/api/login/cancel", { method: "POST", body: "{}" }).catch(() => {});
        clearLoginCountdown();
        localLoginPanel = null;
        activeLoginIndex = null;
        renderLoginSlot({ running: false, status: "idle" });
      }
      const [removed] = config.accounts.splice(index, 1);
      if (editingAccountIndex === index) editingAccountIndex = null;
      if (editingAccountIndex !== null && editingAccountIndex > index)
        editingAccountIndex -= 1;
      expandedCloudAccounts = shiftExpandedCloudAccounts(index);
      renderAccounts();
      if (!removed?._draft) {
        autoSaveConfig()
          .then(refreshShopPlans)
          .then(() => showToast("账号已删除"))
          .catch((error) => showToast(error.message));
      }
    });
  });
  updateTaskDependencyState();
  document.querySelectorAll(".acc-avatar.is-remote").forEach(bindAvatarFallback);
  loadAccountAvatars();
  loadAccountBalances();
}

// 所有账号头像共用同一个失败兜底：被拦、链接失效时退回默认头像，
// 并通知首页/侧栏/账号弹层一起更新，避免只有当前这张图回退。
let avatarFallbackBound = false;
function bindAvatarFallback() {
  if (avatarFallbackBound) return;
  avatarFallbackBound = true;
  document.addEventListener(
    "error",
    (event) => {
      const img = event.target;
      if (!(img instanceof HTMLImageElement)) return;
      const key = String(img.dataset.avatarUid || "");
      if (!key) return;
      delete accountAvatars[key];
      img.classList?.remove("is-remote");
      img.removeAttribute?.("data-avatar-uid");
      img.src = DEFAULT_AVATAR;
      momoEmit("momo:avatars", {});
    },
    true,
  );
}
bindAvatarFallback();

// 头像地址的单一来源：旧账号列表、侧栏、首页 HUD 和账号切换弹层都从这里取。
function accountAvatarUrl(account) {
  const key = avatarKey(account);
  return key ? accountAvatars[key] || "" : "";
}

// 头像只是装饰：取不到就一直用默认头像，不提示、不重试
async function loadAccountAvatars() {
  try {
    const keys = (config?.accounts || [])
      .filter((account) => account.stuid)
      .map(avatarKey)
      .filter((key) => /^\d+$/.test(key) && !(key in accountAvatars) && !avatarRequested.has(key));
    if (!keys.length) return;
    keys.forEach((key) => avatarRequested.add(key));
    const data = await api(`/api/account/avatars?uids=${keys.join(",")}`);
    Object.assign(accountAvatars, data.avatars || {});
    applyAccountAvatars();
    momoEmit("momo:avatars", {});
  } catch {
    // 保持默认头像
  }
}

// 异步取回头像后就地换图，不重绘账号列表，免得打断正在进行的编辑或登录
function applyAccountAvatars() {
  (config.accounts || []).forEach((account, index) => {
    const key = avatarKey(account);
    const url = accountAvatars[key];
    const img = document.querySelector(`.account-row[data-index="${index}"] .acc-avatar`);
    if (!url || !img || img.classList.contains("is-remote")) return;
    img.dataset.avatarUid = key;
    img.classList.add("is-remote");
    img.src = url;
    bindAvatarFallback(img);
  });
}

// 账号 UID 即头像缓存键
function avatarKey(account) {
  return String(account?.stuid || "");
}

// 登录成功后清掉这张卡片记住的头像，随后的重绘会重新取一次
// （换了账号、上次没取到、或者之前根本没登录）
function forgetAccountAvatar(account) {
  const key = avatarKey(account);
  if (!key) return;
  delete accountAvatars[key];
  avatarRequested.delete(key);
  accountBalances.delete(key);
  momoEmit("momo:avatars", {});
}

function accountCard(account, index) {
  const editing = editingAccountIndex === index;
  const loggedIn = Boolean(account.stuid);
  const avatarUrl = loggedIn ? accountAvatars[avatarKey(account)] || "" : "";
  const cloudCount = accountCloudCount(account);
  const cloudOpen = expandedCloudAccounts.has(index);
  const nameField = editing
    ? `<input class="acc-edit-input" data-field="name" type="text" maxlength="10" placeholder="最多 10 字" value="${escapeAttr(account.name || "")}" />`
    : `<span class="acc-name-text">${escapeHtml(accountLabel(account))}</span>
       <input data-field="name" type="hidden" value="${escapeAttr(account.name || "")}" />`;
  const cloudChip = `<span class="acc-chip ${cloudCount ? "on" : ""}" data-cloud-chip="${index}">
         <svg><use href="#i-cloud"></use></svg>${cloudCount ? `云游戏 ${cloudCount}/2` : "云游戏未勾选"}
       </span>`;
  const loginHint = "点「登录方式」扫码或验证码登录";
  // 编辑态还没有登录按钮，只留名字长度提示；登录引导等保存后再出现
  const balanceChip = loggedIn
    ? `<span class="acc-chip" data-balance-uid="${escapeAttr(account.stuid)}">米游币 …</span>`
    : "";
  const meta = loggedIn
    ? `<span class="acc-uid">UID ${escapeHtml(account.stuid)}</span>${balanceChip}${cloudChip}`
    : editing
      ? ""
      : `<span>还没有登录，${loginHint}</span>`;
  const loginLabel = loggedIn ? "刷新登录" : "登录方式";
  const cloudButton = `<button class="ghost ${cloudOpen || cloudCount ? "is-active" : ""}" type="button" data-toggle-cloud="${index}" title="云游戏签到">
         <svg><use href="#i-cloud"></use></svg>
         <span>云游戏凭证</span>
       </button>`;
  const actions = editing
    ? `<span class="spacer"></span>
       <button class="ghost" type="button" data-cancel-account="${index}">
         <svg><use href="#i-x"></use></svg>
         <span>取消</span>
       </button>
       <button class="primary" type="button" data-save-account="${index}">
         <svg><use href="#i-save"></use></svg>
         <span>保存</span>
       </button>`
    : `<button class="${loggedIn ? "ghost" : "primary"}" type="button" data-login="${index}">
         <svg><use href="#i-phone"></use></svg>
         <span>${loginLabel}</span>
       </button>
       ${cloudButton}
       <span class="spacer"></span>
       <button class="ghost icon-only" type="button" data-edit-account="${index}" title="编辑账号名">
         <svg><use href="#i-edit"></use></svg>
       </button>
       <button class="ghost icon-only danger" type="button" data-remove="${index}" title="删除账号">
         <svg><use href="#i-trash"></use></svg>
       </button>`;

  return `
    <article class="account-row acc-card ${editing ? "is-editing" : ""}" data-index="${index}" data-draft="${account._draft ? "1" : "0"}">
      <div class="acc-head">
        <img class="acc-avatar${loggedIn ? "" : " is-empty"}${avatarUrl ? " is-remote" : ""}" src="${escapeAttr(avatarUrl || DEFAULT_AVATAR)}" ${avatarUrl ? `data-avatar-uid="${escapeAttr(avatarKey(account))}" ` : ""}referrerpolicy="no-referrer" alt="" width="44" height="44" />
        <div class="acc-body">
          <div class="acc-name">
            ${nameField}
            <span class="acc-pill ${loggedIn ? "ok" : "off"}">${loggedIn ? "已登录" : "未登录"}</span>
            ${account._draft ? `<span class="acc-pill draft">未保存</span>` : ""}
          </div>
          ${meta ? `<div class="acc-meta">${meta}</div>` : ""}
          ${editing ? `<div class="acc-hint">最多 10 个字，仅用于本地显示</div>` : ""}
        </div>
      </div>
      <div class="acc-actions">${actions}</div>
      <input data-field="stuid" type="hidden" value="${escapeAttr(account.stuid || "")}" />
      <input data-field="stoken" type="hidden" value="${escapeAttr(account.stoken || "")}" />
      <input data-field="mid" type="hidden" value="${escapeAttr(account.mid || "")}" />
      <textarea class="hidden-field" data-field="cookie">${escapeHtml(account.cookie || "")}</textarea>
      ${accountCloudGameFields(account, index)}
      <div class="account-login-slot" data-login-slot="${index}"></div>
    </article>
  `;
}

function accountCloudEnabled(account) {
  const raw = account?.cloud_games?.enabled;
  if (!Array.isArray(raw)) return [];
  return ["genshin", "zzz"].filter((key) => raw.includes(key));
}

function accountCloudCount(account) {
  return accountCloudEnabled(account).length;
}

function accountCloudGameFields(account, index) {
  const enabled = new Set(accountCloudEnabled(account));
  if (!expandedCloudAccounts.has(index)) {
    return accountCloudGameHiddenFields(enabled);
  }
  const toggles = cloudGameOptions
    .map(([key, label, disabled, reason]) => {
      const title = reason ? ` title="${escapeAttr(reason)}"` : "";
      const checked = !disabled && enabled.has(key);
      return `
        <label class="choice-toggle ${disabled ? "is-disabled" : ""}"${title}>
          <input type="checkbox" data-account-cloud-game="${key}" ${checked ? "checked" : ""} ${disabled ? 'data-cloud-game-disabled="1" disabled' : "data-autosave"} />
          <span>${label}</span>
        </label>
      `;
    })
    .join("");
  return `
    <div class="account-cloud">
      <div class="account-subhead">
        <strong>云游戏签到</strong>
        <small>使用米游社登录自动获取并刷新凭证</small>
      </div>
      <div class="choice-toggles cols-3">${toggles}</div>
    </div>
  `;
}

function accountCloudGameHiddenFields(enabled) {
  return `
    <input data-account-cloud-enabled="genshin" type="hidden" value="${enabled.has("genshin") ? "1" : "0"}" />
    <input data-account-cloud-enabled="zzz" type="hidden" value="${enabled.has("zzz") ? "1" : "0"}" />
  `;
}

function syncAccountCloudBadge(row) {
  if (!row) return;
  const index = Number(row.dataset.index);
  const count = collectAccountCloudGames(row).enabled.length;
  const chip = row.querySelector(`[data-cloud-chip="${index}"]`);
  if (chip) {
    chip.classList.toggle("on", count > 0);
    chip.innerHTML = `<svg><use href="#i-cloud"></use></svg>${count ? `云游戏 ${count}/2` : "云游戏未勾选"}`;
  }
  const button = row.querySelector(`[data-toggle-cloud="${index}"]`);
  if (button) {
    button.classList.toggle("is-active", expandedCloudAccounts.has(index) || count > 0);
  }
}

function shiftExpandedCloudAccounts(removedIndex) {
  const shifted = new Set();
  expandedCloudAccounts.forEach((index) => {
    if (index < removedIndex) shifted.add(index);
    if (index > removedIndex) shifted.add(index - 1);
  });
  return shifted;
}

function collectConfig() {
  config.schedule = {
    enable: $("scheduleEnable").checked,
    time: $("scheduleTime").value || "09:00",
    jitter_minutes: Number($("scheduleJitter").value || 0),
    run_on_start: $("runOnStart").checked,
  };
  // 任务开关和游戏 / 版块选择都在「任务配置」弹窗里保存时写回，这里保持内存值
  config.features = config.features || {};
  config.games = config.games || {};
  config.cloud_games = config.cloud_games || {};
  config.bbs = { ...(config.bbs || {}) };
  // 推送功能已移除：普通配置保存不再携带 push 字段
  delete config.push;
  // 验证码识别模块已移除：普通配置保存不再携带 captcha 字段
  delete config.captcha;
  const updateCheckEl = $("updateCheckOnStart");
  const updateIntervalEl = $("updateCheckInterval");
  if (updateCheckEl || updateIntervalEl) {
    config.update = {
      check_on_start: updateCheckEl ? Boolean(updateCheckEl.checked) : Boolean(config.update?.check_on_start ?? true),
      check_interval_hours: normalizedUpdateInterval(
        updateIntervalEl ? updateIntervalEl.value : config.update?.check_interval_hours,
      ),
    };
  } else if (config.update) {
    // 更新配置只保留 Release 契约的两项，顺手清掉后端迁移时可能残留的旧字段
    config.update = {
      check_on_start: Boolean(config.update.check_on_start ?? true),
      check_interval_hours: normalizedUpdateInterval(config.update.check_interval_hours),
    };
  }
  config.shop_exchange = collectShopExchange();
  config.accounts = Array.from(document.querySelectorAll(".account-row")).map(
    (row) => {
      const item = {};
      row.querySelectorAll("[data-field]").forEach((field) => {
        item[field.dataset.field] = field.value.trim();
      });
      item.cloud_games = collectAccountCloudGames(row);
      item.name = (item.name || "").slice(0, 10);
      item._draft = row.dataset.draft === "1";
      return item;
    },
  );
  // desktop 只通过 /api/desktop/settings 保存；普通配置保存沿用当前（backend 返回/桌面设置同步后）的值，不能丢失
  if (config.desktop && typeof config.desktop === "object") {
    config.desktop = { ...config.desktop };
  }
  return config;
}

function collectAccountCloudGames(row) {
  const checkboxes = Array.from(
    row.querySelectorAll("[data-account-cloud-game]:not([data-cloud-game-disabled])"),
  );
  if (checkboxes.length > 0) {
    return {
      enabled: checkboxes
        .filter((field) => field.checked)
        .map((field) => field.dataset.accountCloudGame),
    };
  }
  const enabled = [];
  row.querySelectorAll("[data-account-cloud-enabled]").forEach((field) => {
    if (field.value === "1") {
      enabled.push(field.dataset.accountCloudEnabled);
    }
  });
  return { enabled };
}

function timestampToLocalInput(value) {
  const timestamp = Number(value || 0);
  if (!timestamp) return "";
  const date = new Date((timestamp + 8 * 60 * 60) * 1000);
  const pad = (item) => String(item).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}T${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}:${pad(date.getUTCSeconds())}`;
}

function localInputToTimestamp(value) {
  if (!value) return 0;
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/);
  if (!match) return 0;
  const [, year, month, day, hour, minute, second] = match;
  const timestamp = Date.UTC(
    Number(year),
    Number(month) - 1,
    Number(day),
    Number(hour) - 8,
    Number(minute),
    Number(second || 0),
  );
  if (!Number.isFinite(timestamp)) return 0;
  const result = Math.floor(timestamp / 1000);
  const expected = `${year}-${month}-${day}T${hour}:${minute}:${second || "00"}`;
  return timestampToLocalInput(result) === expected ? result : 0;
}

function timestampToIso(value) {
  const timestamp = Number(value || 0);
  return timestamp ? timestampToBeijingText(timestamp) : "";
}

function timestampToBeijingText(value) {
  const timestamp = Number(value || 0);
  if (!timestamp) return "";
  const date = new Date((timestamp + 8 * 60 * 60) * 1000);
  const pad = (item) => String(item).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}:${pad(date.getUTCSeconds())}`;
}

function serverConfig({ includeDrafts = true } = {}) {
  collectConfig();
  const payload = JSON.parse(JSON.stringify(config));
  payload.accounts = (payload.accounts || [])
    .filter((account) => includeDrafts || !account._draft)
    .map(({ _draft, ...account }) => account);
  // 保持 desktop 原样提交（后端不信任页面 desktop，只认专用接口，但这里不能丢弃）
  if (config.desktop && typeof config.desktop === "object") {
    payload.desktop = { ...config.desktop };
  }
  return payload;
}

function validateUniqueAccountUids(accounts) {
  const seen = new Map();
  accounts.forEach((account, index) => {
    const uid = String(account.stuid || "").trim();
    if (!uid) return;
    if (seen.has(uid)) {
      throw new Error(`UID ${uid} 已存在，不能重复添加同一账号`);
    }
    seen.set(uid, index);
  });
}

async function saveConfig(message = "配置已保存") {
  const payload = serverConfig({ includeDrafts: true });
  validateUniqueAccountUids(payload.accounts || []);
  await enqueueConfigSave(payload);
  showToast(message);
  if (!isSavingConfig) await loadConfig();
}

// 账号变动后服务端会重新绑定兑换计划（下标重算、账号已删除的计划停用），这里把结果同步回界面
async function refreshShopPlans() {
  const latest = await api("/api/config");
  config.shop_exchange = latest.shop_exchange;
  renderShopConfig();
}

let configSaveQueue = Promise.resolve();
let configSavePending = 0;
function autoSaveConfig() {
  const payload = serverConfig({ includeDrafts: false });
  validateUniqueAccountUids(payload.accounts || []);
  return enqueueConfigSave(payload);
}
function enqueueConfigSave(payload) {
  const revision = shopRevision;
  configSavePending += 1;
  isSavingConfig = true;
  // 按页面操作顺序保存，防止较早的请求晚到，把后一次编辑覆盖掉。
  const request = configSaveQueue.catch(() => {}).then(() => api("/api/config", {
    method: "POST",
    body: JSON.stringify(payload),
  })).then(() => { shopSavedRevision = Math.max(shopSavedRevision, revision); });
  configSaveQueue = request;
  return request.finally(() => {
    configSavePending -= 1;
    isSavingConfig = configSavePending > 0;
    updateShopSelection();
  });
}

function scheduleAutoSave() {
  if (!config) return;
  clearTimeout(autoSaveTimer);
  autoSaveTimer = setTimeout(() => {
    autoSaveConfig()
      .then(() => showToast("配置已更新"))
      .catch((error) => showToast(error.message));
  }, 450);
}

async function refreshStatus() {
  const status = await api("/api/status");
  lastStatus = status;
  const scheduler = status.scheduler || {};
  const exchangeScheduler = status.exchange_scheduler || {};
  const shopExchange = status.shop_exchange || null;
  const tasksRunning = Boolean(scheduler.running || exchangeScheduler.running_count);
  if (balanceTasksRunning && !tasksRunning) {
    refreshAccountBalances();
  }
  balanceTasksRunning = tasksRunning;
  const login = status.login || {};
  const logs = status.logs || [];
  const accounts = config?.accounts || [];
  const loggedIn = accounts.filter((account) => account.stuid).length;
  const setMetric = (id, text) => {
    const el = $(id);
    if (el) el.textContent = text;
  };
  setMetric("accountMetric", `${loggedIn}/${accounts.length}`);
  setMetric(
    "scheduleMetric",
    scheduler.running ? "执行中" : scheduler.enabled ? "已启用" : "已关闭",
  );
  setMetric("nextRun", formatTime(scheduler.next_run));
  setMetric("lastResult", latestResultText(scheduler, login, logs));

  receiveShopStatus(exchangeScheduler, shopExchange);
  updateLogs(logs);
  if (status.update) {
    syncUpdateFromStatus(status.update);
  }
  dailyTasksState =
    status.daily_tasks && typeof status.daily_tasks === "object" ? status.daily_tasks : null;

  if (login.running) {
    clearLoginCountdown();
    localLoginPanel = null;
    activeLoginIndex = login.account_index ?? activeLoginIndex;
  }
  renderLoginSlot(login);
  const runBtn = $("runBtn");
  if (runBtn) {
    runBtn.disabled = Boolean(scheduler.running || !loggedIn);
    runBtn.title = !loggedIn ? "请先登录账号" : scheduler.running ? "任务正在运行" : "立即签到";
  }
  renderDailyTasks();
  document.querySelectorAll("[data-login]").forEach((button) => {
    button.disabled = Boolean(login.running);
  });
  if (login.status === "success" && lastLoginStatus !== "success") {
    clearLoginCountdown();
    localLoginPanel = null;
    showToast(login.message || "登录成功");
    // 扫码登录也走同一条路：先让这张卡片的头像失效，重绘时重新取
    const loginIndex = login.account_index ?? activeLoginIndex;
    forgetAccountAvatar({
      stuid: login.account_data?.stuid || accounts[loginIndex]?.stuid,
    });
    if (login.draft) {
      applyDraftLogin(login);
      activeLoginIndex = null;
    } else {
      activeLoginIndex = null;
      await loadConfig();
    }
  }
  lastLoginStatus = login.status || "";
  handleTaskVerification(status.task_verification || null);
  momoEmit("momo:status", status);
}

function isEditingShopConfig() {
  const active = document.activeElement;
  return Boolean(
    active?.matches?.(
      "#shopEnable, #shopRetrySeconds, #shopRetryInterval",
    ),
  );
}

function renderLoginSlot(login, options = {}) {
  const hasServerPanel = Boolean(login.running || login.qr || login.status === "error");
  if (!hasServerPanel && localLoginPanel && !options.forceLocal) {
    const existingSlot = document.querySelector(
      `[data-login-slot="${localLoginPanel.account_index}"]`,
    );
    if (existingSlot?.dataset.localLoginPanel === "1") {
      return;
    }
  }
  document.querySelectorAll("[data-login-slot]").forEach((slot) => {
    slot.innerHTML = "";
    slot.classList.remove("active");
    delete slot.dataset.localLoginPanel;
    delete slot.dataset.localLoginMode;
  });
  if (!hasServerPanel && localLoginPanel) {
    const slot = document.querySelector(
      `[data-login-slot="${localLoginPanel.account_index}"]`,
    );
    if (slot) renderLocalLoginPanel(slot, localLoginPanel);
    return;
  }
  if (!hasServerPanel) {
    return;
  }
  const index = login.account_index ?? activeLoginIndex ?? -1;
  const slot = document.querySelector(`[data-login-slot="${index}"]`);
  if (!slot) return;

  // 当登录失败且不在运行状态时，5秒后自动折叠
  if (login.status === "error" && !login.running) {
    if (loginErrorCollapseTimer) clearTimeout(loginErrorCollapseTimer);
    loginErrorCollapseTimer = setTimeout(() => {
      activeLoginIndex = null;
      renderLoginSlot({ running: false, status: "idle" });
      loginErrorCollapseTimer = null;
    }, 5000);
  } else if (loginErrorCollapseTimer) {
    clearTimeout(loginErrorCollapseTimer);
    loginErrorCollapseTimer = null;
  }

  slot.classList.add("active");
  if (login.qr) {
    slot.innerHTML = `
      <div class="inline-login">
        <button type="button" class="qr-refresh-btn" title="点击刷新二维码">
          <img src="${login.qr}" alt="米游社扫码登录二维码" />
          <span class="qr-refresh-hint">点击刷新</span>
        </button>
        <p>${escapeHtml(login.message || "等待扫码确认")}</p>
      </div>
    `;
    slot.querySelector(".qr-refresh-btn")?.addEventListener("click", refreshLoginQr);
  } else {
    slot.innerHTML = `
      <div class="inline-login pending">
        <div class="qr-loading"></div>
        <p>${escapeHtml(login.message || loginStatusText(login.status || "starting"))}</p>
      </div>
    `;
  }
}

function renderLocalLoginPanel(slot, panel) {
  slot.classList.add("active");
  slot.dataset.localLoginPanel = "1";
  slot.dataset.localLoginMode = panel.mode || "";
  if (panel.mode === "methods") {
    slot.innerHTML = `
      <div class="inline-login login-method-panel">
        <div class="login-method-actions">
          <button class="ghost" type="button" data-login-method-captcha>
            <svg><use href="#i-phone"></use></svg>
            <span>验证码登录</span>
          </button>
          <button class="ghost" type="button" data-login-method-scan>
            <svg><use href="#i-qr"></use></svg>
            <span>扫码登录</span>
          </button>
          <button class="ghost" type="button" data-login-panel-close>取消</button>
        </div>
      </div>
    `;
    slot
      .querySelector("[data-login-method-captcha]")
      ?.addEventListener("click", () => showCaptchaLogin(panel.account_index));
    slot
      .querySelector("[data-login-method-scan]")
      ?.addEventListener("click", () =>
        confirmScanLogin(panel.account_index).catch((error) =>
          showToast(error.message),
        ),
      );
    slot
      .querySelector("[data-login-panel-close]")
      ?.addEventListener("click", resetLoginPanel);
    return;
  }
  const busy = Boolean(panel.sending || panel.verifying);
  const countdown = Number(panel.countdown || 0);
  const canVerify = Boolean(panel.action_type && !busy);
  const sendDisabled = busy || countdown > 0;
  const message = panel.message
    ? `<p class="login-panel-message ${panel.error ? "error" : ""}" data-login-panel-message>${escapeHtml(panel.message)}</p>`
    : "";
  slot.innerHTML = `
    <div class="inline-login captcha-login-panel">
      <div class="captcha-login-fields">
        <input data-login-phone="${panel.account_index}" type="tel" inputmode="numeric" placeholder="手机号" value="${escapeAttr(panel.phone || "")}" autocomplete="tel" ${busy || panel.action_type ? "disabled" : ""} />
        <div class="captcha-code-row">
          <input data-login-captcha="${panel.account_index}" type="text" inputmode="numeric" placeholder="验证码" value="${escapeAttr(panel.captcha || "")}" autocomplete="one-time-code" ${panel.action_type && !busy ? "" : "disabled"} />
          <button class="ghost" type="button" data-login-send-captcha="${panel.account_index}" ${sendDisabled ? "disabled" : ""}>
            <svg><use href="#i-phone"></use></svg>
            <span>${loginSendButtonText(panel)}</span>
          </button>
        </div>
      </div>
      <div class="captcha-login-actions">
        <button class="primary" type="button" data-login-submit-captcha="${panel.account_index}" ${canVerify ? "" : "disabled"}>
          <svg><use href="#i-save"></use></svg>
          <span>${panel.verifying ? "登录中" : "登录"}</span>
        </button>
        <button class="ghost" type="button" data-login-panel-close ${busy ? "disabled" : ""}>取消</button>
      </div>
      ${message}
    </div>
  `;
  slot
    .querySelector("[data-login-phone]")
    ?.addEventListener("input", (event) => {
      if (!localLoginPanel) return;
      localLoginPanel.phone = event.target.value;
      if (localLoginPanel.action_type) {
        localLoginPanel.action_type = "";
        localLoginPanel.message = "";
      }
    });
  slot
    .querySelector("[data-login-captcha]")
    ?.addEventListener("input", (event) => {
      if (localLoginPanel) localLoginPanel.captcha = event.target.value;
    });
  slot
    .querySelector("[data-login-captcha]")
    ?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        submitCaptchaLogin(panel.account_index).catch((error) =>
          showToast(error.message),
        );
      }
    });
  slot
    .querySelector("[data-login-send-captcha]")
    ?.addEventListener("click", () =>
      sendCaptchaLogin(panel.account_index).catch((error) =>
        showToast(error.message),
      ),
    );
  slot
    .querySelector("[data-login-submit-captcha]")
    ?.addEventListener("click", () =>
      submitCaptchaLogin(panel.account_index).catch((error) =>
        showToast(error.message),
      ),
    );
  slot
    .querySelector("[data-login-panel-close]")
    ?.addEventListener("click", resetLoginPanel);
}

function updateLogs(logs) {
  const logBox = $("logs");
  if (!logBox) return;
  const wasPinned = logsPinnedToBottom || isScrolledNearBottom(logBox);
  const nextText = logs.join("\n");
  if (logBox.textContent !== nextText) {
    logBox.textContent = nextText;
    if (wasPinned) {
      requestAnimationFrame(() => scrollLogsToBottom());
    }
  }
}

function scrollLogsToBottom() {
  const logBox = $("logs");
  if (!logBox) return;
  logBox.scrollTop = logBox.scrollHeight;
  logsPinnedToBottom = true;
}

function isScrolledNearBottom(element) {
  return element.scrollHeight - element.scrollTop - element.clientHeight <= 24;
}

async function showLoginMethods(accountIndex) {
  collectConfig();
  const account = config.accounts[accountIndex];
  if (!account) {
    throw new Error("请先添加账号");
  }
  clearLoginCountdown();
  lastLoginStatus = "";
  activeLoginIndex = accountIndex;
  localLoginPanel = { account_index: accountIndex, mode: "methods" };
  renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
}

function showCaptchaLogin(accountIndex) {
  clearLoginCountdown();
  localLoginPanel = {
    account_index: accountIndex,
    mode: "captcha",
    phone: "",
    captcha: "",
    action_type: "",
    countdown: 0,
    message: "",
    error: false,
  };
  activeLoginIndex = accountIndex;
  renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
  document.querySelector(`[data-login-phone="${accountIndex}"]`)?.focus();
}

function resetLoginPanel() {
  clearLoginCountdown();
  localLoginPanel = null;
  activeLoginIndex = null;
  renderLoginSlot({ running: false, status: "idle" });
}

function loginSendButtonText(panel) {
  const countdown = Number(panel.countdown || 0);
  if (panel.sending) return "发送中";
  if (countdown > 0) return `${countdown}s`;
  return panel.action_type ? "重发" : "发送验证码";
}

function parseLoginCountdown(value) {
  const seconds = Number.parseInt(String(value || ""), 10);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
}

function clearLoginCountdown() {
  if (loginCountdownTimer) {
    clearInterval(loginCountdownTimer);
    loginCountdownTimer = null;
  }
}

function startLoginCountdown(accountIndex, seconds) {
  clearLoginCountdown();
  const panel = localLoginPanel;
  if (!panel || panel.account_index !== accountIndex) return;
  panel.countdown = Math.max(Number(seconds || 0), 0);
  updateLoginCountdownView(panel);
  if (panel.countdown <= 0) return;
  loginCountdownTimer = setInterval(() => {
    const activePanel = localLoginPanel;
    if (!activePanel || activePanel.account_index !== accountIndex) {
      clearLoginCountdown();
      return;
    }
    activePanel.countdown = Math.max(Number(activePanel.countdown || 0) - 1, 0);
    if (activePanel.countdown <= 0) {
      activePanel.message = "验证码已发送，可重新发送";
      updateLoginCountdownView(activePanel);
      clearLoginCountdown();
      return;
    }
    updateLoginCountdownView(activePanel);
  }, 1000);
}

function updateLoginCountdownView(panel) {
  const button = document.querySelector(
    `[data-login-send-captcha="${panel.account_index}"]`,
  );
  if (button) {
    button.disabled =
      Boolean(panel.sending || panel.verifying) || Number(panel.countdown || 0) > 0;
    const label = button.querySelector("span");
    if (label) label.textContent = loginSendButtonText(panel);
  }
  const message = document.querySelector("[data-login-panel-message]");
  if (message && !panel.error) {
    message.textContent =
      Number(panel.countdown || 0) > 0
        ? `验证码已发送，${panel.countdown}s 后可重发`
        : panel.message || "";
  }
}

async function confirmScanLogin(accountIndex) {
  clearLoginCountdown();
  localLoginPanel = null;
  await startLogin(accountIndex);
}

function isAigisRequired(error) {
  return error?.code === "aigis_required" && error.aigis;
}

const loadedScripts = new Map();

function loadScriptOnce(src) {
  if (loadedScripts.has(src)) return loadedScripts.get(src);
  const promise = new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[src="${src}"]`);
    if (existing) existing.remove();
    const script = document.createElement("script");
    script.src = src;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      script.remove();
      reject(new Error("安全验证脚本加载失败"));
    };
    document.head.appendChild(script);
  });
  loadedScripts.set(src, promise);
  // 加载失败不缓存 rejection，否则网络恢复后重试会永远失败，只能刷新页面。
  promise.catch(() => {
    if (loadedScripts.get(src) === promise) loadedScripts.delete(src);
  });
  return promise;
}

async function completeAigisChallenge(rawAigis) {
  const aigis =
    typeof rawAigis === "string" ? JSON.parse(rawAigis) : rawAigis || {};
  const data =
    typeof aigis.data === "string" ? JSON.parse(aigis.data) : aigis.data || {};
  await loadScriptOnce("https://static.geetest.com/static/js/gt.0.4.9.js");
  await loadScriptOnce("https://static.geetest.com/v4/gt4.js");
  const validate = await showGeetestDialog(data, { aigis });
  return `${aigis.session_id};${base64Json(validate)}`;
}

function base64Json(value) {
  return btoa(unescape(encodeURIComponent(JSON.stringify(value))));
}

function showGeetestDialog(data, options = {}) {
  const aigis = options.aigis || {};
  const title = String(options.title || "安全验证");
  const subtitle = String(options.subtitle || "请完成验证后继续登录");
  return new Promise((resolve, reject) => {
    const boxId = `geetestBox${Date.now()}`;
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    overlay.innerHTML = `
      <div class="modal-card geetest-dialog" role="dialog" aria-modal="true" aria-labelledby="geetestDialogTitle" aria-describedby="geetestDialogDesc" tabindex="-1">
        <div class="modal-head">
          <div>
            <strong id="geetestDialogTitle">${escapeHtml(title)}</strong>
            <p id="geetestDialogDesc">${escapeHtml(subtitle)}</p>
          </div>
          <button class="ghost icon-only" type="button" data-geetest-cancel title="关闭">
            <svg><use href="#i-x"></use></svg>
          </button>
        </div>
        <div class="geetest-box" id="${boxId}"></div>
      </div>
    `;
    document.body.insertBefore(overlay, document.querySelector(".toast"));
    const shell = document.querySelector(".app, .shell");
    const previousFocus = document.activeElement;
    let closed = false;
    const cleanup = () => {
      if (closed) return;
      closed = true;
      overlay.remove();
      document.removeEventListener("keydown", onKeydown, true);
      if (shell) {
        shell.inert = false;
        shell.removeAttribute("aria-hidden");
      }
      if (previousFocus && previousFocus.isConnected && typeof previousFocus.focus === "function") {
        previousFocus.focus({ preventScroll: true });
      }
    };
    const cancel = () => {
      cleanup();
      reject(new Error("安全验证已取消"));
    };
    const onKeydown = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        cancel();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(
        overlay.querySelectorAll(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), iframe, [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.getClientRects().length > 0);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!overlay.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }
      if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    if (shell) {
      shell.inert = true;
      shell.setAttribute("aria-hidden", "true");
    }
    document.addEventListener("keydown", onKeydown, true);
    const closeButton = overlay.querySelector("[data-geetest-cancel]");
    closeButton?.addEventListener("click", cancel);
    closeButton?.focus({ preventScroll: true });

    if (data.version !== "v4" && "challenge" in data) {
      if (typeof window.initGeetest !== "function") {
        cancel();
        return;
      }
      window.initGeetest(
        {
          gt: data.gt,
          challenge: data.challenge,
          offline: false,
          new_captcha: data.new_captcha ?? true,
          product: "custom",
          area: `#${boxId}`,
          width: "250px",
          https: true,
        },
        (captchaObj) => {
          captchaObj.appendTo(`#${boxId}`);
          captchaObj.onSuccess(() => {
            const validate = captchaObj.getValidate();
            if (!validate) return;
            cleanup();
            resolve(validate);
          });
          captchaObj.onClose(() => {
            const validate = captchaObj.getValidate();
            cleanup();
            if (!validate) {
              reject(new Error("安全验证已取消"));
              return;
            }
            resolve(validate);
          });
        },
      );
      return;
    }

    const captchaId = data.captcha_id || data.gt;
    if (typeof window.initGeetest4 !== "function" || !captchaId) {
      cancel();
      return;
    }
    const initOptions = {
      captchaId,
      riskType: data.risk_type || "",
      product: "popup",
      nextWidth: "250px",
      lang: "zho",
      https: true,
      protocol: "https",
    };
    if (aigis.session_id) {
      initOptions.userInfo = JSON.stringify({ session_id: aigis.session_id });
    }
    window.initGeetest4(
      initOptions,
      (captchaObj) => {
        captchaObj.appendTo(`#${boxId}`);
        captchaObj.onClose(cancel);
        captchaObj.onSuccess(() => {
          const validate = captchaObj.getValidate();
          cleanup();
          if (!validate) {
            reject(new Error("安全验证失败"));
            return;
          }
          resolve(validate);
        });
      },
    );
  });
}

// ---------------------------------------------------------------------------
// BBS 社区任务 1034：轮询发现待人工验证 → 自动弹米游社安全验证 → 完成/取消
// ---------------------------------------------------------------------------
function taskVerificationConflict() {
  if (document.querySelector(".modal-overlay")) return true;
  if (noteVerifying) return true;
  if (activeView === NOTE_VIEW && noteLoading) return true;
  return false;
}

async function postTaskVerificationCancel(id) {
  try {
    await api("/api/task-verification/cancel", {
      method: "POST",
      body: JSON.stringify({ id }),
    });
    return true;
  } catch {
    return false;
  }
}

async function startTaskVerification(pending) {
  const id = String(pending?.id || "").trim();
  if (!id || taskVerificationHandling) return;
  taskVerificationHandling = true;
  let consume = false;
  const account = String(pending?.account || "").trim();
  const scene = String(pending?.scene || "").trim();
  const message = String(pending?.message || "").trim() || "完成验证后将自动重试当前任务";
  const subtitle = [account ? `账号 ${account}` : "", scene, message].filter(Boolean).join(" · ");
  try {
    await loadScriptOnce("https://static.geetest.com/static/js/gt.0.4.9.js");
    await loadScriptOnce("https://static.geetest.com/v4/gt4.js");
    // 脚本加载期间可能已有便笺验证/登录验证/任务弹窗出现：让给它，等下一次 3 秒轮询再试，不嵌套弹窗。
    if (taskVerificationConflict()) return;
    let validate;
    try {
      validate = await showGeetestDialog(pending?.captcha && typeof pending.captcha === "object" ? pending.captcha : {}, {
        title: "米游社安全验证",
        subtitle,
      });
    } catch (dialogError) {
      if (/取消/.test(String(dialogError?.message || ""))) {
        consume = true;
        await postTaskVerificationCancel(id);
        showToast("已取消安全验证，本次将跳过");
        return;
      }
      throw dialogError;
    }
    if (!validate || typeof validate !== "object") {
      throw new Error("安全验证没有返回结果，请重试");
    }
    consume = true;
    const completed = await api("/api/task-verification/complete", {
      method: "POST",
      body: JSON.stringify({ id, ...validate }),
    });
    if (!completed?.ok) {
      throw new Error("人机验证未通过，请重试");
    }
    showToast("安全验证通过，正在重试任务…");
    // 验证通过后 pending 会立刻从 /api/status 移除；刷新失败也不回滚验证结果，交给下一轮轮询。
    refreshStatus().catch(() => {});
  } catch (error) {
    consume = true;
    await postTaskVerificationCancel(id);
    showToast(`安全验证失败：${error?.message || "请稍后重试"}`);
  } finally {
    if (consume) taskVerificationSkippedId = id;
    taskVerificationHandling = false;
  }
}

function handleTaskVerification(rawPending) {
  const pending = rawPending && typeof rawPending === "object" && rawPending.id ? rawPending : null;
  const id = pending ? String(pending.id).trim() : "";
  if (taskVerificationSkippedId && (!pending || id !== taskVerificationSkippedId)) {
    taskVerificationSkippedId = "";
  }
  if (!pending || !id || taskVerificationHandling) return;
  if (taskVerificationSkippedId === id) return;
  if (taskVerificationConflict()) return;
  startTaskVerification(pending);
}

async function sendCaptchaLogin(accountIndex) {
  collectConfig();
  const account = config.accounts[accountIndex];
  const panel = localLoginPanel;
  if (!account || !panel || panel.account_index !== accountIndex) {
    throw new Error("请先选择验证码登录");
  }
  panel.phone = String(
    document.querySelector(`[data-login-phone="${accountIndex}"]`)?.value ||
      panel.phone ||
      "",
  ).trim();
  panel.sending = true;
  panel.error = false;
  panel.message = "正在发送验证码";
  renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
  try {
    const response = await api("/api/login/captcha/send", {
      method: "POST",
      body: JSON.stringify({
        account_index: accountIndex,
        phone: panel.phone,
        draft: Boolean(account._draft),
        account: stripClientAccount(account),
        aigis: panel.aigis || "",
      }),
    });
    panel.sending = false;
    panel.action_type = response.action_type || "";
    panel.captcha = "";
    panel.aigis = "";
    const countdown = parseLoginCountdown(response.countdown) || 60;
    panel.countdown = countdown;
    panel.message = `验证码已发送，${countdown}s 后可重发`;
    panel.error = false;
    renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
    startLoginCountdown(accountIndex, countdown);
    document.querySelector(`[data-login-captcha="${accountIndex}"]`)?.focus();
    showToast("验证码已发送");
  } catch (error) {
    if (isAigisRequired(error)) {
      panel.sending = false;
      panel.error = false;
      panel.message = "请完成安全验证";
      renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
      panel.aigis = await completeAigisChallenge(error.aigis);
      return sendCaptchaLogin(accountIndex);
    }
    panel.sending = false;
    panel.countdown = 0;
    panel.error = true;
    panel.message = error.message || "发送验证码失败";
    renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
    throw error;
  }
}

async function submitCaptchaLogin(accountIndex) {
  collectConfig();
  const account = config.accounts[accountIndex];
  const panel = localLoginPanel;
  if (!account || !panel || panel.account_index !== accountIndex) {
    throw new Error("请先选择验证码登录");
  }
  panel.phone = String(
    document.querySelector(`[data-login-phone="${accountIndex}"]`)?.value ||
      panel.phone ||
      "",
  ).trim();
  panel.captcha = String(
    document.querySelector(`[data-login-captcha="${accountIndex}"]`)?.value ||
      panel.captcha ||
      "",
  ).trim();
  if (!panel.action_type) {
    throw new Error("请先发送短信验证码");
  }
  if (!panel.captcha) {
    throw new Error("请输入短信验证码");
  }
  panel.verifying = true;
  panel.error = false;
  panel.message = "正在登录";
  renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
  try {
    const response = await api("/api/login/captcha/verify", {
      method: "POST",
      body: JSON.stringify({
        account_index: accountIndex,
        phone: panel.phone,
        captcha: panel.captcha,
        action_type: panel.action_type,
        draft: Boolean(account._draft),
        account: stripClientAccount(account),
        aigis: panel.aigis || "",
      }),
    });
    panel.aigis = "";
    clearLoginCountdown();
    localLoginPanel = null;
    activeLoginIndex = null;
    showToast(response.message || "登录成功");
    forgetAccountAvatar({
      stuid: response.account_data?.stuid || account.stuid,
    });
    if (response.draft) {
      applyDraftLogin(response);
    } else {
      await loadConfig();
    }
    renderLoginSlot({ running: false, status: "idle" });
  } catch (error) {
    if (isAigisRequired(error)) {
      panel.verifying = false;
      panel.error = false;
      panel.message = "请完成安全验证";
      renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
      panel.aigis = await completeAigisChallenge(error.aigis);
      return submitCaptchaLogin(accountIndex);
    }
    panel.verifying = false;
    panel.error = true;
    panel.message = error.message || "验证码登录失败";
    renderLoginSlot({ running: false, status: "idle" }, { forceLocal: true });
    throw error;
  }
}

async function startLogin(accountIndex) {
  collectConfig();
  const account = config.accounts[accountIndex];
  if (!account) {
    throw new Error("请先添加账号");
  }
  lastLoginStatus = "";
  activeLoginIndex = accountIndex;
  clearLoginCountdown();
  localLoginPanel = null;
  renderLoginSlot({
    running: true,
    account_index: accountIndex,
    status: "starting",
    message: "正在生成二维码",
  });
  try {
    await api("/api/login/start", {
      method: "POST",
      body: JSON.stringify({
        account_index: accountIndex,
        timeout: 180,
        draft: Boolean(account._draft),
        account: stripClientAccount(account),
      }),
    });
    showToast("登录流程已启动");
    await refreshStatus();
  } catch (error) {
    activeLoginIndex = null;
    renderLoginSlot({});
    throw error;
  }
}

async function refreshLoginQr() {
  const btn = document.querySelector(".qr-refresh-btn");
  if (!btn || btn.classList.contains("is-refreshing")) return;
  btn.classList.add("is-refreshing");
  btn.innerHTML = `<div class="qr-loading"></div><span class="qr-refresh-hint">刷新中…</span>`;
  btn.disabled = true;
  try {
    await api("/api/login/refresh", { method: "POST", body: "{}" });
  } catch (error) {
    showToast("刷新失败: " + error.message);
  }
}

async function runNow() {
  await autoSaveConfig();
  await api("/api/run", { method: "POST", body: "{}" });
  showToast("任务已启动");
  await refreshStatus();
}

function addAccount() {
  collectConfig();
  config.accounts.push(emptyAccount(nextAccountName()));
  editingAccountIndex = config.accounts.length - 1;
  renderAccounts();
  const row = document.querySelector(
    `.account-row[data-index="${editingAccountIndex}"]`,
  );
  row?.querySelector('[data-field="name"]')?.focus();
  revealAccount(editingAccountIndex);
}

function emptyAccount(name) {
  return {
    name,
    cookie: "",
    stuid: "",
    stoken: "",
    mid: "",
    cloud_games: emptyAccountCloudGames(),
    _draft: true,
  };
}

function emptyAccountCloudGames() {
  return { enabled: [] };
}

function nextAccountName() {
  const names = new Set(
    (config.accounts || []).map((account) => account.name).filter(Boolean),
  );
  for (let index = 1; index < 1000; index += 1) {
    const name = `账号${index}`;
    if (!names.has(name)) return name;
  }
  return "账号";
}

function stripClientAccount(account) {
  const { _draft, ...payload } = account || {};
  return payload;
}

function applyDraftLogin(login) {
  collectConfig();
  const index = login.account_index ?? activeLoginIndex;
  const account = config.accounts[index];
  const accountData = login.account_data || {};
  if (!account || !account._draft || !accountData.stuid) {
    return;
  }
  Object.assign(account, {
    cookie: accountData.cookie || "",
    stuid: accountData.stuid || "",
    stoken: accountData.stoken || "",
    mid: accountData.mid || "",
    _draft: true,
  });
  editingAccountIndex = index;
  renderAccounts();
  const row = document.querySelector(`.account-row[data-index="${index}"]`);
  row?.querySelector('[data-field="name"]')?.focus();
  revealAccount(index);
}

function accountLabel(account) {
  return account.name || account.stuid || "未命名账号";
}

function latestResultText(scheduler, login, logs) {
  if (scheduler.running) return "正在签到";
  if (scheduler.last_error) return "任务失败";
  const latest = [...logs].reverse().find((line) => {
    return /任务汇总|签到汇总|签到成功|社区任务结束|获得|任务执行完成|登录成功|失败|触发验证码|触发人机验证/.test(
      line,
    );
  });
  if (latest) {
    if (latest.includes("云游戏成功项")) return "云游戏成功";
    if (latest.includes("云游戏失败项")) return "云游戏部分失败";
    if (latest.includes("游戏社区成功项") || latest.includes("游戏成功项"))
      return "社区签到成功";
    if (latest.includes("游戏社区失败项") || latest.includes("游戏失败项"))
      return "社区部分失败";
    if (latest.includes("米游币任务汇总")) {
      const points = latest.match(/实际已获得\s*([^，\s]+)/);
      return points ? `米游币 ${points[1]}` : "米游币完成";
    }
    if (latest.includes("云游戏签到汇总"))
      return latest.includes("失败 0") ? "云游戏成功" : "云游戏部分失败";
    if (
      latest.includes("游戏社区签到汇总") ||
      latest.includes("游戏签到汇总")
    ) {
      return latest.includes("失败 0") ? "社区签到成功" : "社区部分失败";
    }
    if (latest.includes("社区任务结束")) {
      const points = latest.match(/今日已得\s*([^，\s]+)/);
      return points ? `米游币 ${points[1]}` : "米游币完成";
    }
    if (latest.includes("签到成功")) return "签到成功";
    if (latest.includes("任务执行完成")) return "任务完成";
    if (latest.includes("登录成功")) return "登录成功";
    if (latest.includes("触发验证码") || latest.includes("触发人机验证")) return "需要验证";
    if (latest.includes("失败")) return "任务失败";
    if (latest.includes("获得")) return "奖励已获取";
  }
  if (login.status && login.status !== "idle")
    return loginStatusText(login.status);
  if (scheduler.last_run) return "任务完成";
  return "-";
}

function loginStatusText(status) {
  const labels = {
    starting: "生成二维码",
    waiting: "等待扫码",
    exchanging: "换取凭证",
    success: "登录成功",
    error: "登录失败",
  };
  return labels[status] || status;
}

function formatTime(value) {
  if (!value) return "-";
  return value.replace("T", " ");
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function escapeAttr(value) {
  return escapeHtml(value);
}

const VIEW_ORDER = ["home", "note", "dashboard", "shop", "settings"];
const VIEW_LEAVE_MS = 130;
const VIEW_ENTER_MS = 320;
const VIEW_ANIM_CLASSES = [
  "is-leaving-forward",
  "is-leaving-backward",
  "is-entering-forward",
  "is-entering-backward",
];
let viewSwitchSeq = 0;
let viewLeaveTimer = 0;
let viewEnterTimer = 0;

function prefersReducedMotion() {
  return Boolean(
    typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches,
  );
}

function clearViewAnimClasses(panel) {
  panel?.classList?.remove?.(...VIEW_ANIM_CLASSES);
}

function updateViewSwitchControls(targetView) {
  document.querySelectorAll(".view-switch").forEach((switcher) => {
    if (switcher.dataset) switcher.dataset.activeView = targetView;
  });
  document.querySelectorAll("[data-view]").forEach((button) => {
    const active = button.dataset.view === targetView;
    button.classList.toggle("is-active", active);
    button.setAttribute?.("aria-selected", active ? "true" : "false");
  });
}

function applyViewState(targetView, { direction = "", animateEnter = false } = {}) {
  const panels = Array.from(document.querySelectorAll("[data-view-panel]"));
  let enteredPanel = null;
  panels.forEach((panel) => {
    clearViewAnimClasses(panel);
    const isTarget = panel.dataset.viewPanel === targetView;
    panel.classList.toggle("is-hidden", !isTarget);
    if (isTarget) enteredPanel = panel;
  });

  document.querySelectorAll("[data-view-actions]").forEach((actions) => {
    actions.classList.remove("is-view-actions-leave", "is-view-actions-enter");
    const isTarget = actions.dataset.viewActions === targetView;
    actions.classList.toggle("is-hidden", !isTarget);
    if (isTarget && animateEnter) {
      void actions.offsetWidth;
      actions.classList.add("is-view-actions-enter");
    }
  });

  if (animateEnter && enteredPanel && direction) {
    // 强制重排，保证快速连续切换后重新触发进场曲线动画
    void enteredPanel.offsetWidth;
    enteredPanel.classList.add(`is-entering-${direction}`);
    const seq = viewSwitchSeq;
    const finishEnter = () => {
      if (seq !== viewSwitchSeq) return;
      viewEnterTimer = 0;
      clearViewAnimClasses(enteredPanel);
      document.querySelectorAll("[data-view-actions]").forEach((actions) => {
        actions.classList.remove("is-view-actions-enter");
      });
      scheduleLogFit();
    };
    const onAnimEnd = (event) => {
      if (event?.target && event.target !== enteredPanel) return;
      enteredPanel.removeEventListener?.("animationend", onAnimEnd);
      if (viewEnterTimer) {
        clearTimeout(viewEnterTimer);
        viewEnterTimer = 0;
      }
      finishEnter();
    };
    enteredPanel.addEventListener?.("animationend", onAnimEnd);
    viewEnterTimer = setTimeout(() => {
      enteredPanel.removeEventListener?.("animationend", onAnimEnd);
      finishEnter();
    }, VIEW_ENTER_MS + 60);
  }

  if (targetView === "shop") renderShopPlans(false);
  if (targetView === "shop" && !shopGoods.length && !shopGoodsLoading) {
    loadShopGoods().catch((error) => showToast(error.message));
  }
  if (targetView === "note") {
    ensureNoteLoaded();
    maybeAutoVerifyNote();
    updateNoteLive();
  }
  if (targetView === "dashboard") updateNoteLive();
  scheduleLogFit();
  momoEmit("momo:view", targetView);
}

function switchView(view, { animate = true, skipUnsavedGuard = false } = {}) {
  const targetView = view || "dashboard";
  const panels = Array.from(document.querySelectorAll("[data-view-panel]"));
  if (!panels.some((panel) => panel.dataset.viewPanel === targetView)) return;
  if (!skipUnsavedGuard && targetView !== activeView && hasUnsavedDesktopChanges()) {
    // 设置未保存时先提醒；全部应用 / 放弃更改成功后再真正切换。
    if (unsavedSettingsDialogPromise) return;
    guardUnsavedDesktopChanges().then((ok) => {
      if (ok) switchView(targetView, { animate, skipUnsavedGuard: true });
    });
    return;
  }
  const prevView = activeView;
  const currentPanel = panels.find(
    (panel) => !panel.classList?.contains?.("is-hidden"),
  );
  const targetPanel = panels.find(
    (panel) => panel.dataset.viewPanel === targetView,
  );
  const isSameVisible =
    prevView === targetView &&
    currentPanel === targetPanel &&
    !viewLeaveTimer;

  activeView = targetView;
  updateViewSwitchControls(targetView);

  if (isSameVisible && currentPanel) {
    return;
  }

  viewSwitchSeq += 1;
  const seq = viewSwitchSeq;
  if (viewLeaveTimer) {
    clearTimeout(viewLeaveTimer);
    viewLeaveTimer = 0;
  }
  if (viewEnterTimer) {
    clearTimeout(viewEnterTimer);
    viewEnterTimer = 0;
  }

  const canAnimate =
    animate &&
    !prefersReducedMotion() &&
    typeof window !== "undefined" &&
    currentPanel &&
    targetPanel &&
    currentPanel !== targetPanel;

  if (!canAnimate) {
    applyViewState(targetView, { animateEnter: false });
    return;
  }

  const fromIdx = VIEW_ORDER.indexOf(currentPanel.dataset.viewPanel);
  const toIdx = VIEW_ORDER.indexOf(targetView);
  const direction = toIdx >= fromIdx ? "forward" : "backward";

  panels.forEach(clearViewAnimClasses);
  void currentPanel.offsetWidth;
  currentPanel.classList.add(`is-leaving-${direction}`);

  document.querySelectorAll("[data-view-actions]").forEach((actions) => {
    actions.classList.remove("is-view-actions-enter", "is-view-actions-leave");
    if (
      !actions.classList?.contains?.("is-hidden") &&
      actions.dataset.viewActions !== targetView
    ) {
      actions.classList.add("is-view-actions-leave");
    }
  });

  const completeLeave = () => {
    if (seq !== viewSwitchSeq) return;
    viewLeaveTimer = 0;
    if (typeof window !== "undefined" && window.scrollY > 0) {
      window.scrollTo?.(0, 0);
    }
    applyViewState(targetView, { direction, animateEnter: true });
  };

  viewLeaveTimer = setTimeout(completeLeave, VIEW_LEAVE_MS);
}

// 左侧各栏的展开状态记在浏览器里；从没记过就保持 HTML 里默认展开的前两栏
function readPanelState() {
  try {
    const saved = JSON.parse(localStorage.getItem(PANEL_STATE_KEY) || "null");
    return saved && typeof saved === "object" ? saved : null;
  } catch {
    return null;
  }
}

function savePanelState(panels) {
  const state = {};
  panels.forEach((panel) => {
    state[panel.dataset.panel] = panel.open;
  });
  try {
    localStorage.setItem(PANEL_STATE_KEY, JSON.stringify(state));
  } catch {
    // 隐私模式等拿不到存储时，只是不记忆
  }
}

function initPanelState() {
  const panels = Array.from(document.querySelectorAll("details.panel[data-panel]"));
  const saved = readPanelState();
  panels.forEach((panel) => {
    const open = saved?.[panel.dataset.panel];
    if (typeof open === "boolean") panel.open = open;
    // 每次都按页面上所有栏的当前状态整体写入，恢复时触发的 toggle 也只会写回同样的值
    panel.addEventListener("toggle", () => savePanelState(panels));
  });
}

// 日志栏：页面滚动时贴在可视区右侧，高度实时补满到窗口底部（窄屏不处理）
function fitLogPanel() {
  const side = document.querySelector(".side-column");
  if (!side) return;
  if (window.innerWidth <= 860 || side.offsetParent === null) {
    side.classList.remove("is-fitted");
    side.style.removeProperty("height");
    return;
  }
  const top = Math.max(side.getBoundingClientRect().top, LOG_PANEL_TOP);
  side.style.height = `${Math.max(window.innerHeight - top - LOG_PANEL_GAP, 320)}px`;
  side.classList.add("is-fitted");
}

function scheduleLogFit() {
  if (logFitQueued || typeof requestAnimationFrame !== "function") return;
  logFitQueued = true;
  requestAnimationFrame(() => {
    logFitQueued = false;
    fitLogPanel();
  });
}
function initSelectArrows() {
  // 使用 mousedown 切换旋转状态（比 click 更早触发，且不会干扰下拉展开）
  document.addEventListener('mousedown', function(e) {
    const select = e.target.closest('select');
    if (!select) return;
    const wrapper = select.closest('.select-wrapper');
    if (!wrapper) return;
    // 阻止冒泡，避免外部点击监听误判
    e.stopPropagation();
    // 切换旋转状态
    wrapper.classList.toggle('arrow-rotated');
  });

  // 选择选项后关闭下拉 → 恢复旋转状态
  document.addEventListener('change', function(e) {
    const select = e.target.closest('select');
    if (!select) return;
    const wrapper = select.closest('.select-wrapper');
    if (!wrapper) return;
    wrapper.classList.remove('arrow-rotated');
  });

  // 失去焦点时恢复（键盘操作或点击外部）
  document.addEventListener('blur', function(e) {
    const select = e.target.closest('select');
    if (!select) return;
    const wrapper = select.closest('.select-wrapper');
    if (!wrapper) return;
    // 延迟检查，让浏览器先完成焦点切换
    setTimeout(() => {
      if (!select.matches(':focus')) {
        wrapper.classList.remove('arrow-rotated');
      }
    }, 10);
  }, true); // 捕获阶段

  // 点击页面空白处（非 select 区域）移除所有旋转状态
  document.addEventListener('click', function(e) {
    // 如果点击发生在 .select-wrapper 内部，则不处理（避免干扰）
    if (e.target.closest('.select-wrapper')) return;
    // 移除所有旋转类
    document.querySelectorAll('.select-wrapper.arrow-rotated').forEach(w => {
      w.classList.remove('arrow-rotated');
    });
  });
}

function injectArrowSymbol() {
  if (document.querySelector('#arrow-down')) return;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.style.display = 'none';
  const symbol = document.createElementNS('http://www.w3.org/2000/svg', 'symbol');
  symbol.id = 'arrow-down';
  symbol.setAttribute('viewBox', '0 0 10 6');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M1 1l4 4 4-4');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.5');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke-linecap', 'round');
  symbol.appendChild(path);
  svg.appendChild(symbol);
  document.body.prepend(svg);
}

// ---------------------------------------------------------------------------
// 设备信息
// ---------------------------------------------------------------------------
const DEVICE_FP_TAGS = {
  server: { tone: "ok", label: "服务器签发" },
  imported: { tone: "ok", label: "真机导入" },
};

async function loadDevice() {
  try {
    deviceInfo = await api("/api/device");
    deviceError = "";
  } catch (error) {
    deviceError = `设备信息读取失败：${error.message}`;
  }
  renderDevicePanel();
}

function deviceFpTag(info) {
  if (!info.fp) return { tone: "warn", label: "未获取" };
  return DEVICE_FP_TAGS[info.fp_source] || { tone: "warn", label: "来源不明" };
}

function formatDeviceTime(seconds) {
  const value = Number(seconds);
  if (!value) return "";
  const date = new Date(value * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function deviceFpNote(info) {
  if (!info.fp) {
    return "还没有 device_fp：请求里不会带 x-rpc-device_fp（不会拿随机值冒充），可点「向服务器申请」，或在下方导入真机的。";
  }
  if (!info.trusted_fp) {
    return "这枚 device_fp 来源不明（多半是旧版本随机生成的），下次任务会向服务器重新申请并替换；如果它是你自己填的真机值，请改用下方「导入」保留。";
  }
  const when = formatDeviceTime(info.fp_time);
  return when ? `device_fp 取得于 ${when}。` : "";
}

function renderDevicePanel() {
  const host = $("devicePanel");
  if (!host) return;
  const info = deviceInfo;
  if (!info) {
    host.innerHTML = `<p class="task-note">${escapeHtml(deviceError || "正在读取设备信息…")}</p>`;
    return;
  }
  const tag = deviceFpTag(info);
  const disabled = deviceBusy ? "disabled" : "";
  const label = (task, idle, busy) => (deviceBusy === task ? busy : idle);
  const system = info.os_version
    ? `Android ${escapeHtml(info.os_version)}${info.sdk ? ` · SDK ${escapeHtml(info.sdk)}` : ""}`
    : "-";
  host.innerHTML = `
    <div class="device-facts">
      <div class="device-fact">
        <span>设备</span>
        <div>
          <strong>${escapeHtml(info.name || info.model || "-")}</strong>
          <em class="device-tag">${info.source === "imported" ? "真机导入" : "预设机型"}</em>
          ${info.has_ua ? '<em class="device-tag ok">含真机 UA</em>' : ""}
        </div>
      </div>
      <div class="device-fact"><span>系统</span><div>${system}</div></div>
      <div class="device-fact"><span>device_id</span><code>${escapeHtml(info.id || "-")}</code></div>
      <div class="device-fact">
        <span>device_fp</span>
        <div>
          <code>${escapeHtml(info.fp || "-")}</code>
          <em class="device-tag ${tag.tone}">${tag.label}</em>
        </div>
      </div>
    </div>
    <p class="task-note">${escapeHtml(deviceFpNote(info))}</p>
    <div class="device-actions">
      <button class="ghost" type="button" data-device-action="fp" ${disabled}>
        <svg><use href="#i-refresh"></use></svg>
        <span>${label("fp", "向服务器申请 fp", "申请中…")}</span>
      </button>
      <button class="ghost" type="button" data-device-action="reset" ${disabled}>
        <svg><use href="#i-phone"></use></svg>
        <span>${label("reset", "换一台虚拟设备", "生成中…")}</span>
      </button>
    </div>
    <label class="device-import">
      <span>导入真机信息</span>
      <textarea
        id="deviceImportText"
        autocomplete="off"
        spellcheck="false"
        placeholder="粘贴米游社 App 请求的整段请求头、Copy as cURL，或含 device_id / device_fp 的 JSON"
      >${escapeHtml(deviceImportDraft)}</textarea>
    </label>
    <p class="task-note">导入的 device_id、机型、系统版本、UA 会优先于预设使用；其中的 device_fp 视为可信，不会被覆盖。</p>
    <div class="device-actions">
      <button class="primary" type="button" data-device-action="import" ${disabled}>
        <svg><use href="#i-save"></use></svg>
        <span>${label("import", "导入", "导入中…")}</span>
      </button>
    </div>
  `;
}

// 同一时间只做一件事；面板整块重绘，导入框里没提交的文字存在 deviceImportDraft 里
async function runDeviceAction(task, work) {
  if (deviceBusy) return;
  deviceBusy = task;
  renderDevicePanel();
  try {
    await work();
  } catch (error) {
    showToast(error.message);
  } finally {
    deviceBusy = "";
    renderDevicePanel();
  }
}

function requestDeviceFp() {
  return runDeviceAction("fp", async () => {
    const data = await api("/api/device/fp", { method: "POST", body: "{}" });
    deviceInfo = data.device;
    showToast("已向服务器申请到新的 device_fp");
  });
}

function importDeviceInfo() {
  const text = deviceImportDraft.trim();
  if (!text) {
    showToast("先粘贴要导入的内容");
    return Promise.resolve();
  }
  return runDeviceAction("import", async () => {
    const data = await api("/api/device/import", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    deviceInfo = data.device;
    deviceImportDraft = "";
    const changed = data.changed || [];
    showToast(changed.length ? `已导入：${changed.join("、")}` : "导入的内容与当前设备一致，没有变化");
  });
}

async function resetDevice() {
  const model = await chooseDeviceResetModel();
  if (model === null) return;
  await runDeviceAction("reset", async () => {
    const data = await api("/api/device/reset", {
      method: "POST",
      body: JSON.stringify({ model }),
    });
    deviceInfo = data.device;
    renderDevicePanel();
    // 新设备没有 fp，顺手申请；失败也不回滚，下次任务会再试
    try {
      const issued = await api("/api/device/fp", { method: "POST", body: "{}" });
      deviceInfo = issued.device;
      showToast(`已换成 ${deviceInfo.name}，并取得新的 device_fp`);
    } catch (error) {
      showToast(`已换成 ${deviceInfo.name}，但 device_fp 申请失败：${error.message}`);
    }
  });
}

// 选一台预设机型（空字符串 = 随机）；取消返回 null
function chooseDeviceResetModel() {
  const presets = deviceInfo?.presets || [];
  const current = deviceInfo?.model || "";
  return new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    overlay.innerHTML = `
      <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="deviceResetTitle">
        <div class="modal-head">
          <div>
            <h2 id="deviceResetTitle">换一台虚拟设备</h2>
            <p>会生成新的 device_id，旧的 device_fp 作废并重新申请；账号凭证不会被清除。</p>
          </div>
          <button class="ghost icon-only" type="button" data-modal-cancel title="关闭">
            <svg><use href="#i-x"></use></svg>
          </button>
        </div>
        <label>
          <span>机型</span>
          <div class="select-wrapper">
            <select id="deviceResetModel">
              <option value="">随机（从预设中任选）</option>
              ${presets
                .map(
                  (preset) =>
                    `<option value="${escapeAttr(preset.model)}">${escapeHtml(preset.label)}（Android ${escapeHtml(preset.os_version)}）${preset.model === current ? " · 当前" : ""}</option>`,
                )
                .join("")}
            </select>
            <svg class="select-arrow" width="12" height="8" aria-hidden="true">
              <use href="#arrow-down"/>
            </svg>
          </div>
        </label>
        <div class="modal-actions">
          <button class="ghost" type="button" data-modal-cancel>取消</button>
          <button class="primary" type="button" data-modal-confirm>
            <svg><use href="#i-phone"></use></svg>
            <span>确认更换</span>
          </button>
        </div>
      </div>
    `;
    document.body.insertBefore(overlay, document.querySelector(".toast"));
    const select = overlay.querySelector("#deviceResetModel");
    const finish = (value) => {
      overlay.remove();
      resolve(value);
    };
    overlay.querySelectorAll("[data-modal-cancel]").forEach((control) => {
      control.addEventListener("click", () => finish(null));
    });
    overlay
      .querySelector("[data-modal-confirm]")
      ?.addEventListener("click", () => finish(select.value));
    overlay.addEventListener("click", (event) => {
      if (event.target === overlay) finish(null);
    });
    overlay.addEventListener("keydown", (event) => {
      if (event.key === "Escape") finish(null);
    });
    select.focus();
  });
}

function bindDeviceEvents() {
  document.addEventListener("click", (event) => {
    const button = event.target?.closest?.("[data-device-action]");
    if (!button || button.disabled) return;
    const action = button.dataset.deviceAction;
    if (action === "fp") requestDeviceFp();
    else if (action === "import") importDeviceInfo();
    else if (action === "reset") resetDevice();
  });
  document.addEventListener("input", (event) => {
    if (event.target?.id === "deviceImportText") deviceImportDraft = event.target.value;
  });
}

// ---------------------------------------------------------------------------
// 版本检查与自动更新
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// 桌面设置与「启动原神」
// ---------------------------------------------------------------------------
const DESKTOP_CLOSE_BEHAVIOR_OPTIONS = [
  { value: "minimize_to_taskbar", label: "最小化到任务栏（默认）" },
  { value: "minimize_to_tray", label: "最小化到系统托盘" },
  { value: "exit", label: "直接退出程序" },
];
const DESKTOP_POST_LAUNCH_OPTIONS = [
  { value: "minimize_to_taskbar", label: "最小化到任务栏（默认）" },
  { value: "minimize_to_tray", label: "最小化到系统托盘" },
  { value: "stay_open", label: "保持窗口显示" },
];
const DESKTOP_SAVE_LABEL = "保存启动设置";
const DESKTOP_EXM_FPS_MIN = 1;
const DESKTOP_EXM_FPS_MAX = 1000;
const DESKTOP_EXM_FPS_ERROR = `帧率上限 fpsvalue 必须是 ${DESKTOP_EXM_FPS_MIN}–${DESKTOP_EXM_FPS_MAX} 的整数`;

function desktopErrorText(error, fallback = "操作失败，请稍后重试。") {
  const raw = String(error?.message ?? "").trim();
  if (!raw || /Failed to fetch|NetworkError|Load failed|fetch failed|Network request failed/i.test(raw)) {
    return fallback;
  }
  return raw;
}

// 桌面设置由 /api/desktop/settings 单独写盘；同步回内存 config，避免后续 /api/config 保存把旧值带回去。
function syncDesktopConfig(info) {
  if (!config || !info || typeof info !== "object") return;
  const closeBehavior = DESKTOP_CLOSE_BEHAVIOR_OPTIONS.some(
    (item) => item.value === info.close_behavior,
  )
    ? info.close_behavior
    : "minimize_to_taskbar";
  config.desktop = {
    ...(config.desktop || {}),
    close_behavior: closeBehavior,
    autostart: Boolean(info.autostart),
    game_path: String(info.game_path ?? ""),
  };
}

function updateLaunchButton() {
  const button = $("launchGameBtn");
  if (!button) return;
  const info = desktopInfo;
  const checking = Boolean(desktopLoading && !info);
  let disabled = Boolean(launchingGame || checking);
  let label = "启动原神";
  let title = "启动原神";
  let mode = "launch";
  if (launchingGame) {
    label = "启动中…";
    title = "正在启动原神…";
  } else if (checking) {
    label = "正在检查环境…";
    title = "正在读取桌面环境…";
  } else if (info) {
    if (info.local === false) {
      disabled = true;
      label = "仅本机可启动";
      title = "仅允许在运行 MoMoLauncher 的电脑上启动原神";
      mode = "blocked";
    } else if ((info.launch_backend_effective === "gfu" ? info.gfu_available === false : info.exm_available === false)) {
      label = "检查启动环境";
      title = info.launch_backend_effective === "gfu"
        ? "未找到 GFU（unlockfps_nc.exe），点击检查启动环境"
        : "未找到 Ex_M 启动器（loader.release.exe），点击检查启动环境";
      mode = "settings";
    } else if (info.game_path_valid === false) {
      label = "设置原神路径";
      title = info.game_path ? "原神游戏路径无效，点击重新设置" : "还没有设置原神游戏路径，点击去设置";
      mode = "settings";
    }
  }
  button.disabled = disabled;
  button.classList.toggle("is-loading", launchingGame);
  button.dataset.mode = mode;
  button.title = title;
  button.setAttribute("aria-label", title);
  const labelEl = $("launchGameLabel");
  if (labelEl) labelEl.textContent = label;
}

function ensureLaunchFeedbackDialog() {
  let layer = $("launchFeedbackLayer");
  if (layer) return layer;
  layer = document.createElement("div");
  layer.id = "launchFeedbackLayer";
  layer.className = "modal-layer launch-feedback-layer";
  layer.setAttribute("role", "presentation");
  layer.hidden = true;
  layer.innerHTML =
    '<button class="modal-scrim" id="launchFeedbackScrim" type="button" aria-label="关闭启动信息"></button>'
    + '<div class="dialog launch-feedback-dialog" role="dialog" aria-modal="true" aria-labelledby="launchFeedbackTitle" aria-describedby="launchFeedbackSub">'
    + '<div class="dialog-head"><div><div class="eyebrow">EX_M LAUNCH</div><h2 id="launchFeedbackTitle">Ex_M 启动信息</h2><p id="launchFeedbackSub">正在启动原神，请稍候…</p></div><button class="icon-btn" id="launchFeedbackClose" type="button" aria-label="关闭启动信息"><svg class="ic" width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-x"></use></svg></button></div>'
    + '<div class="launch-feedback-body" id="launchFeedbackBody" role="status" aria-live="polite" aria-busy="true"><p class="launch-feedback-empty">正在等待 Ex_M 启动信息…</p></div>'
    + '<div class="dialog-foot"><span class="muted">Ex_M 的控制台输出已转换为应用内提醒。</span><div class="btn-row"><button class="btn primary" id="launchFeedbackAck" type="button">知道了</button></div></div>'
    + "</div>";
  document.body.appendChild(layer);
  $("launchFeedbackScrim").addEventListener("click", closeLaunchFeedback);
  $("launchFeedbackClose").addEventListener("click", closeLaunchFeedback);
  $("launchFeedbackAck").addEventListener("click", closeLaunchFeedback);
  layer.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeLaunchFeedback();
    }
  });
  return layer;
}

function launchFeedbackRowsHtml(lines) {
  return lines
    .map((raw) => {
      const line = String(raw || "").trim();
      if (!line) return "";
      const sep = line.indexOf("：");
      if (sep > 0 && sep <= 16) {
        const label = line.slice(0, sep).trim();
        const value = line.slice(sep + 1).trim();
        return `<div class="launch-feedback-row"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value || "—")}</strong></div>`;
      }
      const tone = /失败|错误|异常/.test(line)
        ? " is-error"
        : /加载完成|完成|成功/.test(line)
          ? " is-done"
          : /加载中|正在|等待/.test(line)
            ? " is-loading"
            : "";
      return `<div class="launch-feedback-row is-message${tone}"><strong>${escapeHtml(line)}</strong></div>`;
    })
    .join("");
}

function renderLaunchFeedback(info) {
  const body = $("launchFeedbackBody");
  if (!body || !info || typeof info !== "object") return;
  const lines = Array.isArray(info.lines)
    ? info.lines.map((item) => String(item || "").trim()).filter(Boolean).slice(0, 24)
    : [];
  const state = String(info.state || "");
  let ready = state === "ready" || lines.some((line) => line.includes("加载完成"));
  if (launchFeedbackGameStarted && !lines.some((line) => line.includes("加载完成"))) {
    lines.push("加载完成");
    ready = true;
  }
  launchFeedbackLines = lines;
  body.innerHTML = lines.length
    ? launchFeedbackRowsHtml(lines)
    : '<p class="launch-feedback-empty">正在等待 Ex_M 启动信息…</p>';
  body.setAttribute("aria-busy", ready ? "false" : "true");
  const sub = $("launchFeedbackSub");
  if (sub) {
    sub.textContent = ready
      ? "Ex_M 已加载完成。"
      : lines.length
        ? "正在启动原神，正在读取 Ex_M 输出…"
        : "正在启动原神，请稍候…";
  }
}

function openLaunchFeedback() {
  const layer = ensureLaunchFeedbackDialog();
  if (layer.hidden) launchFeedbackReturnFocus = $("launchGameBtn") || document.activeElement;
  launchFeedbackLines = [];
  launchFeedbackGameStarted = false;
  layer.hidden = false;
  renderLaunchFeedback(null);
  const body = $("launchFeedbackBody");
  if (body) {
    body.innerHTML = '<p class="launch-feedback-empty">正在等待 Ex_M 启动信息…</p>';
    body.setAttribute("aria-busy", "true");
  }
  const sub = $("launchFeedbackSub");
  if (sub) sub.textContent = "正在启动原神，请稍候…";
  setTimeout(() => $("launchFeedbackAck")?.focus?.(), 0);
}

function stopLaunchFeedbackPolling() {
  if (launchFeedbackTimer) {
    clearTimeout(launchFeedbackTimer);
    launchFeedbackTimer = 0;
  }
  launchFeedbackSeq += 1;
}

function closeLaunchFeedback() {
  stopLaunchFeedbackPolling();
  const layer = $("launchFeedbackLayer");
  if (layer) layer.hidden = true;
  if (launchFeedbackReturnFocus?.isConnected && typeof launchFeedbackReturnFocus.focus === "function") {
    try {
      launchFeedbackReturnFocus.focus({ preventScroll: true });
    } catch {
      // 焦点恢复失败不影响启动流程
    }
  }
  launchFeedbackReturnFocus = null;
}

function startLaunchFeedbackPolling() {
  stopLaunchFeedbackPolling();
  const seq = launchFeedbackSeq;
  const startedAt = Date.now();
  const poll = async () => {
    if (seq !== launchFeedbackSeq) return;
    try {
      const data = await api("/api/desktop/launch-info", { cache: "no-store" });
      if (seq !== launchFeedbackSeq) return;
      const info = data?.launch;
      if (info) renderLaunchFeedback(info);
      if (info?.state === "ready" || launchFeedbackGameStarted) {
        launchFeedbackTimer = 0;
        return;
      }
    } catch {
      // 单次读取失败不退出；后续继续轮询到超时
    }
    if (seq !== launchFeedbackSeq) return;
    if (Date.now() - startedAt >= LAUNCH_FEEDBACK_POLL_TIMEOUT) {
      launchFeedbackTimer = 0;
      const body = $("launchFeedbackBody");
      if (body) body.setAttribute("aria-busy", "false");
      if (body && !launchFeedbackLines.length) {
        body.innerHTML =
          '<p class="launch-feedback-empty">未读取到 Ex_M 输出；游戏可能仍在启动，请稍候查看游戏窗口。</p>';
        const sub = $("launchFeedbackSub");
        if (sub) sub.textContent = "未读取到更多启动信息";
      } else {
        const sub = $("launchFeedbackSub");
        if (sub) sub.textContent = "未继续收到 Ex_M 输出，请查看游戏窗口。";
      }
      return;
    }
    launchFeedbackTimer = setTimeout(poll, LAUNCH_FEEDBACK_POLL_INTERVAL);
  };
  poll();
}

function finishLaunchFeedbackFromGameStart() {
  launchFeedbackGameStarted = true;
  const layer = $("launchFeedbackLayer");
  if (!layer || layer.hidden || !launchFeedbackLines.length) return;
  stopLaunchFeedbackPolling();
  renderLaunchFeedback({ backend: "exh", state: "ready", lines: launchFeedbackLines });
}

function stopGameStartPolling() {
  if (gameStartPollTimer) {
    clearTimeout(gameStartPollTimer);
    gameStartPollTimer = 0;
  }
  gameStartPollSeq += 1;
}

// 点击启动后轮询原神进程；检测到已启动则调用桌面壳 API 自动最小化到任务栏。
// 只在桌面窗口（有 pywebview API）中启动轮询；没有桌面 API 时不尝试最小化。
function startGameStartPolling() {
  if (!window.pywebview?.api?.minimize_window) return;
  stopGameStartPolling();
  const seq = gameStartPollSeq;
  const startedAt = Date.now();
  const poll = async () => {
    if (seq !== gameStartPollSeq) return;
    try {
      const data = await api("/api/desktop/game-status", { cache: "no-store" });
      if (seq !== gameStartPollSeq) return;
      if (data?.running) {
        gameStartPollTimer = 0;
        finishLaunchFeedbackFromGameStart();
        const behavior = desktopInfo?.post_launch_behavior || "minimize_to_taskbar";
        if (behavior === "stay_open") {
          showToast("原神已启动，窗口保持显示");
        } else {
          const message = behavior === "minimize_to_tray"
            ? "原神已启动，窗口已最小化到系统托盘"
            : "原神已启动，窗口已最小化到任务栏";
          showToast(message);
          try {
            await window.pywebview?.api?.minimize_window?.();
          } catch {
            // 最小化/隐藏失败不影响已启动的游戏；窗口保持原样
          }
        }
        return;
      }
    } catch {
      // 单次检测失败不退出，继续轮询到超时
    }
    if (Date.now() - startedAt >= GAME_START_POLL_TIMEOUT) {
      gameStartPollTimer = 0;
      return;
    }
    gameStartPollTimer = setTimeout(poll, GAME_START_POLL_INTERVAL);
  };
  gameStartPollTimer = setTimeout(poll, GAME_START_POLL_INTERVAL);
}

async function launchGame() {
  if (launchingGame) return;
  if (desktopInfo && desktopInfo.local === false) return;
  const backend = desktopInfo?.launch_backend_effective === "gfu" ? "gfu" : "exh";
  const backendReady = backend === "gfu" ? desktopInfo?.gfu_available !== false : desktopInfo?.exm_available !== false;
  if (desktopInfo && (!backendReady || desktopInfo.game_path_valid === false)) {
    switchView("settings", { animate: false });
    if (window.MomoSettings && typeof window.MomoSettings.openGroup === "function") {
      window.MomoSettings.openGroup("startup");
    }
    return;
  }
  stopGameStartPolling();
  launchingGame = true;
  updateLaunchButton();
  try {
    const response = await api("/api/desktop/launch-game", {
      method: "POST",
      body: "{}",
    });
    showToast(response?.message || "正在启动原神…");
    if (response?.backend === "exh" && response?.started !== false) {
      openLaunchFeedback();
      startLaunchFeedbackPolling();
    }
    // ShellExecute/UAC 授权返回后开始检测原神进程；启动成功后自动最小化窗口。
    startGameStartPolling();
  } catch (error) {
    stopGameStartPolling();
    showToast(`启动原神失败：${desktopErrorText(error, "请稍后重试。")}`);
  } finally {
    launchingGame = false;
    updateLaunchButton();
  }
}

function renderDesktopSettings() {
  const info = desktopInfo;
  const loading = desktopLoading;
  const editable = Boolean(info) && info.local !== false && !loading && !desktopSaving;
  const draft = desktopDraft;

  const host = $("desktopSettings");
  if (host) host.setAttribute("aria-busy", loading ? "true" : "false");

  const facts = $("desktopFacts");
  if (facts) {
    if (loading && !info) {
      facts.innerHTML = `<span class="desktop-tag">正在读取桌面信息…</span>`;
    } else if (!info) {
      facts.innerHTML = `<span class="desktop-tag warn">桌面信息不可用</span>`;
    } else {
      const tags = [];
      tags.push(
        `<span class="desktop-tag ${info.local === false ? "warn" : "ok"}">${
          info.local === false ? "仅本机可操作" : "本机可操作"
        }</span>`,
      );
      tags.push(`<span class="desktop-tag">${info.desktop_mode ? "桌面版" : "本地模式"}</span>`);
      tags.push(
        `<span class="desktop-tag ${info.exm_available ? "ok" : "warn"}">${
          info.exm_available ? "Ex_M 已就绪" : "未找到 Ex_M"
        }</span>`,
      );
      if (info.version) {
        tags.push(`<span class="desktop-tag">v${escapeHtml(String(info.version).replace(/^v/i, ""))}</span>`);
      }
      facts.innerHTML = tags.join("");
    }
  }

  const closeSelect = $("desktopCloseBehavior");
  if (closeSelect) {
    const options =
      Array.isArray(info?.close_behavior_options) && info.close_behavior_options.length
        ? info.close_behavior_options
        : DESKTOP_CLOSE_BEHAVIOR_OPTIONS;
    const signature = JSON.stringify(options.map((item) => [item.value, item.label]));
    if (closeSelect.dataset.optionsSignature !== signature) {
      closeSelect.innerHTML = options
        .map(
          (item) =>
            `<option value="${escapeAttr(item.value)}">${escapeHtml(item.label || item.value)}</option>`,
        )
        .join("");
      closeSelect.dataset.optionsSignature = signature;
    }
    const wantedClose = draft?.close_behavior ?? info?.close_behavior;
    closeSelect.value = options.some((item) => item.value === wantedClose)
      ? wantedClose
      : "minimize_to_taskbar";
    closeSelect.disabled = !editable;
  }

  const postLaunchSelect = $("desktopPostLaunchBehavior");
  if (postLaunchSelect) {
    const options =
      Array.isArray(info?.post_launch_behavior_options) && info.post_launch_behavior_options.length
        ? info.post_launch_behavior_options
        : DESKTOP_POST_LAUNCH_OPTIONS;
    const signature = JSON.stringify(options.map((item) => [item.value, item.label]));
    if (postLaunchSelect.dataset.optionsSignature !== signature) {
      postLaunchSelect.innerHTML = options
        .map(
          (item) =>
            `<option value="${escapeAttr(item.value)}">${escapeHtml(item.label || item.value)}</option>`,
        )
        .join("");
      postLaunchSelect.dataset.optionsSignature = signature;
    }
    const wantedPostLaunch = draft?.post_launch_behavior ?? info?.post_launch_behavior;
    postLaunchSelect.value = options.some((item) => item.value === wantedPostLaunch)
      ? wantedPostLaunch
      : "minimize_to_taskbar";
    postLaunchSelect.disabled = !editable;
  }

  const autoCheck = $("desktopAutostart");
  const autoHint = $("desktopAutostartHint");
  const autoSupported = Boolean(info?.autostart_supported);
  if (autoCheck) {
    autoCheck.checked = draft ? Boolean(draft.autostart) : Boolean(info?.autostart);
    autoCheck.disabled = !editable || !autoSupported;
  }
  if (autoHint) {
    autoHint.textContent = autoSupported ? "登录 Windows 后自动启动" : "安装版可用";
  }

  const gameInput = $("desktopGamePath");
  if (gameInput) {
    gameInput.value = draft ? String(draft.game_path ?? "") : String(info?.game_path ?? "");
    gameInput.disabled = !editable;
  }

  // Ex_M 启动选项：fpsvalue / ndither / hideuid（直接读写 Release/config）
  const exm = info?.exm_options && typeof info.exm_options === "object" ? info.exm_options : null;
  const exmEditable = editable && Boolean(info?.exm_config_available) && Boolean(exm);
  const fpsInput = $("desktopExmFps");
  if (fpsInput) {
    const storedFps =
      exm?.fpsvalue === null || exm?.fpsvalue === undefined ? "" : String(exm.fpsvalue);
    fpsInput.value = draft ? String(draft.exm_fpsvalue ?? "") : storedFps;
    fpsInput.disabled = !exmEditable;
  }
  const nditherInput = $("desktopExmNdither");
  if (nditherInput) {
    nditherInput.checked = draft ? Boolean(draft.exm_ndither) : Boolean(exm?.ndither);
    nditherInput.disabled = !exmEditable;
  }
  const hideuidInput = $("desktopExmHideuid");
  if (hideuidInput) {
    hideuidInput.checked = draft ? Boolean(draft.exm_hideuid) : Boolean(exm?.hideuid);
    hideuidInput.disabled = !exmEditable;
  }
  const exmOptionsHint = $("desktopExmOptionsHint");
  if (exmOptionsHint) {
    let text = "修改后写入 Ex_M 的 config，下次启动原神时生效（游戏运行中不会立即生效）；其它配置行与注释保持不变。";
    let tone = "";
    if (loading && !info) {
      text = "正在读取 Ex_M 启动选项…";
    } else if (!info) {
      text = "Ex_M 启动选项暂不可用，请重新读取桌面信息。";
      tone = "warn";
    } else if (info.local === false) {
      text = "仅可在运行 MoMoLauncher 的电脑上修改 Ex_M 启动选项。";
      tone = "warn";
    } else if (!info.exm_available) {
      text = "未找到 Ex_M 启动器，暂不能修改启动选项。";
      tone = "warn";
    } else if (!info.exm_config_available) {
      text = "未找到 Ex_M 配置文件（Release/config），启动选项暂不可修改。";
      tone = "warn";
    } else if (!exm) {
      text = "Ex_M 配置文件暂时无法读取，请重新读取后再试。";
      tone = "warn";
    }
    exmOptionsHint.textContent = text;
    exmOptionsHint.className = `desktop-exm-options-note${tone ? ` ${tone}` : ""}`;
  }

  const exmNote = $("desktopExmState");
  if (exmNote) {
    let text = "Ex_M 状态未知，请重新读取桌面信息。";
    if (loading && !info) text = "正在读取 Ex_M 状态…";
    else if (info?.exm_available) {
      text = `Ex_M 启动器已就绪：${info.exm_loader || "loader.release.exe"}`;
    } else if (info) {
      text = `未找到 Ex_M 启动器（${info.exm_loader || "loader.release.exe"}）：「启动原神」暂不可用，请确认安装包完整。`;
    }
    exmNote.textContent = text;
    exmNote.className = `desktop-exm-note${info ? (info.exm_available ? " ok" : " warn") : ""}`;
  }

  const saveBtn = $("desktopSaveBtn");
  if (saveBtn) {
    saveBtn.disabled = !editable;
    saveBtn.classList.toggle("is-loading", desktopSaving);
    saveBtn.title = info?.local === false ? "仅允许本机修改启动设置" : "保存启动设置";
    const label = $("desktopSaveLabel");
    if (label) label.textContent = desktopSaving ? "保存中…" : DESKTOP_SAVE_LABEL;
  }

  const retryBtn = $("desktopRetryBtn");
  if (retryBtn) retryBtn.disabled = loading || desktopSaving;

  const statusEl = $("desktopStatus");
  if (statusEl) {
    let message = "";
    let tone = "";
    if (loading && !info) {
      message = "正在读取桌面设置…";
    } else if (desktopLoadError) {
      message = `读取桌面设置失败：${desktopLoadError}`;
      tone = "error";
    } else if (desktopSaveMessage?.text) {
      message = desktopSaveMessage.text;
      tone = desktopSaveMessage.tone || "";
    } else if (info?.local === false) {
      message = "当前不是本机访问：桌面设置与「启动原神」仅可在运行 MoMoLauncher 的电脑上操作。";
      tone = "warn";
    }
    statusEl.textContent = message;
    statusEl.className = `desktop-status${tone ? ` ${tone}` : ""}${message ? "" : " is-hidden"}`;
  }
}

async function loadDesktopInfo() {
  const seq = ++desktopInfoSeq;
  desktopLoading = true;
  desktopLoadError = "";
  desktopSaveMessage = { tone: "", text: "" };
  desktopDraft = null;
  renderDesktopSettings();
  updateLaunchButton();
  try {
    const data = await api("/api/desktop/info");
    if (seq !== desktopInfoSeq) return;
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("服务返回的桌面信息格式异常");
    }
    desktopInfo = data;
    desktopLoading = false;
    desktopLoadError = "";
    syncDesktopConfig(desktopInfo);
    renderDesktopSettings();
    updateLaunchButton();
    momoEmit("momo:desktop", desktopInfo);
  } catch (error) {
    if (seq !== desktopInfoSeq) return;
    desktopLoading = false;
    desktopLoadError = desktopErrorText(error, "无法连接本地服务，请稍后重试。");
    renderDesktopSettings();
    updateLaunchButton();
    momoEmit("momo:desktop", desktopInfo);
  }
}

async function saveDesktopSettings() {
  if (desktopSaving || desktopLoading) return false;
  if (!desktopInfo) {
    desktopSaveMessage = { tone: "error", text: "桌面信息尚未加载，请先点「重新读取」。" };
    renderDesktopSettings();
    return false;
  }
  if (desktopInfo.local === false) {
    desktopSaveMessage = { tone: "warn", text: "当前不是本机访问：桌面设置仅可在运行 MoMoLauncher 的电脑上修改。" };
    renderDesktopSettings();
    return false;
  }
  const closeValue = String($("desktopCloseBehavior")?.value || "");
  const autoValue = Boolean($("desktopAutostart")?.checked);
  const originalPath = String(desktopInfo.game_path ?? "").trim();
  const nextPath = String($("desktopGamePath")?.value ?? "").trim();
  const exmFpsValue = String($("desktopExmFps")?.value ?? "").trim();
  const exmNditherValue = $("desktopExmNdither")?.checked ? 1 : 0;
  const exmHideuidValue = $("desktopExmHideuid")?.checked ? 1 : 0;
  const launchBackendValue = String($("desktopLaunchBackend")?.value || "").trim();
  const gfuFpsValue = String($("desktopGfuFps")?.value ?? "").trim();
  const postLaunchValue = String($("desktopPostLaunchBehavior")?.value || "").trim();
  const draftSnapshot = {
    close_behavior: closeValue,
    post_launch_behavior: postLaunchValue,
    autostart: autoValue,
    game_path: String($("desktopGamePath")?.value ?? ""),
    exm_fpsvalue: exmFpsValue,
    exm_ndither: Boolean(exmNditherValue),
    exm_hideuid: Boolean(exmHideuidValue),
    launch_backend: launchBackendValue,
    gfu_fps: gfuFpsValue,
  };
  const failValidation = (text) => {
    desktopDraft = draftSnapshot;
    desktopSaveMessage = { tone: "error", text };
    renderDesktopSettings();
    showToast(text);
  };

  // 只提交实际改动的字段：未改动的 game_path / Ex_M 选项不发送，避免空值/旧值被后端校验拒绝。
  const payload = {};
  if (closeValue && closeValue !== String(desktopInfo.close_behavior || "")) {
    payload.close_behavior = closeValue;
  }
  const originalPostLaunch = String(desktopInfo.post_launch_behavior || "minimize_to_taskbar");
  if (postLaunchValue && postLaunchValue !== originalPostLaunch) {
    if (!["minimize_to_taskbar", "minimize_to_tray", "stay_open"].includes(postLaunchValue)) {
      failValidation("游戏启动后行为取值无效");
      return false;
    }
    payload.post_launch_behavior = postLaunchValue;
  }
  if (desktopInfo.autostart_supported) {
    if (autoValue !== Boolean(desktopInfo.autostart)) payload.autostart = autoValue;
  }
  if (nextPath !== originalPath) payload.game_path = nextPath;
  const originalBackend = String(desktopInfo.launch_backend_preference || "exh");
  if (launchBackendValue && launchBackendValue !== originalBackend) {
    if (!["exh", "gfu"].includes(launchBackendValue)) {
      failValidation("启动器只能是 Ex_M 或 GFU");
      return false;
    }
    payload.launch_backend = launchBackendValue;
  }
  const originalGfuFps = Number(desktopInfo.gfu_fps == null ? 120 : desktopInfo.gfu_fps);
  if (gfuFpsValue !== "" && Number(gfuFpsValue) !== originalGfuFps) {
    if (!/^\d+$/.test(gfuFpsValue) || Number(gfuFpsValue) < 1 || Number(gfuFpsValue) > 1000) {
      failValidation("GFU 帧率上限必须是 1–1000 的整数");
      return false;
    }
    payload.gfu_fps = Number(gfuFpsValue);
  }
  const exmInfo =
    desktopInfo.exm_options && typeof desktopInfo.exm_options === "object" ? desktopInfo.exm_options : null;
  if (desktopInfo.exm_config_available && exmInfo) {
    const exmUpdates = {};
    const originalFps =
      exmInfo.fpsvalue === null || exmInfo.fpsvalue === undefined ? "" : String(exmInfo.fpsvalue);
    if (exmFpsValue !== originalFps) {
      if (!/^\d+$/.test(exmFpsValue)) {
        failValidation(DESKTOP_EXM_FPS_ERROR);
        return false;
      }
      const fpsNumber = Number(exmFpsValue);
      if (!Number.isInteger(fpsNumber) || fpsNumber < DESKTOP_EXM_FPS_MIN || fpsNumber > DESKTOP_EXM_FPS_MAX) {
        failValidation(DESKTOP_EXM_FPS_ERROR);
        return false;
      }
      exmUpdates.fpsvalue = fpsNumber;
    }
    // config 中缺失的开关不强行补写；用户主动开启时才写入 1，已有值则仅在勾选状态变化时写回。
    if (exmInfo.ndither === null || exmInfo.ndither === undefined) {
      if (exmNditherValue === 1) exmUpdates.ndither = 1;
    } else if (exmNditherValue !== Number(exmInfo.ndither)) {
      exmUpdates.ndither = exmNditherValue;
    }
    if (exmInfo.hideuid === null || exmInfo.hideuid === undefined) {
      if (exmHideuidValue === 1) exmUpdates.hideuid = 1;
    } else if (exmHideuidValue !== Number(exmInfo.hideuid)) {
      exmUpdates.hideuid = exmHideuidValue;
    }
    if (Object.keys(exmUpdates).length) payload.exm_options = exmUpdates;
  }
  if (!Object.keys(payload).length) {
    desktopSaveMessage = { tone: "ok", text: "没有需要保存的改动。" };
    renderDesktopSettings();
    showToast("没有需要保存的改动");
    return true;
  }
  desktopSaving = true;
  desktopSaveMessage = { tone: "", text: "" };
  desktopDraft = draftSnapshot;
  renderDesktopSettings();
  try {
    const data = await api("/api/desktop/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (data && typeof data === "object" && "close_behavior" in data && "exm_available" in data) {
      desktopInfo = data;
      syncDesktopConfig(desktopInfo);
    } else {
      await loadDesktopInfo();
      if (desktopLoadError) throw new Error(desktopLoadError);
    }
    desktopSaving = false;
    desktopDraft = null;
    desktopSaveMessage = { tone: "ok", text: "桌面设置已保存" };
    renderDesktopSettings();
    updateLaunchButton();
    momoEmit("momo:desktop", desktopInfo);
    showToast("桌面设置已保存");
    return true;
  } catch (error) {
    desktopSaving = false;
    desktopSaveMessage = { tone: "error", text: desktopErrorText(error, "保存失败，请稍后重试。") };
    renderDesktopSettings();
    updateLaunchButton();
    momoEmit("momo:desktop", desktopInfo);
    showToast(desktopSaveMessage.text);
    return false;
  }
}

function hasUnsavedDesktopChanges() {
  const info = desktopInfo;
  if (!info || info.local === false || desktopLoading || desktopSaving) return false;
  const diff = (id, baseline) => {
    const el = $(id);
    return Boolean(el) && String(el.value ?? "").trim() !== String(baseline ?? "").trim();
  };
  if (diff("desktopCloseBehavior", info.close_behavior || "minimize_to_taskbar")) return true;
  if (diff("desktopPostLaunchBehavior", info.post_launch_behavior || "minimize_to_taskbar")) return true;
  const auto = $("desktopAutostart");
  if (auto && info.autostart_supported && Boolean(auto.checked) !== Boolean(info.autostart)) return true;
  const pathInput = $("desktopGamePath");
  if (pathInput && String(pathInput.value ?? "").trim() !== String(info.game_path ?? "").trim()) return true;
  if (diff("desktopLaunchBackend", info.launch_backend_preference || "exh")) return true;
  if (diff("desktopGfuFps", info.gfu_fps == null ? 120 : info.gfu_fps)) return true;
  const exm = info.exm_options && typeof info.exm_options === "object" ? info.exm_options : null;
  if (info.exm_config_available && exm) {
    const baseFps = exm.fpsvalue === null || exm.fpsvalue === undefined ? "" : String(exm.fpsvalue);
    const fpsInput = $("desktopExmFps");
    if (fpsInput && String(fpsInput.value ?? "").trim() !== baseFps) return true;
    const ndither = $("desktopExmNdither");
    if (ndither && Boolean(ndither.checked) !== Boolean(Number(exm.ndither) === 1)) return true;
    const hideuid = $("desktopExmHideuid");
    if (hideuid && Boolean(hideuid.checked) !== Boolean(Number(exm.hideuid) === 1)) return true;
  }
  return false;
}

function ensureUnsavedSettingsDialog() {
  let layer = $("unsavedSettingsDialog");
  if (layer) return layer;
  layer = document.createElement("div");
  layer.id = "unsavedSettingsDialog";
  layer.className = "modal-layer unsaved-settings-dialog-layer";
  layer.setAttribute("role", "presentation");
  layer.hidden = true;
  layer.innerHTML = '<button class="modal-scrim" id="unsavedSettingsScrim" type="button" aria-label="取消切换"></button>'
    + '<div class="dialog unsaved-settings-dialog" role="dialog" aria-modal="true" aria-labelledby="unsavedSettingsTitle">'
    + '<div class="dialog-head"><div><div class="eyebrow">UNSAVED CHANGES</div><h2 id="unsavedSettingsTitle">有未保存的设置更改</h2><p>启动或窗口设置已修改，但还没有保存。</p></div><button class="icon-btn" id="unsavedSettingsClose" type="button" aria-label="取消"><svg class="ic" width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-x"></use></svg></button></div>'
    + '<div class="unsaved-settings-body"><p>切换前要如何处理这些更改？</p></div>'
    + '<div class="dialog-foot"><span class="muted">选择「全部应用」会保存当前所有已修改的设置。</span><div class="btn-row"><button class="btn ghost" id="unsavedSettingsCancel" type="button">取消</button><button class="btn ghost" id="unsavedSettingsDiscard" type="button">放弃更改</button><button class="btn primary" id="unsavedSettingsApply" type="button">全部应用</button></div></div></div>';
  document.body.appendChild(layer);
  $("unsavedSettingsScrim").addEventListener("click", () => finishUnsavedSettingsDialog("cancel"));
  $("unsavedSettingsClose").addEventListener("click", () => finishUnsavedSettingsDialog("cancel"));
  $("unsavedSettingsCancel").addEventListener("click", () => finishUnsavedSettingsDialog("cancel"));
  $("unsavedSettingsDiscard").addEventListener("click", () => finishUnsavedSettingsDialog("discard"));
  $("unsavedSettingsApply").addEventListener("click", () => finishUnsavedSettingsDialog("apply"));
  layer.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); finishUnsavedSettingsDialog("cancel"); }
  });
  return layer;
}

function finishUnsavedSettingsDialog(action) {
  const layer = $("unsavedSettingsDialog");
  if (layer) layer.hidden = true;
  const resolve = unsavedSettingsDialogResolve;
  unsavedSettingsDialogResolve = null;
  if (unsavedSettingsReturnFocus && unsavedSettingsReturnFocus.isConnected && typeof unsavedSettingsReturnFocus.focus === "function") {
    try { unsavedSettingsReturnFocus.focus({ preventScroll: true }); } catch {}
  }
  if (resolve) resolve(action);
}

function guardUnsavedDesktopChanges() {
  if (!hasUnsavedDesktopChanges()) return Promise.resolve(true);
  if (unsavedSettingsDialogPromise) return unsavedSettingsDialogPromise;
  ensureUnsavedSettingsDialog();
  unsavedSettingsReturnFocus = document.activeElement;
  const dialogPromise = new Promise((resolve) => {
    unsavedSettingsDialogResolve = resolve;
  });
  unsavedSettingsDialogPromise = dialogPromise.then(async (action) => {
    if (action === "apply") return await saveDesktopSettings();
    if (action === "discard") {
      await loadDesktopInfo();
      return true;
    }
    return false;
  }).finally(() => {
    unsavedSettingsDialogPromise = null;
    unsavedSettingsReturnFocus = null;
    unsavedSettingsDialogResolve = null;
  });
  const layer = $("unsavedSettingsDialog");
  if (layer) layer.hidden = false;
  setTimeout(() => $("unsavedSettingsApply")?.focus?.(), 0);
  return unsavedSettingsDialogPromise;
}

function bindDesktopEvents() {
  $("launchGameBtn")?.addEventListener("click", () => {
    launchGame();
  });
  $("desktopSaveBtn")?.addEventListener("click", () => {
    saveDesktopSettings();
  });
  $("desktopRetryBtn")?.addEventListener("click", () => {
    loadDesktopInfo();
  });
  $("desktopSettings")?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && ["desktopGamePath", "desktopExmFps"].includes(event.target?.id)) {
      event.preventDefault();
      saveDesktopSettings();
    }
  });
  renderDesktopSettings();
  updateLaunchButton();
}

// ---------------------------------------------------------------------------
// 版本检查与 GitHub Release 下载提示
// ---------------------------------------------------------------------------
function normalizedUpdateInterval(value) {
  const raw = Number(value);
  return Number.isFinite(raw) && raw >= 1 ? Math.min(168, Math.round(raw)) : 6;
}

function formatIsoTime(isoText) {
  const text = String(isoText || "").trim();
  if (!text) return "";
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function updateVersionText(version) {
  const text = String(version ?? "").trim();
  if (!text) return "-";
  return /^v/i.test(text) ? text : `v${text}`;
}

function updateReleaseKey(check) {
  return String(check?.latest || check?.release_name || check?.html_url || check?.release_url || "").trim();
}

function updateDownloadUrl() {
  const check = updateState?.check;
  return String(
    check?.download_url ||
      check?.release_url ||
      check?.html_url ||
      updateState?.release_url ||
      GITHUB_RELEASE_URL,
  ).trim();
}

// ---------------------------------------------------------------------------
// 安装版一键更新：仅安装版 + 新版安装包 + 校验文件齐全时可用
// ---------------------------------------------------------------------------
const UPDATE_INSTALL_POLL_INTERVAL = 700;
const UPDATE_INSTALL_EXIT_MAX_FAILURES = 85; // 约 60 秒；应用退出后轮询失败不再报错
const UPDATE_INSTALL_ACTIVE = new Set(["downloading", "cancelling", "verifying", "installing", "restarting"]);

function updateInstallEligible() {
  const state = updateState;
  const check = state?.check || null;
  const downloadUrl = String(check?.download_url || "").trim();
  return Boolean(
    check?.has_update &&
      state?.install_supported &&
      downloadUrl.toLowerCase().endsWith(".exe") &&
      String(check?.checksum_url || "").trim(),
  );
}

function extractUpdateInstall(payload) {
  if (!payload || typeof payload !== "object") return null;
  if (payload.install && typeof payload.install === "object") return { ...payload.install };
  const { ok: _ok, ...rest } = payload;
  return rest;
}

function normalizedUpdateInstall(raw) {
  const data = raw && typeof raw === "object" ? raw : {};
  const progress = Number(data.progress);
  const downloaded = Number(data.downloaded);
  const total = Number(data.total);
  return {
    status: String(data.status || "idle").trim() || "idle",
    latest: String(data.latest || "").trim(),
    progress: Number.isFinite(progress) ? Math.max(0, Math.min(100, Math.round(progress))) : 0,
    downloaded: Number.isFinite(downloaded) ? Math.max(0, downloaded) : 0,
    total: Number.isFinite(total) ? Math.max(0, total) : 0,
    message: String(data.message || "").trim(),
    error: String(data.error || "").trim(),
  };
}

function updateInstallIsActive() {
  if (updateInstallExitPending) return true;
  return UPDATE_INSTALL_ACTIVE.has(normalizedUpdateInstall(updateState?.install).status);
}

function updateInstallHasError() {
  if (updateInstallExitPending) return false;
  return normalizedUpdateInstall(updateState?.install).status === "error";
}

function formatInstallMegabytes(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return "";
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function updateInstallProgress(install) {
  if (install.status === "downloading" || install.status === "cancelling") return install.progress;
  if (install.status === "verifying" || install.status === "installing" || install.status === "restarting") return 100;
  return 0;
}

function updateInstallSummaryText() {
  const install = normalizedUpdateInstall(updateState?.install);
  if (updateInstallExitPending || install.status === "restarting" || install.status === "installing") {
    return "正在安装并重启…";
  }
  if (install.status === "cancelling") return "正在取消下载…";
  if (install.status === "verifying") return "正在校验更新安装包…";
  if (install.status === "downloading") {
    return install.progress > 0 ? `正在下载更新 ${install.progress}%…` : "正在准备下载更新…";
  }
  return "正在一键更新…";
}

function updateInstallDownloadCopy(install) {
  const downloaded = formatInstallMegabytes(install.downloaded);
  const total = formatInstallMegabytes(install.total);
  let metrics = "";
  if (downloaded) metrics = total ? `已下载 ${downloaded} / ${total}` : `已下载 ${downloaded}`;
  else if (total) metrics = `安装包大小 ${total}`;
  let detail = install.message || (metrics ? "正在下载更新包…" : "正在准备下载…");
  if (metrics && /MB/i.test(detail)) metrics = "";
  return { metrics, detail };
}

// 轮询时仅更新下载卡片的进度与文字，保留处于焦点/点击中的取消按钮节点。
function patchUpdateInstallDownloadDom(install) {
  const card = document.querySelector("#updatePanel .update-install.is-downloading");
  if (!card) return false;
  const percent = updateInstallProgress(install);
  const { metrics, detail } = updateInstallDownloadCopy(install);
  const badge = card.querySelector(".update-install-badge");
  if (badge) badge.textContent = `${percent}%`;
  const bar = card.querySelector(".update-progress");
  if (bar) {
    bar.setAttribute("aria-valuenow", String(percent));
    bar.setAttribute("aria-valuetext", detail);
    const fill = bar.querySelector("span");
    if (fill) fill.style.width = `${percent}%`;
  }
  const copy = card.querySelector(".update-install-copy");
  if (copy) {
    copy.innerHTML = `${metrics ? `<p class="update-install-metrics">${escapeHtml(metrics)}</p>` : ""}<p class="update-install-detail">${escapeHtml(detail)}</p>`;
  }
  return true;
}

function updateInstallStatusHtml() {
  const raw = updateState?.install;
  const hasState = raw && typeof raw === "object";
  if (!hasState && updateBusy !== "install") return "";
  const install = normalizedUpdateInstall(raw);
  const exitPending = Boolean(updateInstallExitPending && install.status !== "error");
  let status = install.status;
  if (!hasState) status = "downloading";
  else if (exitPending) status = "installing";
  const isError = status === "error" && !exitPending;
  if (!UPDATE_INSTALL_ACTIVE.has(status) && !isError) return "";
  const isExit = exitPending || status === "restarting";
  const percent = updateInstallProgress({ ...install, status: isExit ? "restarting" : status });
  let heading = "一键更新";
  let badge = "";
  let detail = "";
  let metrics = "";
  let cancelHtml = "";
  if (isError) {
    heading = "一键更新未完成";
    badge = "可重试";
    detail = install.error || install.message || "一键更新失败，请重试或前往下载。";
  } else if (isExit) {
    heading = "正在安装并重启";
    badge = "即将重启";
    detail = "正在安装并重启…";
  } else if (status === "installing") {
    heading = "正在安装更新";
    badge = "安装中";
    detail = install.message || "正在安装更新，应用即将退出并重启…";
  } else if (status === "verifying") {
    heading = "正在校验安装包";
    badge = "校验中";
    detail = install.message || "正在校验安装包 SHA-256…";
  } else if (status === "cancelling") {
    heading = "正在取消下载";
    badge = `${percent}%`;
    detail = install.message || "正在取消下载…";
  } else {
    heading = "正在下载更新包";
    badge = `${percent}%`;
    ({ metrics, detail } = updateInstallDownloadCopy(install));
    const cancelBlocked = updateInstallCancelPending || updateInstallStarting;
    const cancelLabel = updateInstallCancelPending ? "正在取消…" : updateInstallStarting ? "正在准备…" : "取消下载";
    cancelHtml = `<button class="ghost update-install-cancel${updateInstallCancelPending ? " is-loading" : ""}" type="button" data-update-action="cancel-install" ${cancelBlocked ? "disabled" : ""}>
        <svg><use href="#i-x"></use></svg>
        <span>${cancelLabel}</span>
      </button>`;
  }
  return `<div class="update-install is-${escapeAttr(isError ? "error" : isExit ? "restarting" : status)}" role="status" aria-live="polite">
      <div class="update-install-head">
        <strong>${escapeHtml(heading)}</strong>
        <span class="update-install-badge">${escapeHtml(badge)}</span>
      </div>
      ${
        isError
          ? ""
          : `<div class="update-progress" role="progressbar" aria-label="一键更新进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}" aria-valuetext="${escapeAttr(detail)}"><span style="width:${percent}%"></span></div>`
      }
      <div class="update-install-foot">
        <div class="update-install-copy">
          ${metrics ? `<p class="update-install-metrics">${escapeHtml(metrics)}</p>` : ""}
          <p class="update-install-detail">${escapeHtml(detail)}</p>
        </div>
        ${cancelHtml}
      </div>
    </div>`;
}

function stopUpdateInstallPolling() {
  if (updateInstallPollTimer) {
    clearInterval(updateInstallPollTimer);
    updateInstallPollTimer = 0;
  }
  updateInstallPollInFlight = false;
}

function startUpdateInstallPolling() {
  if (updateInstallPollTimer) return;
  updateInstallPollFailures = 0;
  updateInstallPollTimer = setInterval(() => {
    pollUpdateInstallStatus();
  }, UPDATE_INSTALL_POLL_INTERVAL);
}

async function pollUpdateInstallStatus() {
  if (updateInstallPollInFlight) return;
  const pollEpoch = updateInstallRequestEpoch;
  updateInstallPollInFlight = true;
  try {
    const data = await api("/api/update/install-status");
    if (pollEpoch !== updateInstallRequestEpoch || updateInstallCancelPending) return;
    updateInstallPollFailures = 0;
    updateInstallExitPending = false;
    const install = extractUpdateInstall(data);
    if (install) {
      updateState = { ...(updateState || {}), install };
    }
    const normalized = normalizedUpdateInstall(install);
    if (normalized.status === "error") {
      stopUpdateInstallPolling();
      if (updateBusy === "install") updateBusy = "";
      renderUpdatePanel();
      updateTopbarBadge();
      showToast(`一键更新失败：${normalized.error || normalized.message || "请重试或前往下载"}`);
    } else if (normalized.status === "restarting") {
      stopUpdateInstallPolling();
      renderUpdatePanel();
      updateTopbarBadge();
    } else if (!UPDATE_INSTALL_ACTIVE.has(normalized.status)) {
      stopUpdateInstallPolling();
      if (updateBusy === "install") updateBusy = "";
      renderUpdatePanel();
      updateTopbarBadge();
    } else {
      const patched = normalized.status === "downloading" && patchUpdateInstallDownloadDom(normalized);
      if (!patched) renderUpdatePanel();
      updateTopbarBadge();
    }
  } catch {
    if (pollEpoch !== updateInstallRequestEpoch || updateInstallCancelPending) return;
    // 应用退出执行安装时，安装状态轮询会连接失败；这不是安装失败，不要弹错误/写 error 状态。
    updateInstallPollFailures += 1;
    updateInstallExitPending = true;
    updateInstallPollInFlight = false;
    renderUpdatePanel();
    updateTopbarBadge();
    if (updateInstallPollFailures >= UPDATE_INSTALL_EXIT_MAX_FAILURES) {
      stopUpdateInstallPolling();
    }
    return;
  } finally {
    updateInstallPollInFlight = false;
  }
}

function syncUpdateInstallPollingFromState() {
  const install = normalizedUpdateInstall(updateState?.install);
  if (["downloading", "cancelling", "verifying", "installing"].includes(install.status)) {
    if (!updateInstallPollTimer) startUpdateInstallPolling();
  } else if (install.status === "restarting" || install.status === "error" || install.status === "cancelled") {
    stopUpdateInstallPolling();
    if (
      (install.status === "error" && updateBusy === "install" && !updateInstallExitPending) ||
      install.status === "cancelled"
    ) {
      updateBusy = "";
    }
  }
}

async function startUpdateInstall() {
  if (updateBusy || updateState?.checking) return;
  if (!updateInstallEligible() || updateInstallIsActive()) return;
  updateBusy = "install";
  updateInstallStarting = true;
  updateInstallCancelPending = false;
  updateInstallRequestEpoch += 1;
  updateInstallExitPending = false;
  updateInstallPollFailures = 0;
  stopUpdateStatusPolling();
  updateState = {
    ...(updateState || {}),
    install: {
      ...(updateState?.install && typeof updateState.install === "object" ? updateState.install : {}),
      status: "downloading",
      latest: updateState?.check?.latest || updateState?.install?.latest || "",
      progress: 0,
      downloaded: 0,
      total: 0,
      message: "正在准备一键更新…",
      error: "",
    },
  };
  renderUpdatePanel();
  updateTopbarBadge();
  try {
    const data = await api("/api/update/install", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const responseInstall = extractUpdateInstall(data);
    const previous = updateState?.install && typeof updateState.install === "object" ? updateState.install : {};
    const next = { ...previous, ...(responseInstall || {}) };
    if (!next.status) next.status = "downloading";
    updateState = { ...(updateState || {}), install: next };
    updateInstallExitPending = false;
    const status = normalizedUpdateInstall(next).status;
    if (status === "error") {
      updateBusy = "";
      stopUpdateInstallPolling();
      renderUpdatePanel();
      updateTopbarBadge();
      showToast(`一键更新失败：${next.error || next.message || "请重试或前往下载"}`);
      return;
    }
    renderUpdatePanel();
    updateTopbarBadge();
    if (UPDATE_INSTALL_ACTIVE.has(status) || status === "idle") startUpdateInstallPolling();
  } catch (error) {
    if (error?.status) {
      // 明确的 HTTP 4xx/409：后端拒绝了安装请求（例如非本机、无更新、校验不满足），显示错误并允许重试。
      updateBusy = "";
      updateInstallExitPending = false;
      stopUpdateInstallPolling();
      const message = desktopErrorText(error, "启动一键更新失败，请重试或前往下载。");
      updateState = {
        ...(updateState || {}),
        install: {
          ...(updateState?.install && typeof updateState.install === "object" ? updateState.install : {}),
          status: "error",
          error: message,
          message,
        },
      };
      renderUpdatePanel();
      updateTopbarBadge();
      showToast(`一键更新失败：${message}`);
      return;
    }
    // 网络层失败：可能安装器已接管并让应用退出；不误报错误，继续轮询安装状态。
    updateInstallExitPending = true;
    renderUpdatePanel();
    updateTopbarBadge();
    startUpdateInstallPolling();
  } finally {
    updateInstallStarting = false;
    renderUpdatePanel();
    updateTopbarBadge();
  }
}

async function cancelUpdateInstall() {
  if (updateInstallCancelPending || updateInstallStarting) return;
  const current = normalizedUpdateInstall(updateState?.install);
  if (current.status !== "downloading") return;
  updateInstallCancelPending = true;
  updateInstallRequestEpoch += 1;
  renderUpdatePanel();
  updateTopbarBadge();
  let shouldRefresh = false;
  try {
    const data = await api("/api/update/install/cancel", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const responseInstall = extractUpdateInstall(data);
    if (responseInstall) {
      updateState = {
        ...(updateState || {}),
        install: {
          ...(updateState?.install && typeof updateState.install === "object" ? updateState.install : {}),
          ...responseInstall,
        },
      };
    }
    const next = normalizedUpdateInstall(updateState?.install);
    updateInstallExitPending = false;
    if (next.status === "cancelled" || !UPDATE_INSTALL_ACTIVE.has(next.status)) {
      stopUpdateInstallPolling();
      if (updateBusy === "install") updateBusy = "";
    }
    if (next.status === "cancelled" || next.status === "cancelling") {
      showToast("已取消下载更新包");
    }
  } catch (error) {
    showToast(desktopErrorText(error, "取消下载失败，请稍后重试。"));
    shouldRefresh = true;
  } finally {
    updateInstallCancelPending = false;
    updateInstallRequestEpoch += 1;
    renderUpdatePanel();
    updateTopbarBadge();
  }
  if (shouldRefresh) await pollUpdateInstallStatus();
}

// 外部链接：桌面壳提供 pywebview.api.open_external 时优先走它，否则在新标签页打开。
function openExternal(url) {
  const target = String(url || "").trim();
  if (!/^https?:\/\//i.test(target)) return false;
  try {
    const bridge = typeof window !== "undefined" ? window.pywebview?.api?.open_external : null;
    if (typeof bridge === "function") {
      const result = bridge(target);
      if (result && typeof result.catch === "function") {
        result.catch(() => showToast(`无法打开链接，请手动访问：${target}`));
      }
      return true;
    }
    if (typeof window !== "undefined" && typeof window.open === "function") {
      window.open(target, "_blank", "noopener");
      return true;
    }
  } catch {
    // 回退到提示手动打开
  }
  showToast(`请手动在浏览器打开：${target}`);
  return false;
}

function openUpdateDownload() {
  openExternal(updateDownloadUrl());
}

function bindExternalLinks() {
  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    const link = event.target?.closest?.('a[href^="http://"], a[href^="https://"]');
    if (!link) return;
    event.preventDefault();
    openExternal(link.href);
  });
}

function readDismissedUpdateRelease() {
  try {
    return typeof localStorage !== "undefined"
      ? String(localStorage.getItem(UPDATE_BANNER_DISMISS_KEY) || "").trim()
      : "";
  } catch {
    return "";
  }
}

function writeDismissedUpdateRelease(key) {
  try {
    if (typeof localStorage !== "undefined") {
      if (key) localStorage.setItem(UPDATE_BANNER_DISMISS_KEY, String(key));
      else localStorage.removeItem(UPDATE_BANNER_DISMISS_KEY);
    }
  } catch {
    // 无痕模式或存储受限时忽略
  }
}

function updateReminderBanner() {
  const banner = $("updateBanner");
  if (!banner) return;
  const check = updateState?.check || null;
  const hasUpdate = Boolean(check?.has_update);
  const releaseKey = updateReleaseKey(check);
  const shouldShow = hasUpdate && (!releaseKey || readDismissedUpdateRelease() !== releaseKey);
  banner.classList.toggle("is-hidden", !shouldShow);
  const miniBanner = $("updateMiniBanner");
  if (miniBanner) {
    miniBanner.classList.toggle("is-hidden", !shouldShow);
    if (shouldShow) {
      const miniTitle = $("updateMiniBannerTitle");
      const miniDesc = $("updateMiniBannerDesc");
      if (miniTitle) {
        miniTitle.textContent = check?.latest
          ? `发现新版本 ${updateVersionText(check.latest)}`
          : "发现新版本";
      }
      if (miniDesc) {
        miniDesc.textContent = updateInstallIsActive() || updateBusy === "install"
          ? "正在一键更新，点击查看进度"
          : updateInstallHasError()
            ? "一键更新失败，点击查看并重试"
            : "点击查看并更新";
      }
    }
  }
  scheduleLogFit();

  const installable = updateInstallEligible();
  const installActive = updateInstallIsActive();
  const installBtn = $("updateBannerInstallBtn");
  const downloadBtn = $("updateBannerDownloadBtn");
  if (installBtn) {
    installBtn.classList.toggle("is-hidden", !installable);
    if (installable) {
      installBtn.textContent = `一键更新到 ${updateVersionText(check?.latest || updateState?.install?.latest)}`;
      installBtn.disabled = Boolean(updateBusy || updateState?.checking || installActive);
      installBtn.classList.toggle("is-loading", installActive || updateBusy === "install");
      installBtn.title = installActive ? "正在一键更新，请稍候…" : "下载、校验并安装更新，完成后自动重启";
    }
  }
  if (downloadBtn) {
    downloadBtn.classList.toggle("primary", !installable);
    downloadBtn.classList.toggle("ghost", installable);
  }
  if (!shouldShow) return;

  const titleEl = $("updateBannerTitle");
  const descEl = $("updateBannerDesc");
  if (titleEl) {
    titleEl.textContent = check?.latest
      ? `发现新版本 ${updateVersionText(check.latest)}`
      : "发现新版本";
  }
  if (descEl) {
    const parts = [];
    if (check?.current || updateState?.local?.version) {
      parts.push(`当前 ${updateVersionText(check?.current || updateState?.local?.version)}`);
    }
    if (check?.release_name) parts.push(String(check.release_name));
    if (check?.published_at) {
      const published = formatIsoTime(check.published_at);
      if (published) parts.push(`发布于 ${published}`);
    }
    if (!parts.length) parts.push("GitHub Release 已发布新版本，点击前往下载。");
    descEl.textContent = parts.join(" · ");
  }
}

function updateTopbarBadge() {
  const badgeBtn = $("updateBadgeBtn");
  const badgeText = $("updateBadgeText");
  const summaryNote = $("updateSummaryNote");
  const check = updateState?.check || null;
  const hasUpdate = Boolean(check?.has_update);
  const installActive = updateInstallIsActive();
  const installFailed = updateInstallHasError();
  const cfgUpdate = config?.update || updateState?.config || {};
  const checkOnStart = Boolean(cfgUpdate.check_on_start ?? true);
  const intervalHours = normalizedUpdateInterval(cfgUpdate.check_interval_hours ?? 6);
  if (badgeBtn) {
    // 更新入口常驻；有更新时只显示橙点与提示文案，不再把按钮隐藏掉。
    badgeBtn.classList.toggle("has-update", hasUpdate);
    if (installActive || updateBusy === "install") {
      badgeBtn.title = "正在一键更新，点击查看进度";
      badgeBtn.setAttribute("aria-label", "正在一键更新，点击查看进度");
    } else if (installFailed) {
      badgeBtn.title = "一键更新失败，点击查看并重试";
      badgeBtn.setAttribute("aria-label", "一键更新失败，点击查看并重试");
    } else if (hasUpdate) {
      badgeBtn.title = `发现新版本 ${updateVersionText(check?.latest)}，点击查看更新`;
      badgeBtn.setAttribute("aria-label", badgeBtn.title);
    } else if (updateError || updateState?.last_error || updateState?.status === "error") {
      badgeBtn.title = "检查更新失败，点击查看";
      badgeBtn.setAttribute("aria-label", "检查更新失败，点击查看");
    } else {
      badgeBtn.title = "版本更新与检查";
      badgeBtn.setAttribute("aria-label", "版本更新与检查");
    }
  }
  if (badgeText) {
    badgeText.textContent = hasUpdate ? "新版本" : "";
  }
  if (summaryNote) {
    if (updateBusy === "check" || updateBusy === "auto-check" || updateState?.checking) {
      summaryNote.textContent = "正在检查 GitHub Release…";
    } else if (installActive || updateBusy === "install") {
      summaryNote.textContent = updateInstallSummaryText();
    } else if (installFailed) {
      summaryNote.textContent = "一键更新失败，点击查看";
    } else if (hasUpdate) {
      summaryNote.textContent = `发现新版本 ${updateVersionText(check.latest)} · 点击查看并下载`;
    } else if (updateError || updateState?.last_error || updateState?.status === "error") {
      summaryNote.textContent = "检查更新失败，点击查看";
    } else if (check) {
      const current = updateVersionText(check.current || updateState?.local?.version);
      summaryNote.textContent = checkOnStart
        ? `已是最新 ${current} · 每 ${intervalHours} 小时自动检测`
        : `已是最新 ${current}`;
    } else {
      summaryNote.textContent = checkOnStart
        ? `每 ${intervalHours} 小时自动检测 Release 更新`
        : "检测 GitHub Release 新版本并提示下载";
    }
  }
  updateReminderBanner();
}

function startUpdateStatusPolling() {
  if (updateStatusPollTimer) return;
  updateStatusPollTimer = setInterval(async () => {
    try {
      const data = await api("/api/update/status");
      updateState = data;
      updateError = data?.last_error || "";
      renderUpdatePanel();
      updateTopbarBadge();
      if (!data?.checking && updateBusy !== "check" && updateBusy !== "auto-check") {
        stopUpdateStatusPolling();
      }
    } catch {
      stopUpdateStatusPolling();
    }
  }, 1500);
}

function stopUpdateStatusPolling() {
  if (updateStatusPollTimer) {
    clearInterval(updateStatusPollTimer);
    updateStatusPollTimer = 0;
  }
}

function syncUpdateFromStatus(snapshot) {
  if (!snapshot || typeof snapshot !== "object" || !updateState) return;
  const prev = updateState;
  const changed =
    Boolean(prev.checking) !== Boolean(snapshot.checking) ||
    String(prev.status || "") !== String(snapshot.status || "") ||
    String(prev.message || "") !== String(snapshot.message || "") ||
    String(prev.last_error || "") !== String(snapshot.last_error || "") ||
    String(prev.next_check_at || "") !== String(snapshot.next_check_at || "") ||
    JSON.stringify(prev.check || null) !== JSON.stringify(snapshot.check || null) ||
    (snapshot.install !== undefined &&
      JSON.stringify(prev.install || null) !== JSON.stringify(snapshot.install || null));
  if (!changed) return;
  updateState = {
    ...prev,
    ...snapshot,
    local: snapshot.local || prev.local,
    config: snapshot.config || prev.config,
    check: snapshot.check !== undefined ? snapshot.check : prev.check,
  };
  if (updateState.checking && !updateBusy) startUpdateStatusPolling();
  else if (!updateState.checking) stopUpdateStatusPolling();
  syncUpdateInstallPollingFromState();
  renderUpdatePanel();
  updateTopbarBadge();
}

async function triggerAutoUpdateCheck() {
  if (updateBusy || updateState?.checking) return;
  updateBusy = "auto-check";
  renderUpdatePanel();
  updateTopbarBadge();
  try {
    const data = await api("/api/update/check", {
      method: "POST",
      body: JSON.stringify({ auto: true }),
    });
    updateState = data;
    updateError = data?.last_error || "";
  } catch (error) {
    // 页面进入时的静默自动检查失败不弹 toast 打扰用户，仅在面板/摘要中保留提示
    updateError = desktopErrorText(error, "自动检查更新失败，请稍后重试。");
  } finally {
    if (updateBusy === "auto-check") updateBusy = "";
    if (updateState?.checking) startUpdateStatusPolling();
    else stopUpdateStatusPolling();
    renderUpdatePanel();
    updateTopbarBadge();
  }
}

function stopUpdateStartupWait() {
  if (updateStartupWaitTimer) {
    clearInterval(updateStartupWaitTimer);
    updateStartupWaitTimer = 0;
  }
}

// 启动时的首次更新检查由后端后台线程负责；页面只轮询 /api/update/status，不额外打 GitHub。
// 若后端迟迟没有开始检查（例如 mock/旧服务），超过宽限时间才退回一次 auto 检查作兜底。
function waitForStartupUpdateCheck() {
  if (updateStartupWaitTimer) return;
  const startedAt = Date.now();
  updateStartupWaitTimer = setInterval(async () => {
    try {
      const data = await api("/api/update/status");
      updateState = { ...(updateState || {}), ...data };
      updateError = data?.last_error || "";
      syncUpdateInstallPollingFromState();
      renderUpdatePanel();
      updateTopbarBadge();
      if (data?.checking) return;
      if (data?.status !== "idle" || data?.next_check_at || data?.check) {
        stopUpdateStartupWait();
        return;
      }
      if (Date.now() - startedAt >= 6000) {
        stopUpdateStartupWait();
        if (!updateBusy && updateState?.status === "idle") {
          await triggerAutoUpdateCheck();
        }
      }
    } catch {
      stopUpdateStartupWait();
    }
  }, 1200);
}

async function loadUpdateStatus({ triggerAutoCheck = false } = {}) {
  try {
    updateState = await api("/api/update/status");
    updateError = "";
  } catch (error) {
    updateError = `更新状态读取失败：${desktopErrorText(error, "无法连接本地服务，请稍后重试。")}`;
  }
  if (updateState?.checking) startUpdateStatusPolling();
  else stopUpdateStatusPolling();
  syncUpdateInstallPollingFromState();
  renderUpdatePanel();
  updateTopbarBadge();
  if (
    triggerAutoCheck &&
    !updatePageChecked &&
    updateState &&
    !updateState.checking &&
    (config?.update?.check_on_start ?? updateState?.config?.check_on_start ?? true)
  ) {
    updatePageChecked = true;
    if (
      !updateState.checking &&
      !updateState.check &&
      !updateState.next_check_at &&
      updateState.status === "idle"
    ) {
      waitForStartupUpdateCheck();
    }
  }
}

function renderUpdatePanel() {
  const host = $("updatePanel");
  if (!host) return;
  const state = updateState;
  if (!state) {
    host.innerHTML = `<p class="task-note">${escapeHtml(updateError || "正在读取版本信息…")}</p>
      ${
        updateError
          ? `<div class="device-actions"><button class="ghost" type="button" data-update-action="check"><svg><use href="#i-refresh"></use></svg><span>重新检查</span></button></div>`
          : ""
      }`;
    return;
  }
  const local = state.local || {};
  const check = state.check || null;
  const hasUpdate = Boolean(check?.has_update);
  const isChecking = Boolean(updateBusy === "check" || updateBusy === "auto-check" || state.checking);
  const busy = Boolean(updateBusy || state.checking);
  const disabled = busy ? "disabled" : "";
  const currentVersion = updateVersionText(check?.current || local.version);
  const latestVersion = updateVersionText(check?.latest);
  const modeText = local.mode === "desktop" ? "桌面版" : "本地模式";

  let latestHtml = `<span class="update-muted">${isChecking ? "正在检查 GitHub Release…" : "尚未检查"}</span>`;
  if (check) {
    const tag = hasUpdate
      ? '<em class="device-tag warn">有新版本</em>'
      : '<em class="device-tag ok">已是最新</em>';
    const published = formatIsoTime(check.published_at);
    const meta = [check.release_name, published ? `发布于 ${published}` : ""].filter(Boolean);
    latestHtml = `
      <div class="update-latest">
        <strong>${escapeHtml(latestVersion)}</strong>
        ${tag}
      </div>
      ${meta.length ? `<div class="update-muted">${escapeHtml(meta.join(" · "))}</div>` : ""}
    `;
  }

  let statusHtml = "";
  const statusMsg = updateError || state.last_error || state.message || "";
  if (statusMsg) {
    const tone = updateError || state.last_error || state.status === "error" ? "error" : hasUpdate ? "info" : "ok";
    statusHtml = `<p class="update-status ${tone}">${escapeHtml(statusMsg)}</p>`;
  }

  const notes = String(check?.notes || "").trim();
  const notesHtml = notes
    ? `<div class="update-release">
        <div class="update-release-head">
          <strong>Release 说明</strong>
          ${check?.published_at ? `<span class="update-muted">${escapeHtml(formatIsoTime(check.published_at))}</span>` : ""}
        </div>
        <p class="update-notes">${escapeHtml(notes)}</p>
      </div>`
    : "";

  const cfgUpdate = config?.update || state.config || {};
  const checkOnStart = Boolean(cfgUpdate.check_on_start ?? true);
  const checkIntervalHours = normalizedUpdateInterval(cfgUpdate.check_interval_hours ?? 6);
  const intervalChoices = UPDATE_INTERVAL_OPTIONS.includes(checkIntervalHours)
    ? UPDATE_INTERVAL_OPTIONS
    : [...UPDATE_INTERVAL_OPTIONS, checkIntervalHours].sort((a, b) => a - b);
  const checkLabel = isChecking ? "检查中…" : "检查更新";
  const downloadLabel = hasUpdate ? "前往下载" : "打开发布页";
  const installable = updateInstallEligible();
  const installActive = updateInstallIsActive();
  const installDisabled = Boolean(busy || installActive);
  const installLatestVersion = updateVersionText(check?.latest || state.install?.latest || local.version);
  const installBtnHtml = installable
    ? `<button class="primary update-install-btn${installActive || updateBusy === "install" ? " is-loading" : ""}" type="button" data-update-action="install" ${installDisabled ? "disabled" : ""} title="下载、校验并安装更新，完成后自动重启">
        <svg><use href="#i-download"></use></svg>
        <span>一键更新到 ${escapeHtml(installLatestVersion)}</span>
      </button>`
    : "";
  const downloadTone = hasUpdate && !installable ? "primary" : "ghost";
  const installHtml = updateInstallStatusHtml();

  host.innerHTML = `
    <div class="device-facts">
      <div class="device-fact">
        <span>当前版本</span>
        <div>
          <strong>${escapeHtml(currentVersion)}</strong>
          <em class="device-tag">${escapeHtml(modeText)}</em>
        </div>
      </div>
      <div class="device-fact">
        <span>最新版本</span>
        <div>${latestHtml}</div>
      </div>
    </div>
    ${notesHtml}
    ${statusHtml}
    ${installHtml}
    <div class="device-actions update-release-actions">
      ${installBtnHtml}
      <button class="ghost" type="button" data-update-action="check" ${disabled}>
        <svg><use href="#i-refresh"></use></svg>
        <span>${checkLabel}</span>
      </button>
      <button class="${downloadTone}" type="button" data-update-action="download" title="在浏览器中打开 GitHub Release 页面下载新版本">
        <svg><use href="#i-download"></use></svg>
        <span>${downloadLabel}</span>
      </button>
    </div>
    <div class="update-settings">
      <div class="update-settings-group">
        <label class="check-row update-check-row">
          <input id="updateCheckOnStart" type="checkbox" ${checkOnStart ? "checked" : ""} data-autosave />
          <span class="update-check-copy">
            <strong>自动检查更新</strong>
            <small>启动时及后台定时检查 GitHub Release，发现新版本时提示</small>
          </span>
        </label>
        <div class="update-interval-row">
          <span>后台定时检查间隔</span>
          <select id="updateCheckInterval" data-autosave ${checkOnStart ? "" : "disabled"}>
            ${intervalChoices
              .map(
                (hours) =>
                  `<option value="${hours}" ${hours === checkIntervalHours ? "selected" : ""}>每 ${hours} 小时${hours === 6 ? "（推荐）" : ""}</option>`,
              )
              .join("")}
          </select>
        </div>
      </div>
      <p class="task-note">发现新版本时会提示：安装版可一键下载、校验、安装并自动重启；源码/非安装版可前往下载（GitHub Release）。自动检查只读取发布信息，不会直接改动当前版本。</p>
    </div>
  `;
}

async function checkForUpdate({ silent = false } = {}) {
  if (updateBusy || updateState?.checking) return;
  updateBusy = "check";
  updateError = "";
  renderUpdatePanel();
  updateTopbarBadge();
  try {
    const data = await api("/api/update/check", {
      method: "POST",
      body: JSON.stringify({}),
    });
    updateState = data;
    updateError = data?.last_error || "";
    const check = data?.check || null;
    if (check?.has_update) {
      showToast(`发现新版本 ${updateVersionText(check.latest)}`);
    } else if (!silent) {
      showToast(`当前已是最新版本（${updateVersionText(check?.current || data?.local?.version)}）`);
    }
  } catch (error) {
    updateError = desktopErrorText(error, "检查更新失败，请稍后重试。");
    if (!silent) showToast(`检查更新失败：${updateError}`);
  } finally {
    updateBusy = "";
    if (updateState?.checking) startUpdateStatusPolling();
    else stopUpdateStatusPolling();
    renderUpdatePanel();
    updateTopbarBadge();
  }
}

function openUpdatePanel() {
  switchView("settings", { animate: false });
  if (window.MomoSettings && typeof window.MomoSettings.openGroup === "function") {
    window.MomoSettings.openGroup("about");
  } else {
    const panel = document.getElementById("updatePanel");
    panel?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }
}

function dismissUpdateBanner() {
  const releaseKey = updateReleaseKey(updateState?.check);
  if (releaseKey) writeDismissedUpdateRelease(releaseKey);
  updateReminderBanner();
}

function bindUpdateEvents() {
  const badgeBtn = $("updateBadgeBtn");
  if (badgeBtn) {
    badgeBtn.addEventListener("click", () => openUpdatePanel());
  }
  document.addEventListener("click", (event) => {
    const button = event.target?.closest?.("[data-update-action]");
    if (!button || button.disabled) return;
    const action = button.dataset.updateAction;
    if (action === "check") checkForUpdate();
    else if (action === "install") startUpdateInstall();
    else if (action === "cancel-install") cancelUpdateInstall();
    else if (action === "download") openUpdateDownload();
    else if (action === "open") openUpdatePanel();
    else if (action === "dismiss-banner") dismissUpdateBanner();
  });
  document.addEventListener("change", (event) => {
    const id = event.target?.id;
    if (id !== "updateCheckOnStart" && id !== "updateCheckInterval") return;
    if (config) {
      config.update = {
        check_on_start: $("updateCheckOnStart")
          ? Boolean($("updateCheckOnStart").checked)
          : Boolean(config.update?.check_on_start ?? true),
        check_interval_hours: normalizedUpdateInterval(
          $("updateCheckInterval") ? $("updateCheckInterval").value : config.update?.check_interval_hours,
        ),
      };
    }
    renderUpdatePanel();
    updateTopbarBadge();
  });
}

function refreshDashboard() {
  refreshAccountBalances();
  return Promise.all([loadConfig({ checkUpdate: true }), refreshStatus()]).catch(
    (error) => showToast(error.message),
  );
}

// ---------------------------------------------------------------------------
// 首页「今日任务」：读取 /api/status 的 daily_tasks（与便笺预览相互独立）
// ---------------------------------------------------------------------------
const DAILY_TASK_TONES = {
  done: "ok",
  already: "already",
  partial: "warn",
  failed: "error",
  verify: "warn",
  skipped: "muted",
  not_run: "muted",
};
const DAILY_TASK_GROUP_LABELS = {
  done: "已完成",
  already: "已签到",
  partial: "部分完成",
  failed: "失败",
  verify: "待验证",
  skipped: "已跳过",
  not_run: "待执行",
};
const DAILY_TASK_ITEM_LABELS = {
  done: "签到成功",
  already: "已签到",
  partial: "部分完成",
  failed: "失败",
  verify: "待验证",
  skipped: "已跳过",
  not_run: "待执行",
};
const DAILY_TASK_CLOUD_LABELS = {
  done: "已签到",
  already: "已签到",
  partial: "部分完成",
  failed: "失败",
  verify: "待验证",
  skipped: "已跳过",
  not_run: "待执行",
};
const DAILY_TASK_BBS_ITEM_LABELS = {
  done: "已完成",
  already: "已签到",
  partial: "部分完成",
  failed: "失败",
  verify: "待验证",
  skipped: "已跳过",
  not_run: "待执行",
};
const DAILY_TASK_FORUM_LABELS = {
  done: "已签到",
  already: "今日已签到",
  partial: "部分完成",
  failed: "失败",
  verify: "待验证",
  skipped: "已跳过",
  not_run: "待执行",
};

function dailyTaskNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function dailyTaskStatusPill(status, labels) {
  const key = String(status || "not_run").trim();
  const tone = DAILY_TASK_TONES[key] || "muted";
  const label = labels[key] || (key === "not_run" ? "待执行" : key);
  return `<span class="daily-status is-${tone}">${escapeHtml(label)}</span>`;
}

function dailyTaskConfigured(dt) {
  const features = config?.features || {};
  return {
    game: Boolean(dt?.game?.configured ?? features.game_checkin),
    cloud: Boolean(dt?.cloud?.configured ?? features.cloud_game_checkin),
    bbs: Boolean(dt?.bbs?.configured ?? features.bbs_tasks),
  };
}

function dailyTaskGameSectionHtml(game, configured) {
  if (!configured) return "";
  const games = Array.isArray(game?.games) ? game.games : [];
  const configuredGames = Array.isArray(config?.games?.enabled) ? config.games.enabled.length : games.length;
  const gamesHtml = games
    .map((entry) => {
      const key = String(entry?.key || "");
      const name = String(entry?.name || key || "游戏");
      const items = Array.isArray(entry?.items) ? entry.items : [];
      const gameNote = String(entry?.note || "").trim();
      const rows = items
        .map((item) => {
          const account = String(item?.account ?? "").trim();
          const role = String(item?.role ?? "").trim();
          const reward = String(item?.reward ?? "").trim();
          const note = String(item?.note ?? "").trim();
          const main = role || account || "角色";
          const meta = [];
          if (reward) {
            meta.push(`<span class="daily-reward"><svg aria-hidden="true"><use href="#i-check"></use></svg>${escapeHtml(reward)}</span>`);
          }
          if (note) meta.push(`<span class="daily-note">${escapeHtml(note)}</span>`);
          return `<li class="daily-item">
            <div class="daily-item-main">
              <strong>${escapeHtml(main)}</strong>
              ${role && account ? `<span class="daily-item-account">账号 ${escapeHtml(account)}</span>` : ""}
            </div>
            ${dailyTaskStatusPill(item?.status, DAILY_TASK_ITEM_LABELS)}
            ${meta.length ? `<div class="daily-item-meta">${meta.join("")}</div>` : ""}
          </li>`;
        })
        .join("");
      const emptyText = game?.ran ? gameNote || "暂无角色签到记录" : "今日尚未执行";
      return `<div class="daily-game">
        <div class="daily-game-head">
          <strong>${escapeHtml(name)}</strong>
          ${dailyTaskStatusPill(entry?.status, DAILY_TASK_GROUP_LABELS)}
        </div>
        ${gameNote && items.length ? `<p class="daily-game-note">${escapeHtml(gameNote)}</p>` : ""}
        ${rows ? `<ul class="daily-items">${rows}</ul>` : `<p class="daily-empty">${escapeHtml(emptyText)}</p>`}
      </div>`;
    })
    .join("");
  const emptyText = game?.ran
    ? configuredGames
      ? "本次没有游戏签到记录。"
      : "还没有选择要签到的游戏，请到「任务配置」里勾选。"
    : "今日尚未执行";
  return `<section class="daily-section daily-section-game" aria-label="游戏签到">
    <div class="daily-section-head">
      <strong>游戏签到</strong>
      <span class="daily-section-sub">${games.length ? `${games.length} 个游戏` : "社区签到"}</span>
    </div>
    ${gamesHtml || `<p class="daily-empty">${escapeHtml(emptyText)}</p>`}
  </section>`;
}

function dailyTaskCloudSectionHtml(cloud, configured) {
  if (!configured) return "";
  const games = Array.isArray(cloud?.games) ? cloud.games : [];
  const configuredGames = Array.isArray(config?.cloud_games?.enabled) ? config.cloud_games.enabled.length : games.length;
  const rows = games
    .map((entry) => {
      const key = String(entry?.key || "");
      const name = String(entry?.name || key || "云游戏");
      const note = String(entry?.note || "").trim();
      return `<li class="daily-cloud-row">
        <div class="daily-cloud-main">
          <span class="daily-cloud-icon" aria-hidden="true"><svg><use href="#i-cloud"></use></svg></span>
          <strong>${escapeHtml(name)}</strong>
        </div>
        <div class="daily-cloud-side">
          ${note ? `<span class="daily-note">${escapeHtml(note)}</span>` : ""}
          ${dailyTaskStatusPill(entry?.status, DAILY_TASK_CLOUD_LABELS)}
        </div>
      </li>`;
    })
    .join("");
  const emptyText = cloud?.ran
    ? configuredGames
      ? "本次没有云游戏签到记录。"
      : "还没有选择要签到的云游戏，请到「任务配置」里勾选。"
    : "今日尚未执行";
  return `<section class="daily-section daily-section-cloud" aria-label="云游戏签到">
    <div class="daily-section-head">
      <strong>云游戏签到</strong>
      <span class="daily-section-sub">${games.length ? `${games.length} 个云游戏` : "云游戏"}</span>
    </div>
    ${rows ? `<ul class="daily-cloud-list">${rows}</ul>` : `<p class="daily-empty">${escapeHtml(emptyText)}</p>`}
  </section>`;
}

function dailyTaskBbsSectionHtml(bbs, configured) {
  if (!configured) return "";
  const items = Array.isArray(bbs?.items) ? bbs.items : [];
  const forums = Array.isArray(bbs?.forums) ? bbs.forums : [];
  const counts = bbs?.counts && typeof bbs.counts === "object" ? bbs.counts : {};
  const failures = Array.isArray(bbs?.failures)
    ? bbs.failures.map((item) => String(item ?? "").trim()).filter(Boolean)
    : [];
  const received = dailyTaskNumber(bbs?.received, 0);
  const canGet = dailyTaskNumber(bbs?.can_get, 0);
  const possible = dailyTaskNumber(bbs?.possible, 0);
  const total = dailyTaskNumber(bbs?.total, 0);
  const expected = possible > 0 ? possible : received + canGet;
  const percent = expected > 0 ? Math.max(0, Math.min(100, Math.round((received * 100) / expected))) : 0;

  const itemsHtml = items
    .map((item) => {
      const key = String(item?.key || "");
      const name = String(item?.name || key || "任务");
      const status = String(item?.status || "not_run");
      const rawCount = counts[key];
      const hasCount = rawCount !== undefined && rawCount !== null && rawCount !== "";
      const count = dailyTaskNumber(rawCount, 0);
      const unit = key === "read" ? "篇" : key === "like" || key === "share" ? "次" : "";
      const showCount = hasCount && (count > 0 || ["done", "partial"].includes(status));
      return `<li class="daily-bbs-item">
        <span class="daily-bbs-item-name">${escapeHtml(name)}</span>
        ${showCount ? `<span class="daily-count">${count}${unit ? ` ${unit}` : ""}</span>` : ""}
        ${dailyTaskStatusPill(status, DAILY_TASK_BBS_ITEM_LABELS)}
      </li>`;
    })
    .join("");

  const forumRows = forums
    .map((forum) => {
      const name = String(forum?.name || forum?.id || "社区");
      const note = String(forum?.note || "").trim();
      return `<li class="daily-forum">
        <span class="daily-forum-name">${escapeHtml(name)}</span>
        ${dailyTaskStatusPill(forum?.status, DAILY_TASK_FORUM_LABELS)}
        ${note ? `<span class="daily-forum-note">${escapeHtml(note)}</span>` : ""}
      </li>`;
    })
    .join("");

  const failuresHtml = failures.length
    ? `<div class="daily-failures" role="note">
        <strong>失败项</strong>
        <ul>${failures.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>
      </div>`
    : "";

  return `<section class="daily-section daily-section-bbs" aria-label="米游币任务">
    <div class="daily-section-head">
      <strong>米游币任务</strong>
      <span class="daily-section-sub">社区签到 · 看帖 · 点赞 · 分享</span>
    </div>
    <div class="daily-bbs-progress">
      <div class="daily-bbs-top">
        <strong>今日米游币进度</strong>
        <span class="daily-bbs-nums">已得 <b>${received}</b> / 预计 <b>${expected}</b></span>
      </div>
      <div class="daily-bar" role="progressbar" aria-label="今日已得米游币进度" aria-valuemin="0" aria-valuemax="${Math.max(expected, received, 1)}" aria-valuenow="${received}" aria-valuetext="已得 ${received} 米游币，还可获得 ${canGet}，预计总共 ${expected}">
        <span class="daily-bar-fill" style="width:${percent}%"></span>
      </div>
      <div class="daily-bbs-sub">
        <span>已得 <b>${received}</b></span>
        <span>还可获得 <b>${canGet}</b></span>
        <span>预计总共 <b>${expected}</b></span>
        ${total > 0 ? `<span>当前总计 <b>${total}</b></span>` : ""}
      </div>
    </div>
    ${itemsHtml ? `<ul class="daily-bbs-items">${itemsHtml}</ul>` : `<p class="daily-empty">还没有启用米游币任务项。</p>`}
    ${forums.length ? `<div class="daily-forums-wrap"><div class="daily-subhead">社区签到明细</div><ul class="daily-forums">${forumRows}</ul></div>` : ""}
    ${failuresHtml}
  </section>`;
}

function renderDailyTasks(force = false) {
  const host = $("dailyTasks");
  if (!host) return;
  const dt = dailyTasksState;
  const configured = dailyTaskConfigured(dt);
  const anyConfigured = configured.game || configured.cloud || configured.bbs;
  if (!dt || !anyConfigured) {
    host.classList.add("is-hidden");
    host.classList.remove("is-running");
    if (dailyTasksSignature) host.innerHTML = "";
    dailyTasksSignature = "";
    return;
  }
  const running = Boolean(dt.running || $("runBtn")?.disabled);
  const cfgKey = JSON.stringify([
    configured,
    config?.games?.enabled || [],
    config?.cloud_games?.enabled || [],
    config?.bbs?.forums || [],
    Boolean(config?.bbs?.checkin),
    Boolean(config?.bbs?.read),
    Boolean(config?.bbs?.like),
    Boolean(config?.bbs?.share),
  ]);
  const signature = JSON.stringify({ dt, cfgKey, running });
  if (!force && signature === dailyTasksSignature) return;
  dailyTasksSignature = signature;

  const stateTone = running ? "running" : dt.ran ? "done" : "waiting";
  const stateText = running ? "执行中" : dt.ran ? "今日已执行" : "今日尚未执行";
  const dateText = String(dt.date || "").trim();
  const updatedText = String(dt.updated_at || "").trim();
  const metaParts = [];
  if (dateText) metaParts.push(escapeHtml(dateText));
  if (updatedText) metaParts.push(`更新于 ${escapeHtml(updatedText)}`);
  const sections = [
    dailyTaskGameSectionHtml(dt.game, configured.game),
    dailyTaskCloudSectionHtml(dt.cloud, configured.cloud),
    dailyTaskBbsSectionHtml(dt.bbs, configured.bbs),
  ]
    .filter(Boolean)
    .join("");

  host.classList.remove("is-hidden");
  host.classList.toggle("is-running", running);
  host.innerHTML = `<div class="daily-tasks-head">
      <div class="daily-tasks-title">
        <span class="daily-tasks-icon" aria-hidden="true"><svg><use href="#i-clipboard"></use></svg></span>
        <div class="daily-tasks-heading">
          <strong>今日任务</strong>
          <span class="daily-tasks-meta" aria-live="polite">
            <span class="daily-task-state is-${stateTone}"><span class="daily-task-dot" aria-hidden="true"></span>${stateText}</span>
            ${metaParts.length ? metaParts.map((part) => `<span class="daily-meta-text">${part}</span>`).join('<span class="daily-meta-sep" aria-hidden="true">·</span>') : ""}
          </span>
        </div>
      </div>
      <button class="ghost daily-tasks-run" type="button" data-daily-tasks-run title="立即执行今日任务" aria-label="立即执行今日任务" ${running ? "disabled" : ""}>
        <svg><use href="#i-play"></use></svg>
        <span>${running ? "执行中…" : "立即执行"}</span>
      </button>
    </div>
    <div class="daily-tasks-body">${sections}</div>`;
}

// ---------------------------------------------------------------------------
// 实时便笺：原粹树脂 / 洞天财瓮（洞天宝钱）
// ---------------------------------------------------------------------------
const NOTE_VIEW = "note";
const NOTE_ERROR_STAGE_LABELS = {
  account: "账号提示",
  daily_note: "实时便笺获取失败",
  roles: "角色列表获取失败",
  role: "角色查询失败",
};
const NOTE_VERIFY_RETCODE = 1034;
const NOTE_ERROR_FALLBACK_HINT =
  "可点击「刷新便笺」重试；若仍然失败，请检查账号登录状态或稍后再试。";
let noteData = null;
let noteLoading = false;
let noteError = "";
let noteRequested = false;
let noteLoadSeq = 0;
let noteServerOffset = 0;
let noteAnnounceTimer = 0;
let noteVerifying = false;
let noteLastVerifySignature = "";

function noteNow() {
  return Date.now() / 1000 + noteServerOffset;
}

function noteNumber(value, fallback = 0) {
  if (value === null || value === undefined || value === "") return fallback;
  const num = Number(value);
  return Number.isFinite(num) ? num : fallback;
}

function notePad2(value) {
  return String(value).padStart(2, "0");
}

function noteFormatDateTime(seconds, { withYear = true, withSeconds = true } = {}) {
  const ts = noteNumber(seconds, 0);
  if (ts <= 0) return "";
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const datePart = withYear
    ? `${date.getFullYear()}-${notePad2(date.getMonth() + 1)}-${notePad2(date.getDate())}`
    : `${notePad2(date.getMonth() + 1)}-${notePad2(date.getDate())}`;
  const timePart = `${notePad2(date.getHours())}:${notePad2(date.getMinutes())}${
    withSeconds ? `:${notePad2(date.getSeconds())}` : ""
  }`;
  return `${datePart} ${timePart}`;
}

function noteFormatRemaining(seconds) {
  const total = Math.max(0, Math.ceil(noteNumber(seconds, 0)));
  if (total <= 0) return "已回满";
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (days > 0) return `约 ${days} 天 ${hours} 小时 ${minutes} 分 ${secs} 秒后回满`;
  if (hours > 0) return `约 ${hours} 小时 ${minutes} 分 ${secs} 秒后回满`;
  if (minutes > 0) return `约 ${minutes} 分 ${secs} 秒后回满`;
  return `约 ${secs} 秒后回满`;
}

function noteFormatRemainingShort(seconds) {
  const total = Math.max(0, Math.ceil(noteNumber(seconds, 0)));
  if (total <= 0) return "已回满";
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (days > 0) return `${days} 天 ${hours} 小时`;
  if (hours > 0) return `${hours} 小时 ${minutes} 分`;
  if (minutes > 0) return `${minutes} 分 ${secs} 秒`;
  return `${secs} 秒`;
}

function notePickTone(seed) {
  const text = String(seed ?? "");
  let hash = 0;
  for (let index = 0; index < text.length; index += 1) {
    hash = (hash * 31 + text.charCodeAt(index)) >>> 0;
  }
  return hash % 4;
}

function noteInitial(value, fallback = "?") {
  const text = String(value ?? "").trim();
  if (!text) return fallback;
  return Array.from(text)[0].toUpperCase();
}

function noteAccountsOf(data) {
  return Array.isArray(data?.accounts)
    ? data.accounts.filter((item) => item && typeof item === "object")
    : [];
}

function noteRolesOf(account) {
  return Array.isArray(account?.roles)
    ? account.roles.filter((item) => item && typeof item === "object")
    : [];
}

function noteErrorsOf(account) {
  return Array.isArray(account?.errors)
    ? account.errors.filter((item) => item && typeof item === "object")
    : [];
}

function noteVerificationTargets(data) {
  const targets = [];
  noteAccountsOf(data).forEach((account) => {
    const accountName = String(account.name ?? "").trim();
    noteErrorsOf(account).forEach((error) => {
      if (Number(error.retcode) !== NOTE_VERIFY_RETCODE) return;
      if (String(error.stage ?? "") !== "daily_note") return;
      const uid = String(error.uid ?? "").trim();
      targets.push({
        accountName,
        error,
        signature: `${accountName}|${uid}|${NOTE_VERIFY_RETCODE}`,
      });
    });
  });
  return targets;
}

function noteFindVerificationTarget(accountName, uid = "") {
  return (
    noteVerificationTargets(noteData).find(
      (target) =>
        target.accountName === String(accountName || "") &&
        (!uid || String(target.error.uid ?? "") === String(uid)),
    ) || null
  );
}

function noteQueriedAt(data) {
  const direct = noteNumber(data?.queried_at, 0);
  if (direct > 0) return direct;
  let latest = 0;
  noteAccountsOf(data).forEach((account) => {
    noteRolesOf(account).forEach((role) => {
      latest = Math.max(latest, noteNumber(role.fetched_at, 0));
    });
  });
  return latest;
}

function noteResourceState(resource, fallbackFetchedAt = 0) {
  if (!resource || typeof resource !== "object") return null;
  const current = Math.max(0, noteNumber(resource.current, 0));
  const max = Math.max(0, noteNumber(resource.max, 0));
  // max 缺失或为 0 时按「暂无数据」处理，避免出现 0/0 的空进度条
  if (max <= 0) return null;
  const recovery = noteNumber(resource.recovery_seconds, null);
  let fullAt = noteNumber(resource.full_at, 0);
  if (!fullAt && recovery !== null && recovery > 0) {
    const fetchedAt = noteNumber(resource.fetched_at, 0) || noteNumber(fallbackFetchedAt, 0);
    if (fetchedAt > 0) fullAt = fetchedAt + recovery;
  }
  const reachedMax = current >= max;
  const noRecovery = recovery !== null && recovery <= 0;
  const full = reachedMax || noRecovery || (fullAt > 0 && fullAt <= noteNow());
  let remaining = 0;
  if (!full) {
    if (fullAt > 0) remaining = Math.max(0, fullAt - noteNow());
    else if (recovery !== null) remaining = Math.max(0, recovery);
  }
  return {
    current,
    max,
    full,
    fullAt: full ? 0 : fullAt,
    remaining,
    known: full || fullAt > 0 || recovery !== null,
  };
}

function noteNextFullInfo() {
  if (!noteData) return null;
  let best = null;
  let total = 0;
  let fullCount = 0;
  const queriedAt = noteQueriedAt(noteData);
  noteAccountsOf(noteData).forEach((account) => {
    noteRolesOf(account).forEach((role) => {
      const fetchedAt = noteNumber(role.fetched_at, 0) || queriedAt;
      const resources = [
        ["resin", "原粹树脂", role.resin],
        ["home_coin", "洞天财瓮", role.home_coin],
      ];
      resources.forEach(([kind, label, resource]) => {
        const state = noteResourceState(resource, fetchedAt);
        if (!state) return;
        total += 1;
        if (state.full || !state.fullAt) {
          if (state.full) fullCount += 1;
          return;
        }
        const remaining = state.fullAt - noteNow();
        if (remaining <= 0) {
          fullCount += 1;
          return;
        }
        if (!best || remaining < best.remaining) {
          best = {
            remaining,
            fullAt: state.fullAt,
            label,
            nickname: String(role.nickname ?? "").trim(),
            kind,
          };
        }
      });
    });
  });
  return { best, total, fullCount };
}

function noteSummaryStats() {
  const accounts = noteAccountsOf(noteData);
  let roleCount = 0;
  let errorCount = 0;
  accounts.forEach((account) => {
    roleCount += noteRolesOf(account).length;
    errorCount += noteErrorsOf(account).length;
  });
  return {
    accountCount: accounts.length,
    roleCount,
    errorCount,
    queriedAt: noteQueriedAt(noteData),
  };
}

function noteSetSummary(id, hintId, value, hint, tone = "") {
  const strong = $(id);
  const hintEl = $(hintId);
  if (strong) strong.textContent = value;
  if (hintEl) {
    hintEl.textContent = hint;
    hintEl.title = hint || "";
  }
  const item = strong?.closest?.(".note-summary-item");
  if (item) {
    if (tone) item.dataset.tone = tone;
    else delete item.dataset.tone;
  }
}

function noteRenderNextFullSummary() {
  if (!noteData || noteLoading) return;
  const info = noteNextFullInfo();
  if (!info || !info.total) {
    noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "—", "暂无可计算的数据");
    return;
  }
  if (info.best) {
    const hint = info.best.nickname
      ? `${info.best.label} · ${info.best.nickname}`
      : info.best.label;
    noteSetSummary(
      "noteSummaryNext",
      "noteSummaryNextHint",
      noteFormatRemainingShort(info.best.remaining),
      hint,
    );
    const hintEl = $("noteSummaryNextHint");
    if (hintEl) {
      hintEl.title = `${hint}，预计 ${noteFormatDateTime(info.best.fullAt)} 回满`;
    }
    return;
  }
  if (info.fullCount >= info.total) {
    noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "均已回满", "所有资源均已回满", "ok");
    return;
  }
  noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "—", "回满时间未知");
}

function noteRenderSummary() {
  if (noteLoading) {
    noteSetSummary("noteSummaryRoles", "noteSummaryRolesHint", "…", "正在查询");
    noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "…", "正在查询");
    noteSetSummary("noteSummaryQueried", "noteSummaryQueriedHint", "…", "正在查询");
    noteSetSummary("noteSummaryIssues", "noteSummaryIssuesHint", "…", "正在查询");
    return;
  }
  if (!noteData) {
    if (noteError) {
      noteSetSummary("noteSummaryRoles", "noteSummaryRolesHint", "—", "查询失败");
      noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "—", "查询失败");
      noteSetSummary("noteSummaryQueried", "noteSummaryQueriedHint", "—", "查询失败", "danger");
      noteSetSummary("noteSummaryIssues", "noteSummaryIssuesHint", "—", "请求失败", "danger");
    } else {
      noteSetSummary("noteSummaryRoles", "noteSummaryRolesHint", "—", "等待查询");
      noteSetSummary("noteSummaryNext", "noteSummaryNextHint", "—", "等待查询");
      noteSetSummary("noteSummaryQueried", "noteSummaryQueriedHint", "—", "等待查询");
      noteSetSummary("noteSummaryIssues", "noteSummaryIssuesHint", "—", "等待查询");
    }
    return;
  }
  const stats = noteSummaryStats();
  noteSetSummary(
    "noteSummaryRoles",
    "noteSummaryRolesHint",
    `${stats.roleCount} 位`,
    stats.accountCount ? `${stats.accountCount} 个账号` : "暂无账号",
  );
  noteRenderNextFullSummary();
  const queriedText = noteFormatDateTime(stats.queriedAt, { withYear: false, withSeconds: false });
  noteSetSummary(
    "noteSummaryQueried",
    "noteSummaryQueriedHint",
    queriedText || "—",
    queriedText ? "本地时间" : "时间未知",
  );
  const queriedStrong = $("noteSummaryQueried");
  if (queriedStrong) {
    queriedStrong.title = stats.queriedAt ? noteFormatDateTime(stats.queriedAt) : "";
  }
  const issuesText = `${stats.errorCount} 条`;
  let issuesHint = "暂无提示";
  let issuesTone = "";
  if (stats.errorCount) {
    issuesHint = "请查看下方提示";
    issuesTone = "warn";
  } else if (stats.roleCount) {
    issuesHint = "一切正常";
    issuesTone = "ok";
  }
  noteSetSummary(
    "noteSummaryIssues",
    "noteSummaryIssuesHint",
    issuesText,
    issuesHint,
    issuesTone,
  );
}

function noteUpdateControls() {
  const button = $("noteRefreshBtn");
  if (button) {
    button.disabled = noteLoading;
    button.classList.toggle("is-loading", noteLoading);
    const label = $("noteRefreshLabel");
    if (label) label.textContent = noteLoading ? "查询中…" : "刷新便笺";
  }
  const previewButton = $("notePreviewRefreshBtn");
  if (previewButton) {
    previewButton.disabled = noteLoading;
    previewButton.classList.toggle("is-loading", noteLoading);
    previewButton.setAttribute("aria-busy", noteLoading ? "true" : "false");
    const previewLabel = $("notePreviewRefreshLabel");
    if (previewLabel) previewLabel.textContent = noteLoading ? "查询中…" : "刷新";
  }
}

function noteResourceHtml(kind, resource, { roleLabel = "", fetchedAt = 0 } = {}) {
  const isCoin = kind === "home_coin";
  const title = isCoin ? "洞天财瓮" : "原粹树脂";
  const icon = isCoin ? "i-teapot" : "i-resin";
  const kindClass = isCoin ? "note-resource--coin" : "note-resource--resin";
  const tag = isCoin ? `<span class="note-resource-tag">洞天宝钱</span>` : "";
  const state = noteResourceState(resource, fetchedAt);

  if (!state) {
    const emptyTitle = isCoin ? "暂未开启洞天" : "暂未获取到原粹树脂数据";
    const emptyText = isCoin
      ? "本次查询没有返回洞天宝钱数据，开启尘歌壶后可在这里查看。"
      : "接口本次没有返回树脂数据，请稍后刷新重试。";
    return `<div class="note-resource ${kindClass} note-resource--empty">
      <div class="note-resource-head">
        <span class="note-resource-icon" aria-hidden="true"><svg><use href="#${icon}"></use></svg></span>
        <div class="note-resource-heading"><h4>${title}</h4>${tag}</div>
      </div>
      <div class="note-resource-empty">
        <svg aria-hidden="true"><use href="#i-info"></use></svg>
        <div>
          <strong>${emptyTitle}</strong>
          <span>${emptyText}</span>
        </div>
      </div>
    </div>`;
  }

  const percent = Math.min(100, Math.max(0, (state.current / state.max) * 100));
  const percentText = `${Math.round(percent * 10) / 10}%`;
  const ariaNow = Math.min(state.current, state.max);
  const ariaLabel = roleLabel ? `${roleLabel}的${title}` : title;
  let countdownClass = "note-countdown";
  let countdownAttr = "";
  let countdownTitle = "";
  let countdownText = "回满时间未知";
  if (state.full) {
    countdownClass += " is-full";
    countdownAttr = ` data-note-until="0"`;
    countdownText = "已回满";
    countdownTitle = "已回满";
  } else if (state.known && state.fullAt > 0) {
    countdownAttr = ` data-note-until="${Math.round(state.fullAt)}"`;
    countdownText = noteFormatRemaining(state.fullAt - noteNow());
    countdownTitle = `预计 ${noteFormatDateTime(state.fullAt)} 回满`;
  } else {
    countdownClass += " is-unknown";
    countdownText = "回满时间未知";
    countdownTitle = "接口没有给出回满时间";
  }
  const valueText = `${state.current} / ${state.max}，${
    state.full ? "已回满" : state.known ? countdownText : "回满时间未知"
  }`;
  return `<div class="note-resource ${kindClass}">
    <div class="note-resource-head">
      <span class="note-resource-icon" aria-hidden="true"><svg><use href="#${icon}"></use></svg></span>
      <div class="note-resource-heading"><h4>${title}</h4>${tag}</div>
      <div class="note-resource-amount"><strong>${state.current}</strong><span>/ ${state.max}</span></div>
    </div>
    <div class="note-bar" role="progressbar" aria-label="${escapeAttr(ariaLabel)}" aria-valuemin="0" aria-valuemax="${state.max}" aria-valuenow="${ariaNow}" aria-valuetext="${escapeAttr(valueText)}">
      <span class="note-bar-fill${state.current > 0 ? " has-value" : ""}" style="width:${percentText}"></span>
    </div>
    <div class="note-resource-foot">
      <span class="${countdownClass}"${countdownAttr} title="${escapeAttr(countdownTitle)}">
        <svg class="note-countdown-clock" aria-hidden="true"><use href="#i-clock"></use></svg>
        <svg class="note-countdown-check" aria-hidden="true"><use href="#i-check"></use></svg>
        <span data-note-countdown-text>${escapeHtml(countdownText)}</span>
      </span>
    </div>
  </div>`;
}

function noteExtraHtml(extra) {
  const source = extra && typeof extra === "object" ? extra : {};
  const commission =
    source.commission && typeof source.commission === "object" ? source.commission : {};
  const expedition =
    source.expedition && typeof source.expedition === "object" ? source.expedition : {};
  const discount =
    source.weekly_boss_discount && typeof source.weekly_boss_discount === "object"
      ? source.weekly_boss_discount
      : {};
  const finished = Math.max(0, noteNumber(commission.finished, 0));
  const total = Math.max(0, noteNumber(commission.total, 0));
  const extraReward = Boolean(commission.extra_reward);
  const expeditionCurrent = Math.max(0, noteNumber(expedition.current, 0));
  const expeditionMax = Math.max(0, noteNumber(expedition.max, 0));
  const bossRemaining = Math.max(0, noteNumber(discount.remaining, 0));
  const bossLimit = Math.max(0, noteNumber(discount.limit, 0));

  let commissionNote = "暂无委托信息";
  let commissionNoteClass = "";
  if (total > 0 || finished > 0) {
    commissionNote = extraReward ? "额外奖励已领取" : "额外奖励未领取";
    if (extraReward) commissionNoteClass = " is-ok";
    else if (finished >= total) commissionNoteClass = " is-warn";
  }
  const expeditionNote =
    expeditionMax > 0 && expeditionCurrent >= expeditionMax
      ? "已全部派遣"
      : expeditionCurrent > 0
        ? "正在派遣"
        : "暂未派遣";
  const bossNote =
    bossRemaining > 0 ? "本周还可减免" : bossLimit > 0 ? "本周已用完" : "暂无折扣信息";

  return `<div class="note-extra" role="group" aria-label="今日进度">
    <div class="note-extra-item">
      <span class="note-extra-icon" aria-hidden="true"><svg><use href="#i-clipboard"></use></svg></span>
      <div class="note-extra-copy">
        <div class="note-extra-top">
          <span class="note-extra-label">今日委托</span>
          <strong class="note-extra-value">${finished}<span> / ${total}</span></strong>
        </div>
        <span class="note-extra-note${commissionNoteClass}">${escapeHtml(commissionNote)}</span>
      </div>
    </div>
    <div class="note-extra-item">
      <span class="note-extra-icon" aria-hidden="true"><svg><use href="#i-compass"></use></svg></span>
      <div class="note-extra-copy">
        <div class="note-extra-top">
          <span class="note-extra-label">探索派遣</span>
          <strong class="note-extra-value">${expeditionCurrent}<span> / ${expeditionMax}</span></strong>
        </div>
        <span class="note-extra-note">${escapeHtml(expeditionNote)}</span>
      </div>
    </div>
    <div class="note-extra-item">
      <span class="note-extra-icon" aria-hidden="true"><svg><use href="#i-shield"></use></svg></span>
      <div class="note-extra-copy">
        <div class="note-extra-top">
          <span class="note-extra-label">周本折扣</span>
          <strong class="note-extra-value">${bossRemaining}<span> / ${bossLimit}</span></strong>
        </div>
        <span class="note-extra-note">${escapeHtml(bossNote)}</span>
      </div>
    </div>
  </div>`;
}

function noteRoleHtml(role, accountName, { queriedAt = 0 } = {}) {
  const nickname = String(role.nickname ?? "").trim() || "未命名角色";
  const uid = String(role.uid ?? "").trim();
  const serverName = String(role.server_name ?? role.server ?? "").trim();
  const fetchedAt = noteNumber(role.fetched_at, 0) || noteNumber(queriedAt, 0);
  const tone = notePickTone(`${uid}:${nickname}`);
  const initial = noteInitial(nickname, "旅");
  const updatedText = fetchedAt > 0 ? `更新于 ${noteFormatDateTime(fetchedAt)}` : "更新时间未知";
  const roleLabel = uid ? `${nickname}（UID ${uid}）` : nickname;
  const owner = accountName
    ? `<span class="note-sep" aria-hidden="true">·</span><span>账号 ${escapeHtml(accountName)}</span>`
    : "";
  return `<article class="note-role">
    <header class="note-role-head">
      <span class="note-role-avatar note-tone-${tone}" aria-hidden="true">${escapeHtml(initial)}</span>
      <div class="note-role-copy">
        <div class="note-role-title-row">
          <h3>${escapeHtml(nickname)}</h3>
          ${
            serverName
              ? `<span class="note-server"><svg aria-hidden="true"><use href="#i-pin"></use></svg>${escapeHtml(serverName)}</span>`
              : ""
          }
        </div>
        <p class="note-role-meta">
          <span class="note-uid">UID ${escapeHtml(uid || "未知")}</span>${owner}
        </p>
      </div>
    </header>
    <div class="note-resources">
      ${noteResourceHtml("resin", role.resin, { roleLabel, fetchedAt })}
      ${noteResourceHtml("home_coin", role.home_coin, { roleLabel, fetchedAt })}
    </div>
    ${noteExtraHtml(role.extra)}
    <footer class="note-role-foot">
      <span class="note-role-updated"><svg aria-hidden="true"><use href="#i-clock"></use></svg>${escapeHtml(updatedText)}</span>
    </footer>
  </article>`;
}

function noteErrorHtml(error, accountName = "") {
  const stageKey = String(error?.stage ?? "").trim().toLowerCase();
  const title = NOTE_ERROR_STAGE_LABELS[stageKey] || "查询提示";
  const retcode = error?.retcode;
  const codeText =
    retcode === null || retcode === undefined || String(retcode).trim() === "" || String(retcode) === "0"
      ? ""
      : String(retcode);
  const message =
    String(error?.message ?? "").trim() || "本次查询没有返回详细信息，请稍后重试。";
  const hint = String(error?.hint ?? "").trim() || NOTE_ERROR_FALLBACK_HINT;
  const nickname = String(error?.nickname ?? "").trim();
  const uid = String(error?.uid ?? "").trim();
  const who = [nickname, uid ? `UID ${uid}` : ""].filter(Boolean).join(" · ");
  const canVerify =
    Number(retcode) === NOTE_VERIFY_RETCODE &&
    String(error?.stage ?? "") === "daily_note" &&
    Boolean(accountName);
  const showCode = Boolean(codeText) && !message.includes(codeText);
  const showHint = hint !== message;
  return `<article class="note-error" role="alert">
    <span class="note-error-icon" aria-hidden="true"><svg><use href="#i-alert"></use></svg></span>
    <div class="note-error-copy">
      <div class="note-error-head">
        <strong class="note-error-title">${escapeHtml(title)}</strong>
        ${who ? `<span class="note-error-who">${escapeHtml(who)}</span>` : ""}
        ${showCode ? `<span class="note-error-code" title="接口错误码">错误码 ${escapeHtml(codeText)}</span>` : ""}
      </div>
      <p class="note-error-message">${escapeHtml(message)}</p>
      ${
        showHint
          ? `<p class="note-error-hint"><svg aria-hidden="true"><use href="#i-info"></use></svg><span>${escapeHtml(hint)}</span></p>`
          : ""
      }
    </div>
    ${
      canVerify
        ? `<button class="primary note-error-retry" type="button" data-note-action="verify" data-note-account="${escapeAttr(accountName)}" data-note-uid="${escapeAttr(uid)}" title="完成米游社安全验证后重新查询">
            <svg><use href="#i-shield"></use></svg><span>去验证</span>
          </button>`
        : `<button class="ghost note-error-retry" type="button" data-note-action="retry" title="重新查询实时便笺">
            <svg><use href="#i-refresh"></use></svg><span>重试</span>
          </button>`
    }
  </article>`;
}

function noteAccountHtml(account, accountIndex, queriedAt = 0) {
  const name = String(account.name ?? "").trim() || "未命名账号";
  const regionLabel = String(account.region_label ?? "").trim();
  const roles = noteRolesOf(account);
  const errors = noteErrorsOf(account);
  const roleHtml = roles
    .map((role) => noteRoleHtml(role, name, { queriedAt }))
    .join("");
  const errorHtml = errors.map((error) => noteErrorHtml(error, name)).join("");
  let subHtml = `${roles.length} 位原神角色`;
  if (errors.length) {
    subHtml += ` · <span class="note-account-sub-warn">${errors.length} 条提示</span>`;
  }
  return `<section class="note-account" aria-labelledby="note-account-title-${accountIndex}">
    <header class="note-account-head">
      <span class="note-account-mark" aria-hidden="true">${escapeHtml(noteInitial(name, "账"))}</span>
      <div class="note-account-copy">
        <div class="note-account-title-row">
          <h2 id="note-account-title-${accountIndex}">${escapeHtml(name)}</h2>
          ${regionLabel ? `<span class="note-account-region">${escapeHtml(regionLabel)}</span>` : ""}
        </div>
        <p class="note-account-sub">${subHtml}</p>
      </div>
    </header>
    ${roleHtml ? `<div class="note-role-grid">${roleHtml}</div>` : ""}
    ${errorHtml ? `<div class="note-error-list">${errorHtml}</div>` : ""}
    ${
      !roleHtml && !errorHtml
        ? `<p class="note-account-empty">该账号下暂无可查询的原神角色，可点击「刷新便笺」稍后重试。</p>`
        : ""
    }
  </section>`;
}

function noteEmptyHtml(kind) {
  if (kind === "no-accounts") {
    return `<div class="note-state note-state--empty">
      <span class="note-state-icon" aria-hidden="true"><svg><use href="#i-user"></use></svg></span>
      <h3>还没有可查询的账号</h3>
      <p>先在「签到」页添加并登录国服账号；绑定原神角色后，这里就会显示原粹树脂与洞天宝钱。</p>
      <div class="note-state-actions">
        <button class="primary" type="button" data-note-action="goto-dashboard">
          <svg><use href="#i-user"></use></svg><span>前往账号管理</span>
        </button>
      </div>
    </div>`;
  }
  return `<div class="note-state note-state--empty">
    <span class="note-state-icon" aria-hidden="true"><svg><use href="#i-note"></use></svg></span>
    <h3>暂无可查询的原神角色</h3>
    <p>账号里还没有可用的国服原神角色。请确认账号已登录并绑定角色，然后重新查询或前往账号管理检查。</p>
    <div class="note-state-actions">
      <button class="primary" type="button" data-note-action="goto-dashboard">
        <svg><use href="#i-user"></use></svg><span>前往账号管理</span>
      </button>
      <button class="ghost" type="button" data-note-action="retry">
        <svg><use href="#i-refresh"></use></svg><span>重新查询</span>
      </button>
    </div>
  </div>`;
}

function noteSkeletonHtml() {
  const resource = `<div class="note-skeleton-resource">
    <div class="note-skeleton-row">
      <span class="sk sk-icon"></span>
      <span class="sk" style="width:84px"></span>
      <span class="sk" style="width:62px; margin-left:auto"></span>
    </div>
    <span class="sk sk-bar"></span>
    <div class="note-skeleton-row">
      <span class="sk" style="width:58%; max-width:150px"></span>
      <span class="sk" style="width:72px; margin-left:auto"></span>
    </div>
  </div>`;
  const card = `<div class="note-skeleton-card">
    <div class="note-skeleton-role">
      <span class="sk sk-avatar"></span>
      <div class="note-skeleton-role-copy">
        <span class="sk" style="width:34%; max-width:118px; height:13px"></span>
        <span class="sk" style="width:52%; max-width:170px"></span>
      </div>
    </div>
    <div class="note-skeleton-resources">${resource}${resource}</div>
    <div class="note-skeleton-extra">
      <span class="sk" style="width:76px"></span>
      <span class="sk" style="width:76px"></span>
      <span class="sk" style="width:76px"></span>
    </div>
  </div>`;
  return `<div class="note-loading-block">
    <p class="note-loading"><span class="note-loading-spin" aria-hidden="true"></span><span>正在查询实时便笺…</span></p>
    <div class="note-skeleton" aria-hidden="true">
      <div class="note-skeleton-account">
        <div class="note-skeleton-account-head">
          <span class="sk sk-account-mark"></span>
          <div class="note-skeleton-account-copy">
            <span class="sk" style="width:112px; height:13px"></span>
            <span class="sk" style="width:150px"></span>
          </div>
        </div>
        <div class="note-skeleton-grid">${card}${card}</div>
      </div>
    </div>
  </div>`;
}

function noteAnnounce(message) {
  const el = $("noteAnnouncer");
  if (!el) return;
  if (noteAnnounceTimer) clearTimeout(noteAnnounceTimer);
  el.textContent = "";
  noteAnnounceTimer = setTimeout(() => {
    noteAnnounceTimer = 0;
    const target = $("noteAnnouncer");
    if (target) target.textContent = message;
  }, 40);
}

function noteSilenceAnnouncer() {
  if (noteAnnounceTimer) {
    clearTimeout(noteAnnounceTimer);
    noteAnnounceTimer = 0;
  }
  const el = $("noteAnnouncer");
  if (el) el.textContent = "";
}

function noteRenderLoadingState() {
  const host = $("noteContent");
  if (!host) return;
  host.setAttribute("aria-busy", "true");
  host.innerHTML = noteSkeletonHtml();
  noteAnnounce("正在查询实时便笺。");
}

function noteRenderReadyState() {
  const host = $("noteContent");
  if (!host) return;
  host.setAttribute("aria-busy", "false");
  const data = noteData || {};
  const accounts = noteAccountsOf(data);
  let roleCount = 0;
  let errorCount = 0;
  accounts.forEach((account) => {
    roleCount += noteRolesOf(account).length;
    errorCount += noteErrorsOf(account).length;
  });
  if (!accounts.length) {
    host.innerHTML = noteEmptyHtml("no-accounts");
    noteAnnounce("便笺已更新：还没有可查询的账号。");
    return;
  }
  if (roleCount === 0 && errorCount === 0) {
    host.innerHTML = noteEmptyHtml("no-roles");
    noteAnnounce("便笺已更新：暂无可查询的原神角色。");
    return;
  }
  const queriedAt = noteQueriedAt(data);
  const accountsHtml = accounts
    .map((account, index) => noteAccountHtml(account, index, queriedAt))
    .join("");
  const hint =
    roleCount === 0 && errorCount > 0
      ? `<div class="note-inline-hint">
          <svg aria-hidden="true"><use href="#i-info"></use></svg>
          <span>本次没有获取到角色数据，下面是查询过程中返回的提示，可稍后重试。</span>
        </div>`
      : "";
  host.innerHTML = `${hint}${accountsHtml}`;
  noteAnnounce(`便笺已更新：共 ${roleCount} 位角色，${errorCount} 条提示。`);
}

function noteRenderErrorState() {
  const host = $("noteContent");
  if (!host) return;
  host.setAttribute("aria-busy", "false");
  host.innerHTML = `<div class="note-state note-state--error" role="alert">
    <span class="note-state-icon" aria-hidden="true"><svg><use href="#i-alert"></use></svg></span>
    <h3>便笺加载失败</h3>
    <p>${escapeHtml(noteError || "查询实时便笺失败，请稍后重试。")}</p>
    <div class="note-state-actions">
      <button class="primary" type="button" data-note-action="retry">
        <svg><use href="#i-refresh"></use></svg><span>重试</span>
      </button>
    </div>
  </div>`;
}

function noteErrorMessage(error) {
  const status = Number(error?.status) || 0;
  const raw = String(error?.message ?? "").trim();
  if (status === 401 || raw === "未登录") {
    return "登录状态已失效，请刷新页面重新登录后再试。";
  }
  if (error instanceof SyntaxError || /Unexpected token|not valid JSON|JSON/i.test(raw)) {
    return "服务返回的数据格式异常，请稍后重试。";
  }
  if (
    !raw ||
    /Failed to fetch|NetworkError|Load failed|fetch failed|Network request failed/i.test(raw)
  ) {
    return status ? `查询失败（HTTP ${status}），请稍后重试。` : "无法连接服务，请检查网络后重试。";
  }
  return raw;
}

async function loadDailyNote({ autoVerify = true } = {}) {
  if (noteLoading) return;
  const seq = ++noteLoadSeq;
  noteRequested = true;
  noteLoading = true;
  noteError = "";
  noteData = null;
  noteUpdateControls();
  noteRenderLoadingState();
  noteRenderSummary();
  renderNotePreview();
  try {
    const data = await api("/api/daily-note", { cache: "no-store" });
    if (seq !== noteLoadSeq) return;
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("服务返回的数据格式异常，请稍后重试。");
    }
    if (data.ok === false) {
      throw new Error(String(data.error || "便笺查询失败，请稍后重试。"));
    }
    noteData = data;
    const queriedAt = noteQueriedAt(data);
    noteServerOffset = queriedAt > 0 ? queriedAt - Date.now() / 1000 : 0;
    noteLoading = false;
    noteRenderReadyState();
    noteRenderSummary();
    renderNotePreview();
    if (!noteVerificationTargets(data).length) {
      noteLastVerifySignature = "";
    }
    if (activeView === NOTE_VIEW) updateNoteLive();
    // 首页便笺预览也允许直接进入人机验证，不必先点开便笺页。
    if (autoVerify) maybeAutoVerifyNote();
  } catch (error) {
    if (seq !== noteLoadSeq) return;
    noteLoading = false;
    noteData = null;
    noteError = noteErrorMessage(error);
    noteSilenceAnnouncer();
    noteRenderErrorState();
    noteRenderSummary();
    renderNotePreview();
  } finally {
    if (seq === noteLoadSeq) noteUpdateControls();
    if (seq === noteLoadSeq) momoEmit("momo:note");
  }
}

function ensureNoteLoaded() {
  if (noteRequested || noteLoading) return;
  loadDailyNote();
}

function updateNoteLive() {
  if (noteLoading || !noteData) return;
  if (activeView === NOTE_VIEW) noteRenderNextFullSummary();
  document.querySelectorAll("[data-note-until]").forEach((el) => {
    const until = noteNumber(el.dataset.noteUntil, 0);
    const wasFull = until <= 0;
    const remaining = until > 0 ? until - noteNow() : 0;
    const isFull = remaining <= 0;
    el.classList.toggle("is-full", isFull);
    const text = el.querySelector("[data-note-countdown-text]");
    if (text) {
      if (isFull) text.textContent = wasFull ? "已回满" : "已到回满时间";
      else text.textContent = noteFormatRemaining(remaining);
    }
    el.title = isFull
      ? wasFull
        ? "已回满"
        : "按查询时的回满时间推算，请刷新便笺核实当前数值"
      : `预计 ${noteFormatDateTime(until)} 回满`;
  });
}

function noteViewCanAutoVerify() {
  return activeView === NOTE_VIEW || activeView === "home";
}

function maybeAutoVerifyNote() {
  if (!noteViewCanAutoVerify() || noteLoading || noteVerifying || !noteData) return;
  const next = noteVerificationTargets(noteData).find(
    (target) => target.signature !== noteLastVerifySignature,
  );
  if (!next) return;
  noteLastVerifySignature = next.signature;
  startNoteVerification(next.accountName, next.error);
}

async function startNoteVerification(accountName, error) {
  if (noteVerifying) return;
  noteVerifying = true;
  const payload = {
    account: String(accountName || ""),
    uid: String(error?.uid ?? "").trim(),
    server: String(error?.server ?? "").trim(),
    trace_id: String(error?.trace_id ?? "").trim(),
  };
  showToast("正在发起米游社安全验证…");
  try {
    const started = await api("/api/daily-note/verification/start", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (!started?.ok || !started?.id || !started?.captcha) {
      throw new Error("米游社没有返回有效的验证任务，请稍后重试");
    }
    if (!noteViewCanAutoVerify()) {
      // 申请验证期间用户已切走：不要在其它页面弹窗；清掉去重标记，回到首页/便笺时再自动发起。
      noteLastVerifySignature = "";
      return;
    }
    await loadScriptOnce("https://static.geetest.com/static/js/gt.0.4.9.js");
    await loadScriptOnce("https://static.geetest.com/v4/gt4.js");
    if (!noteViewCanAutoVerify()) {
      noteLastVerifySignature = "";
      return;
    }
    let validate;
    try {
      validate = await showGeetestDialog(started.captcha, {
        title: "米游社安全验证",
        subtitle: "请完成安全验证，通过后将自动重新查询实时便笺",
      });
    } catch (dialogError) {
      if (/取消/.test(String(dialogError?.message || ""))) {
        showToast("已取消安全验证");
        return;
      }
      throw dialogError;
    }
    if (!validate || typeof validate !== "object") {
      throw new Error("安全验证没有返回结果，请重试");
    }
    const completed = await api("/api/daily-note/verification/complete", {
      method: "POST",
      body: JSON.stringify({
        id: started.id,
        geetest_challenge: String(validate.geetest_challenge || validate.challenge || ""),
        geetest_validate: String(validate.geetest_validate || validate.validate || ""),
        geetest_seccode: String(validate.geetest_seccode || validate.seccode || ""),
      }),
    });
    if (!completed?.ok) {
      throw new Error("人机验证未通过，请重试");
    }
    showToast("安全验证已通过，正在重新查询实时便笺…");
    await loadDailyNote({ autoVerify: false });
  } catch (verifyError) {
    showToast(`安全验证失败：${verifyError?.message || "请稍后重试"}`);
  } finally {
    noteVerifying = false;
  }
}

// ---- 首页便笺预览：与便笺页共享 noteData / 加载器 / 倒计时 -------------------
function notePreviewCountdown(state) {
  if (state.full) {
    return { cls: " is-full", attr: ' data-note-until="0"', title: "已回满", text: "已回满" };
  }
  if (state.known && state.fullAt > 0) {
    return {
      cls: "",
      attr: ` data-note-until="${Math.round(state.fullAt)}"`,
      title: `预计 ${noteFormatDateTime(state.fullAt)} 回满`,
      text: noteFormatRemaining(state.fullAt - noteNow()),
    };
  }
  return {
    cls: " is-unknown",
    attr: "",
    title: "接口没有给出回满时间",
    text: "回满时间未知",
  };
}

function notePreviewResourceHtml(kind, resource, { roleLabel = "", fetchedAt = 0 } = {}) {
  const isCoin = kind === "home_coin";
  const title = isCoin ? "洞天财瓮" : "原粹树脂";
  const icon = isCoin ? "i-teapot" : "i-resin";
  const rowClass = isCoin ? "note-preview-res--coin" : "note-preview-res--resin";
  const tag = isCoin ? `<span class="note-preview-tag">洞天宝钱</span>` : "";
  const state = noteResourceState(resource, fetchedAt);
  if (!state) {
    return `<div class="note-preview-res ${rowClass} note-preview-res--empty">
      <span class="note-preview-res-icon" aria-hidden="true"><svg><use href="#${icon}"></use></svg></span>
      <span class="note-preview-res-label">${title}</span>${tag}
      <span class="note-preview-res-empty">${isCoin ? "暂未开启洞天" : "暂未获取到树脂数据"}</span>
    </div>`;
  }
  const percent = Math.min(100, Math.max(0, (state.current / state.max) * 100));
  const percentText = `${Math.round(percent * 10) / 10}%`;
  const ariaNow = Math.min(state.current, state.max);
  const countdown = notePreviewCountdown(state);
  const valueText = `${state.current} / ${state.max}，${
    state.full ? "已回满" : state.known ? countdown.text : "回满时间未知"
  }`;
  return `<div class="note-preview-res ${rowClass}">
    <span class="note-preview-res-icon" aria-hidden="true"><svg><use href="#${icon}"></use></svg></span>
    <span class="note-preview-res-label">${title}</span>${tag}
    <span class="note-preview-res-value"><strong>${state.current}</strong><span> / ${state.max}</span></span>
    <span class="note-preview-mini-bar" role="progressbar" aria-label="${escapeAttr(roleLabel ? `${roleLabel}的${title}` : title)}" aria-valuemin="0" aria-valuemax="${state.max}" aria-valuenow="${ariaNow}" aria-valuetext="${escapeAttr(valueText)}">
      <span class="note-preview-mini-fill${state.current > 0 ? " has-value" : ""}" style="width:${percentText}"></span>
    </span>
    <span class="note-countdown note-preview-countdown${countdown.cls}"${countdown.attr} title="${escapeAttr(countdown.title)}">
      <svg class="note-countdown-clock" aria-hidden="true"><use href="#i-clock"></use></svg>
      <svg class="note-countdown-check" aria-hidden="true"><use href="#i-check"></use></svg>
      <span data-note-countdown-text>${escapeHtml(countdown.text)}</span>
    </span>
  </div>`;
}

function notePreviewRoleHtml(role, accountName, queriedAt = 0) {
  const nickname = String(role.nickname ?? "").trim() || "未命名角色";
  const uid = String(role.uid ?? "").trim();
  const serverName = String(role.server_name ?? role.server ?? "").trim();
  const fetchedAt = noteNumber(role.fetched_at, 0) || noteNumber(queriedAt, 0);
  const tone = notePickTone(`${uid}:${nickname}`);
  const initial = noteInitial(nickname, "旅");
  const metaParts = [];
  if (serverName) metaParts.push(serverName);
  if (accountName) metaParts.push(`账号 ${accountName}`);
  const metaText = metaParts.join(" · ");
  const roleLabel = accountName ? `${nickname}（${accountName}）` : nickname;
  return `<article class="note-preview-role" role="listitem">
    <div class="note-preview-role-head">
      <span class="note-preview-avatar note-tone-${tone}" aria-hidden="true">${escapeHtml(initial)}</span>
      <strong class="note-preview-name" title="${escapeAttr(nickname)}">${escapeHtml(nickname)}</strong>
      ${
        metaText
          ? `<span class="note-preview-meta" title="${escapeAttr(metaText)}">${escapeHtml(metaText)}</span>`
          : ""
      }
    </div>
    ${notePreviewResourceHtml("resin", role.resin, { roleLabel, fetchedAt })}
    ${notePreviewResourceHtml("home_coin", role.home_coin, { roleLabel, fetchedAt })}
  </article>`;
}

function notePreviewAlertsHtml(data) {
  const accounts = noteAccountsOf(data);
  const targets = noteVerificationTargets(data);
  const targetErrors = new Set(targets.map((target) => target.error));
  const otherErrors = [];
  accounts.forEach((account) => {
    noteErrorsOf(account).forEach((error) => {
      if (!targetErrors.has(error)) otherErrors.push(error);
    });
  });
  const parts = [];
  if (targets.length) {
    const accountCount = new Set(targets.map((target) => target.accountName)).size;
    let badge = "1 个账号";
    let detail = "完成米游社安全验证后会自动重新查询；也可以先在米游社 App 打开一次「实时便笺」。";
    if (accountCount > 1) {
      badge = `${accountCount} 个账号`;
      detail = `${accountCount} 个账号需要完成米游社安全验证，完成后会自动重新查询。`;
    } else if (targets.length > 1) {
      badge = `${targets.length} 个角色`;
      detail = `该账号有 ${targets.length} 个角色需要完成米游社安全验证，完成后会自动重新查询。`;
    }
    parts.push(`<div class="note-preview-alert note-preview-alert--verify" role="alert">
      <span class="note-preview-alert-icon" aria-hidden="true"><svg><use href="#i-shield"></use></svg></span>
      <div class="note-preview-alert-copy">
        <div class="note-preview-alert-head">
          <strong>需要完成人机验证</strong>
          <span class="note-preview-alert-badge">${escapeHtml(badge)}</span>
        </div>
        <span class="note-preview-alert-detail">${escapeHtml(detail)}</span>
      </div>
      <button class="primary note-preview-verify-btn" type="button" data-note-preview-action="verify" title="在首页完成米游社安全验证">
        <svg><use href="#i-shield"></use></svg><span>去验证</span>
      </button>
    </div>`);
  }
  if (otherErrors.length) {
    const first = otherErrors[0];
    const message = String(first?.message ?? "").trim() || "查询失败，请稍后重试。";
    const hint = String(first?.hint ?? "").trim();
    const count = otherErrors.length;
    const title = count > 1 ? `${count} 条查询提示` : message;
    const detail =
      count > 1
        ? `${message}（其余 ${count - 1} 条请查看完整便笺）`
        : hint || "可刷新重试，或查看完整便笺。";
    parts.push(`<div class="note-preview-alert note-preview-alert--error" role="alert">
      <span class="note-preview-alert-icon" aria-hidden="true"><svg><use href="#i-alert"></use></svg></span>
      <div class="note-preview-alert-copy">
        <div class="note-preview-alert-head">
          <strong>${escapeHtml(title)}</strong>
          ${count === 1 ? `<span class="note-preview-alert-badge">1 条提示</span>` : ""}
        </div>
        <span class="note-preview-alert-detail"${detail.length > 28 ? ` title="${escapeAttr(detail)}"` : ""}>${escapeHtml(detail)}</span>
      </div>
      <button class="ghost note-preview-alert-link" type="button" data-note-preview-action="open-note" title="查看完整便笺">
        <span>查看完整便笺</span>
      </button>
    </div>`);
  }
  return parts.join("");
}

function notePreviewEmptyHtml(kind) {
  if (kind === "no-accounts") {
    return `<div class="note-preview-state note-preview-state--empty" role="status">
      <span class="note-preview-state-icon" aria-hidden="true"><svg><use href="#i-user"></use></svg></span>
      <div class="note-preview-state-copy">
        <strong>还没有可查询的账号</strong>
        <span>添加并登录国服账号后，这里会显示原粹树脂与洞天财瓮。</span>
      </div>
    </div>`;
  }
  return `<div class="note-preview-state note-preview-state--empty" role="status">
    <span class="note-preview-state-icon" aria-hidden="true"><svg><use href="#i-note"></use></svg></span>
    <div class="note-preview-state-copy">
      <strong>暂无可查询的原神角色</strong>
      <span>请确认账号已登录并绑定国服原神角色，然后刷新重试。</span>
    </div>
  </div>`;
}

function notePreviewIdleHtml() {
  return `<div class="note-preview-state note-preview-state--idle">
    <span class="note-preview-state-icon" aria-hidden="true"><svg><use href="#i-note"></use></svg></span>
    <div class="note-preview-state-copy">
      <strong>便笺预览还没有加载</strong>
      <span>点击「刷新」获取原粹树脂与洞天财瓮的最新状态。</span>
    </div>
  </div>`;
}

function notePreviewErrorStateHtml() {
  return `<div class="note-preview-state note-preview-state--error" role="alert">
    <span class="note-preview-state-icon" aria-hidden="true"><svg><use href="#i-alert"></use></svg></span>
    <div class="note-preview-state-copy">
      <strong>便笺加载失败</strong>
      <span>${escapeHtml(noteError || "查询实时便笺失败，请稍后重试。")}</span>
    </div>
    <button class="ghost note-preview-state-btn" type="button" data-note-preview-action="retry" title="重新查询实时便笺">
      <svg><use href="#i-refresh"></use></svg><span>重试</span>
    </button>
  </div>`;
}

function notePreviewSkeletonHtml() {
  const skRole = `<div class="note-preview-sk-role">
    <div class="note-preview-sk-row">
      <span class="sk sk-mini-avatar"></span>
      <span class="sk" style="width:66px"></span>
      <span class="sk" style="width:82px; margin-left:auto"></span>
    </div>
    <div class="note-preview-sk-row">
      <span class="sk sk-mini-icon"></span>
      <span class="sk" style="width:42px"></span>
      <span class="sk" style="width:52px; margin-left:auto"></span>
      <span class="sk sk-mini-bar"></span>
    </div>
    <div class="note-preview-sk-row">
      <span class="sk sk-mini-icon"></span>
      <span class="sk" style="width:42px"></span>
      <span class="sk" style="width:52px; margin-left:auto"></span>
      <span class="sk sk-mini-bar"></span>
    </div>
  </div>`;
  return `<div class="note-preview-loading-block">
    <p class="note-preview-loading" role="status"><span class="note-loading-spin" aria-hidden="true"></span><span>正在查询实时便笺…</span></p>
    <div class="note-preview-skeleton" aria-hidden="true">${skRole}${skRole}</div>
  </div>`;
}

function notePreviewFooterHtml() {
  let updatedText = "尚未查询";
  let updatedTitle = "";
  if (noteLoading) {
    updatedText = "正在更新…";
  } else if (noteError) {
    updatedText = "更新失败";
  } else if (noteData) {
    const at = noteQueriedAt(noteData);
    updatedText = at ? `更新于 ${noteFormatDateTime(at, { withYear: false })}` : "更新时间未知";
    updatedTitle = at ? noteFormatDateTime(at) : "";
  } else if (noteRequested) {
    updatedText = "尚未更新";
  }
  const loadingAttr = noteLoading ? ` disabled aria-busy="true"` : "";
  return `<div class="note-preview-foot">
    <span class="note-preview-updated"${updatedTitle ? ` title="${escapeAttr(updatedTitle)}"` : ""}>
      <svg aria-hidden="true"><use href="#i-clock"></use></svg>${escapeHtml(updatedText)}
    </span>
    <div class="note-preview-actions">
      <button class="ghost note-preview-refresh${noteLoading ? " is-loading" : ""}" id="notePreviewRefreshBtn" type="button" data-note-preview-action="refresh" aria-label="刷新便笺预览" title="重新查询实时便笺"${loadingAttr}>
        <svg><use href="#i-refresh"></use></svg><span id="notePreviewRefreshLabel">${noteLoading ? "查询中…" : "刷新"}</span>
      </button>
      <button class="ghost note-preview-open" type="button" data-note-preview-action="open-note" title="打开完整便笺页查看更多信息">
        <span>查看完整便笺</span><span class="note-preview-arrow" aria-hidden="true">→</span>
      </button>
    </div>
  </div>`;
}

function renderNotePreview() {
  const host = $("notePreview");
  if (!host) return;
  const footer = notePreviewFooterHtml();
  if (noteLoading) {
    host.setAttribute("aria-busy", "true");
    host.innerHTML = `${notePreviewSkeletonHtml()}${footer}`;
    return;
  }
  host.setAttribute("aria-busy", "false");
  if (noteError) {
    host.innerHTML = `${notePreviewErrorStateHtml()}${footer}`;
    return;
  }
  if (!noteData) {
    host.innerHTML = `${notePreviewIdleHtml()}${footer}`;
    return;
  }
  const accounts = noteAccountsOf(noteData);
  let roleCount = 0;
  let errorCount = 0;
  accounts.forEach((account) => {
    roleCount += noteRolesOf(account).length;
    errorCount += noteErrorsOf(account).length;
  });
  if (!accounts.length) {
    host.innerHTML = `${notePreviewEmptyHtml("no-accounts")}${footer}`;
    return;
  }
  if (roleCount === 0 && errorCount === 0) {
    host.innerHTML = `${notePreviewEmptyHtml("no-roles")}${footer}`;
    return;
  }
  const queriedAt = noteQueriedAt(noteData);
  const roleHtml = [];
  accounts.forEach((account) => {
    const accountName = String(account.name ?? "").trim();
    noteRolesOf(account).forEach((role) => {
      roleHtml.push(notePreviewRoleHtml(role, accountName, queriedAt));
    });
  });
  const alertsHtml = notePreviewAlertsHtml(noteData);
  const rolesHtml = roleHtml.length
    ? `<div class="note-preview-list" role="list" aria-label="角色便笺" tabindex="0">${roleHtml.join("")}</div>`
    : "";
  const noRoleHint =
    roleCount === 0 && alertsHtml
      ? `<p class="note-preview-mutedline">本次没有获取到角色数据，下面是查询提示。</p>`
      : "";
  const alerts = alertsHtml ? `<div class="note-preview-alerts">${alertsHtml}</div>` : "";
  host.innerHTML = `<p class="note-sr-only" role="status">${escapeHtml(
    `便笺预览已更新：共 ${roleCount} 位角色，${errorCount} 条提示。`,
  )}</p>${noRoleHint}${rolesHtml}${alerts}${footer}`;
}

function bindNoteEvents() {
  const refresh = $("noteRefreshBtn");
  if (refresh) {
    refresh.addEventListener("click", () => {
      if (noteLoading) return;
      noteLastVerifySignature = "";
      loadDailyNote();
    });
  }
  const host = $("noteContent");
  if (host) {
    host.addEventListener("click", (event) => {
      const target = event.target?.closest?.("[data-note-action]");
      if (!target || target.disabled) return;
      const action = target.dataset.noteAction;
      if (action === "retry") {
        noteLastVerifySignature = "";
        loadDailyNote();
      } else if (action === "verify") {
        const accountName = String(target.dataset.noteAccount || "");
        const uid = String(target.dataset.noteUid || "");
        const found = noteFindVerificationTarget(accountName, uid);
        if (found) {
          startNoteVerification(found.accountName, found.error);
        } else {
          showToast("该验证任务已失效，请点击「刷新便笺」后重试");
        }
      } else if (action === "goto-dashboard") {
        switchView("dashboard");
      }
    });
  }
  const preview = $("notePreview");
  if (preview) {
    preview.addEventListener("click", (event) => {
      const target = event.target?.closest?.("[data-note-preview-action]");
      if (!target || target.disabled) return;
      const action = target.dataset.notePreviewAction;
      if (action === "refresh" || action === "retry") {
        if (noteLoading) return;
        noteLastVerifySignature = "";
        loadDailyNote();
      } else if (action === "verify") {
        // 首页即可发起验证，避免必须先点开便笺菜单才弹验证码。
        noteLastVerifySignature = "";
        maybeAutoVerifyNote();
      } else if (action === "open-note") {
        switchView("note");
      }
    });
  }
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) updateNoteLive();
    });
  }
  renderNotePreview();
}

function bindEvents() {
  bindDeviceEvents();
  bindUpdateEvents();
  bindDesktopEvents();
  bindExternalLinks();
  document.querySelectorAll("summary button, summary input")
      .forEach((control) => {
        control.addEventListener("click", (event) => event.stopPropagation());
      });
  bindShopEvents();
  bindNoteEvents();
  document.addEventListener("change", (event) => {
    if (event.target?.matches?.("[data-account-cloud-game]")) {
      syncAccountCloudBadge(event.target.closest(".account-row"));
    }
    if (event.target?.matches?.("[data-autosave]")) {
      scheduleAutoSave();
    }
  });
  document.addEventListener("input", (event) => {
    if (
        event.target?.matches?.(
            'input[type="time"][data-autosave], input[type="datetime-local"][data-autosave], input[type="number"][data-autosave], input[type="text"][data-autosave], select[data-autosave]',
        )
    ) {
      scheduleAutoSave();
    }
  });
  $("refreshBtn")?.addEventListener("click", () => {
    if (noteLoading) return;
    noteLastVerifySignature = "";
    loadDailyNote();
    refreshStatus().catch(() => {});
  });
  $("runBtn")?.addEventListener("click", () =>
      runNow().catch((error) => showToast(error.message)),
  );
  $("dailyTasks")?.addEventListener("click", (event) => {
    const button = event.target?.closest?.("[data-daily-tasks-run]");
    if (!button || button.disabled) return;
    runNow().catch((error) => showToast(error.message));
  });
  $("logs")?.addEventListener("scroll", () => {
    logsPinnedToBottom = isScrolledNearBottom($("logs"));
  });
  document.querySelectorAll("[data-view]").forEach((button) => {
    button.addEventListener("click", () => switchView(button.dataset.view));
  });

}

bindEvents();
initPanelState();
if (typeof window !== "undefined") {
  window.addEventListener("scroll", scheduleLogFit, { passive: true });
  window.addEventListener("resize", scheduleLogFit);
}
switchView(activeView, { animate: false });

function startApp() {
  // 首次渲染后按当前账号查询；从 WebView 后退恢复页面时也更新一次。
  accountBalances.clear();
  window.onpageshow = (event) => {
    if (event.persisted) refreshAccountBalances();
  };
  initSelectArrows()
  injectArrowSymbol()
  loadConfig()
    .then(() => {
      // 账号面板就绪后自动加载一次首页便笺预览；进入便笺页时复用同一份 noteData，不再重复请求。
      ensureNoteLoaded();
      return refreshStatus();
    })
    .catch((error) => {
      showToast(error.message);
    });
  setInterval(updateShopCountdowns, 1000);
  setInterval(updateNoteLive, 1000);
  setInterval(() => {
    refreshStatus().catch(() => {});
  }, 3000);
}

// 新壳层（home / settings / drawer）通过这里的只读快照和动作入口复用原有业务逻辑。
window.MomoLegacy = {
  api,
  showToast,
  runNow,
  refreshStatus,
  loadDailyNote,
  loadDesktopInfo,
  saveDesktopSettings,
  hasUnsavedDesktopChanges,
  guardUnsavedDesktopChanges,
  launchGame,
  openUpdatePanel,
  checkForUpdate,
  loadConfig,
  refreshAccountBalances,
  autoSaveConfig,
  switchView,
  get apiReady() { return true; },
  getConfig: () => config,
  getNoteData: () => noteData,
  getNoteLoading: () => noteLoading,
  getNoteError: () => noteError,
  getNoteRequested: () => noteRequested,
  getDesktopInfo: () => desktopInfo,
  getDesktopLoading: () => desktopLoading,
  getDesktopError: () => desktopLoadError,
  getUpdateState: () => updateState,
  getLastStatus: () => lastStatus,
  getActiveView: () => activeView,
  getAccounts: () => (config && Array.isArray(config.accounts) ? config.accounts : []),
  getAccountAvatarUrl: accountAvatarUrl,
};

startApp();
