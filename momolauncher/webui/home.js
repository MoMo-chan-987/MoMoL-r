/* MoMoLauncher — launch-first home: compact HUD, official dispatch, onboarding. */
(function () {
  "use strict";

  const NEWS_URL = "https://ys.mihoyo.com/main/news";
  const ACCOUNT_KEY = "momolauncher.displayAccount";
  const ROLE_KEY = "momolauncher.displayRole";
  const ONBOARDING_KEY = "momolauncher.onboardingDismissed";
  const DEFAULT_AVATAR = "/assets/momo-avatar.png";
  const reducedMotion = Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  const ui = {
    accountOpen: false,
    newsTab: "activity",
    bannerIndex: 0,
    bannerPaused: false,
    bannerHovered: false,
    bannerFocused: false,
    heroRequestedUrl: "",
    heroLoadedUrl: "",
    heroAttempt: 0,
    heroLoading: false,
    heroFailed: false,
    heroRequestSeq: 0,
    heroRetryTimer: 0,
    heroObjectUrl: "",
    bannerTimer: null,
  };

  function L() { return window.MomoLegacy || {}; }
  function O() { return window.MomoOfficial || {}; }
  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? "" : value)
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }
  function svg(name, size, cls) {
    return `<svg class="${cls || "ic"}" width="${size || 18}" height="${size || 18}" viewBox="0 0 24 24" aria-hidden="true"><use href="#${name}"></use></svg>`;
  }
  function readStore(key) {
    try { return String(localStorage.getItem(key) || ""); } catch { return ""; }
  }
  function writeStore(key, value) {
    try { if (value) localStorage.setItem(key, String(value)); else localStorage.removeItem(key); } catch {}
  }
  function switched() {
    if (!L().getConfig) return;
    try {
      if (L().getActiveView && L().getActiveView() !== "home") return;
    } catch {}
  }

  function accountKey(account) {
    return String((account && (account.stuid || account.name)) || "");
  }
  function avatarUrl(account) {
    if (!account || !account.stuid || typeof L().getAccountAvatarUrl !== "function") return "";
    return String(L().getAccountAvatarUrl(account) || "");
  }
  function avatarMarkup(account, className) {
    const url = avatarUrl(account);
    const uid = String((account && account.stuid) || "");
    const attrs = url && uid ? ` data-avatar-uid="${esc(uid)}"` : "";
    return `<img${className ? ` class="${esc(className)}"` : ""} src="${esc(url || DEFAULT_AVATAR)}"${attrs} referrerpolicy="no-referrer" alt="">`;
  }
  function loggedAccounts() {
    const config = L().getConfig ? L().getConfig() : null;
    const list = config && Array.isArray(config.accounts) ? config.accounts : [];
    return list.filter((account) => account && account.stuid);
  }
  function noteAccounts() {
    const note = L().getNoteData ? L().getNoteData() : null;
    return note && Array.isArray(note.accounts) ? note.accounts : [];
  }
  function noteAccountFor(account) {
    if (!account) return null;
    const name = String(account.name || "");
    return noteAccounts().find((item) => item && String(item.name || "") === name) || null;
  }
  function rolesFor(account) {
    const entry = noteAccountFor(account);
    return entry && Array.isArray(entry.roles) ? entry.roles : [];
  }
  function currentAccount() {
    const accounts = loggedAccounts();
    if (!accounts.length) return null;
    const stored = readStore(ACCOUNT_KEY);
    if (stored) {
      const hit = accounts.find((account) => accountKey(account) === stored);
      if (hit) return hit;
    }
    return accounts[0];
  }
  function roleKey(role) {
    return String((role && (role.uid || role.nickname || role.name)) || "");
  }
  function currentRole(account) {
    if (!account) return null;
    const roles = rolesFor(account);
    if (!roles.length) return null;
    const stored = readStore(ROLE_KEY);
    if (stored) {
      const hit = roles.find((role) => roleKey(role) === stored);
      if (hit) return hit;
    }
    return roles[0];
  }
  function noteLoading() { return Boolean(L().getNoteLoading && L().getNoteLoading()); }
  function noteError() { return String((L().getNoteError && L().getNoteError()) || ""); }
  function noteData() { return L().getNoteData ? L().getNoteData() : null; }
  function status() { return L().getLastStatus ? L().getLastStatus() : null; }
  function desktopInfo() { return L().getDesktopInfo ? L().getDesktopInfo() : null; }
  function feed() { return O().getFeed ? O().getFeed() : null; }
  function noteRequested() { return Boolean(L().getNoteRequested && L().getNoteRequested()); }

  function greeting() {
    const hour = new Date().getHours();
    if (hour < 5) return "夜深了";
    if (hour < 11) return "早上好";
    if (hour < 14) return "中午好";
    if (hour < 18) return "下午好";
    return "晚上好";
  }

  function resourceInfo(resource) {
    if (!resource || typeof resource !== "object") return null;
    const current = Number(resource.current) || 0;
    const max = Number(resource.max) || 0;
    if (max <= 0) return null;
    let hint = "";
    if (typeof noteResourceState === "function") {
      const state = noteResourceState(resource);
      if (state && state.known) {
        if (state.full) hint = "已回满";
        else if (typeof noteFormatRemaining === "function") hint = "回满：" + noteFormatRemaining(state.remaining);
      }
    }
    if (!hint && Number(resource.recovery_seconds) > 0 && typeof noteFormatRemaining === "function") {
      hint = "回满：" + noteFormatRemaining(Number(resource.recovery_seconds));
    }
    return { current, max, pct: Math.max(0, Math.min(100, (current / max) * 100)), hint };
  }

  function renderHud() {
    const host = $("mmHud");
    if (!host) return;
    const account = currentAccount();
    if (!account) {
      const guestHeader = `<button class="hud-account" type="button" data-mm-account-toggle aria-haspopup="dialog" aria-expanded="${ui.accountOpen}"><span class="hud-avatar guest">${svg("i-user", 15)}</span><span class="hud-account-copy"><strong>未登录</strong><small>查看账号</small></span>${svg("i-chevron-right", 13)}</button>`;
      // 启动准备阶段（尚未点「稍后设置」）保持最初的紧凑胶囊，不展示数据行。
      if (readStore(ONBOARDING_KEY) !== "1") {
        host.className = "hud is-guest is-guest-compact";
        host.innerHTML = guestHeader;
        return;
      }
      // 点击「稍后设置」后套用与已登录 HUD 相同的卡片结构与资源行，只替换为未登录文案和占位数据。
      host.className = "hud is-guest";
      const placeholderRow = (icon, barClass, label) => `<div class="hud-res is-placeholder"><span class="hud-res-icon ${icon}">${svg(icon === "resin" ? "i-resin" : "i-teapot", 15)}</span><div class="hud-res-main"><div class="hud-res-head"><span>${label}</span><span class="hud-res-num"><strong>—</strong></span></div><div class="bar"><span class="${barClass}" style="width:0%"></span></div></div></div>`;
      host.innerHTML = `${guestHeader}<div class="hud-resources">${placeholderRow("resin", "bar-lav", "原粹树脂")}${placeholderRow("teapot", "bar-rose", "洞天宝钱")}</div>`;
      return;
    }
    host.className = "hud";
    const role = currentRole(account);
    const loading = noteLoading();
    const err = noteError();
    const roles = rolesFor(account);
    const roleText = role ? [role.nickname || role.name, role.server_name || role.server].filter(Boolean).join(" · ") : loading ? "读取角色中…" : roles.length ? "暂无角色数据" : noteRequested() ? "暂未读取到角色" : "等待查询";
    let rows = "";
    if (!role) {
      rows = `<div class="hud-res is-placeholder"><span class="hud-res-icon resin">${svg("i-resin", 15)}</span><div class="hud-res-main"><div class="hud-res-head"><span>原粹树脂</span><span class="hud-res-num"><strong>—</strong></span></div><div class="bar"><span class="bar-lav" style="width:0%"></span></div></div></div>
        <div class="hud-res is-placeholder"><span class="hud-res-icon coin">${svg("i-teapot", 15)}</span><div class="hud-res-main"><div class="hud-res-head"><span>洞天宝钱</span><span class="hud-res-num"><strong>—</strong></span></div><div class="bar"><span class="bar-rose" style="width:0%"></span></div></div></div>`;
      if (err) {
        rows += `<div class="hud-error"><span>便笺读取失败</span><button type="button" data-mm-note-retry>重试</button></div>`;
      }
    } else {
      const resin = resourceInfo(role.resin);
      const coin = resourceInfo(role.home_coin);
      const rowHtml = (kind, label, iconName, res, barClass) => {
        const info = res;
        const value = info ? `<strong>${esc(info.current)}</strong><em>/${esc(info.max)}</em>` : `<strong>—</strong>`;
        return `<div class="hud-res" title="${esc(info && info.hint ? info.hint : label)}"><span class="hud-res-icon ${kind === "resin" ? "resin" : "coin"}">${svg(iconName, 15)}</span><div class="hud-res-main"><div class="hud-res-head"><span>${label}</span><span class="hud-res-num">${value}</span></div><div class="bar"><span class="${barClass}" style="width:${info ? info.pct.toFixed(1) : 0}%"></span></div></div></div>`;
      };
      rows = rowHtml("resin", "原粹树脂", "i-resin", resin, "bar-lav") + rowHtml("coin", "洞天宝钱", "i-teapot", coin, "bar-rose");
      if (err) rows += `<div class="hud-error"><span>便笺读取失败</span><button type="button" data-mm-note-retry>重试</button></div>`;
    }
    host.innerHTML = `<button class="hud-account" type="button" data-mm-account-toggle aria-haspopup="dialog" aria-expanded="${ui.accountOpen}">${avatarMarkup(account, "hud-avatar")}<span class="hud-account-copy"><strong>${greeting()}，${esc(account.name || "旅行者")}</strong><small>${esc(roleText)}</small></span>${svg("i-chevron-right", 13)}</button><div class="hud-resources">${rows}</div>`;
  }

  function renderAvatar() {
    const account = currentAccount();
    const img = $("mmAvatarImg");
    if (img) {
      const url = avatarUrl(account);
      img.referrerPolicy = "no-referrer";
      if (url) {
        img.dataset.avatarUid = String(account.stuid || "");
        img.src = url;
      } else {
        delete img.dataset.avatarUid;
        img.src = DEFAULT_AVATAR;
      }
    }
    const presence = $("mmPresence");
    if (presence) presence.classList.toggle("is-guest", !account);
    const btn = $("mmAvatarBtn");
    if (btn) {
      btn.setAttribute("data-tip", account ? "当前账号 · " + (account.name || "") : "未登录，查看账号");
      btn.setAttribute("aria-label", account ? "切换当前展示账号：" + (account.name || "") : "未登录，查看账号");
      btn.setAttribute("title", account ? account.name || "" : "未登录");
    }
  }

  function renderPopover() {
    const pop = $("mmAccountPop");
    if (!pop) return;
    if (!ui.accountOpen) {
      pop.hidden = true;
      pop.innerHTML = "";
      return;
    }
    const accounts = loggedAccounts();
    const account = currentAccount();
    const roles = account ? rolesFor(account) : [];
    const role = currentRole(account);
    const list = accounts.length
      ? accounts.map((item) => {
          const selected = account && accountKey(item) === accountKey(account);
          return `<button class="pop-account${selected ? " is-selected" : ""}" type="button" data-mm-select-account="${esc(accountKey(item))}">${avatarMarkup(item)}<span class="pop-account-copy"><strong>${esc(item.name || "未命名账号")}</strong><small>UID ${esc(item.stuid || "")}</small></span>${selected ? svg("i-check", 15) : ""}</button>`;
        }).join("")
      : `<div class="pop-empty">${svg("i-user", 22)}<strong>还没有登录账号</strong><span>登录后可在首页查看树脂、宝钱与今日签到。</span></div>`;
    const roleRow = role
      ? `<div class="pop-roles"><span class="pop-label">当前角色</span><div class="pop-role-list">${roles.map((item) => `<button class="pop-role${roleKey(item) === roleKey(role) ? " is-selected" : ""}" type="button" data-mm-select-role="${esc(roleKey(item))}">${svg("i-user", 12)}${esc(item.nickname || item.name || "角色")}</button>`).join("")}</div></div>`
      : "";
    pop.innerHTML = `<div class="pop-head"><span class="eyebrow">DISPLAY ACCOUNT</span><button class="icon-btn tiny" type="button" data-mm-account-close aria-label="关闭">${svg("i-x", 13)}</button></div>${list}${roleRow}<div class="pop-foot"><span class="muted">只影响首页头像与速览</span><button class="text-btn" type="button" data-mm-manage-accounts>管理账号${svg("i-arrow", 12)}</button></div>`;
    pop.hidden = false;
  }

  function onboardingSteps() {
    const info = desktopInfo();
    const accounts = loggedAccounts();
    const loggedIn = accounts.length > 0;
    const pathOk = Boolean(info && info.local !== false && info.game_path_valid === true);
    const exmOk = Boolean(info && info.local !== false && info.exm_available !== false);
    return [
      { n: 1, title: "登录米游社账号", desc: "可选：同步树脂、便笺与每日签到", done: loggedIn, action: "mm-go-login", btn: "去登录" },
      { n: 2, title: "设置原神路径", desc: "帮助 Ex_M 找到 YuanShen.exe", done: pathOk, action: "mm-go-startup", btn: "去设置" },
      { n: 3, title: "检查 Ex_M 启动环境", desc: exmOk ? "启动环境已就绪" : "未找到 loader.release.exe", done: exmOk, action: "mm-go-startup", btn: "去设置" },
    ];
  }

  function renderOnboarding() {
    const host = $("mmOnboarding");
    if (!host) return false;
    const dismissed = readStore(ONBOARDING_KEY) === "1";
    const steps = onboardingSteps();
    const done = steps.filter((step) => step.done).length;
    const allDone = done === steps.length;
    const show = !dismissed && !allDone;
    if (!show) {
      host.hidden = true;
      host.innerHTML = "";
      return false;
    }
    const missing = steps.filter((step) => !step.done);
    const countText = missing.length === 1 ? "一步" : missing.length === 2 ? "两步" : "三步";
    const sub = missing.length === 1 && missing[0].action === "mm-go-login"
      ? "只剩可选的账号登录；也可以直接启动原神。"
      : "还差" + countText + "，就能开始提瓦特之旅。";
    host.innerHTML = `<div class="ob-head"><div><div class="eyebrow">FIRST RUN</div><h2>启动准备</h2><p>${esc(sub)}</p></div><span class="ob-count">${done}<span>/3</span></span></div><div class="ob-steps">${steps.map((step) => `<div class="ob-step is-${step.done ? "done" : "pending"}"><span class="ob-index">${step.done ? svg("i-check", 13) : step.n}</span><div class="ob-copy"><strong>${esc(step.title)}</strong><p>${esc(step.desc)}</p></div>${step.done ? `<span class="ob-ready">${svg("i-check", 15)}已就绪</span>` : `<button class="ob-btn" type="button" data-mm-action="${step.action}">${esc(step.btn)}</button>`}</div>`).join("")}</div><div class="ob-foot"><button class="text-btn" type="button" data-mm-onboarding-dismiss>稍后设置</button><span>三项完成后自动隐藏</span></div>`;
    host.hidden = false;
    return true;
  }

  function brandStageCopy(mode) {
    const eyebrow = $("mmBrandEyebrow");
    const title = $("mmBrandTitle");
    const copy = $("mmBrandCopy");
    if (!eyebrow || !title || !copy) return;
    if (mode === "loading") {
      eyebrow.textContent = "MOMO · OFFICIAL STAGE";
      title.innerHTML = "正在载入<br><em>提瓦特</em>的主视觉…";
      copy.textContent = "官方主视觉正在加载；载入完成后会自动替换本地舞台。";
    } else {
      eyebrow.textContent = "MOMO · LOCAL STAGE";
      title.innerHTML = "今晚，也去<br><em>提瓦特</em>看看吧。";
      copy.textContent = "官方内容暂时不可用，或已在设置中关闭。这是 MoMo 自己的舞台。";
    }
  }

  function clearHeroTimer() {
    if (ui.heroRetryTimer) {
      clearTimeout(ui.heroRetryTimer);
      ui.heroRetryTimer = 0;
    }
  }

  function revokeHeroObjectUrl() {
    if (ui.heroObjectUrl) {
      try { URL.revokeObjectURL(ui.heroObjectUrl); } catch {}
      ui.heroObjectUrl = "";
    }
  }

  function stopHeroLoading() {
    ui.heroRequestSeq += 1;
    clearHeroTimer();
    ui.heroLoading = false;
  }

  function scheduleHeroRetry() {
    if (ui.heroRetryTimer || !ui.heroRequestedUrl) return;
    const delays = [1500, 3000, 6000, 10000, 20000, 30000];
    const delay = delays[Math.min(Math.max(ui.heroAttempt - 1, 0), delays.length - 1)];
    ui.heroRetryTimer = setTimeout(() => {
      ui.heroRetryTimer = 0;
      if (ui.heroRequestedUrl && !ui.heroLoading) loadHero(ui.heroRequestedUrl);
    }, delay);
  }

  /* 先用 fetch 等后端把官方图下载/缓存好，再用 blob URL 显示。
     首页首次打开时 CDN 可能很慢；不再依赖 <img> 自身的超时，也不把一次失败当成永久失败。 */
  function loadHero(url) {
    const img = $("mmHeroArt");
    const brand = $("mmBrandStage");
    const scrim = $("mmHeroScrim");
    if (!img || !brand || !scrim) return;
    const seq = ++ui.heroRequestSeq;
    ui.heroAttempt += 1;
    ui.heroLoading = true;
    ui.heroFailed = false;
    ui.heroLoadedUrl = "";
    brandStageCopy("loading");
    img.hidden = true;
    brand.hidden = false;
    scrim.hidden = true;
    let objectUrl = "";
    (async () => {
      try {
        const response = await fetch(url, { cache: "no-store" });
        if (!response.ok) throw new Error("HTTP " + response.status);
        const blob = await response.blob();
        if (seq !== ui.heroRequestSeq || ui.heroRequestedUrl !== url) return;
        if (!blob || !String(blob.type || "").startsWith("image/")) throw new Error("not an image");
        objectUrl = URL.createObjectURL(blob);
        await new Promise((resolve, reject) => {
          img.onload = resolve;
          img.onerror = reject;
          img.src = objectUrl;
        });
        if (seq !== ui.heroRequestSeq || ui.heroRequestedUrl !== url) {
          try { URL.revokeObjectURL(objectUrl); } catch {}
          return;
        }
        revokeHeroObjectUrl();
        ui.heroObjectUrl = objectUrl;
        objectUrl = "";
        ui.heroLoading = false;
        ui.heroFailed = false;
        ui.heroLoadedUrl = url;
        ui.heroAttempt = 0;
        clearHeroTimer();
        img.hidden = false;
        brand.hidden = true;
        scrim.hidden = false;
      } catch (error) {
        if (objectUrl) { try { URL.revokeObjectURL(objectUrl); } catch {} }
        if (seq !== ui.heroRequestSeq || ui.heroRequestedUrl !== url) return;
        ui.heroLoading = false;
        ui.heroFailed = true;
        ui.heroLoadedUrl = "";
        img.hidden = true;
        brand.hidden = false;
        scrim.hidden = true;
        brandStageCopy("loading");
        scheduleHeroRetry();
      }
    })();
  }

  function startHero(url) {
    clearHeroTimer();
    revokeHeroObjectUrl();
    ui.heroRequestedUrl = url;
    ui.heroLoadedUrl = "";
    ui.heroAttempt = 0;
    ui.heroFailed = false;
    ui.heroLoading = false;
    const img = $("mmHeroArt");
    if (img) { img.hidden = true; img.removeAttribute("src"); }
    loadHero(url);
  }

  function renderHero() {
    const img = $("mmHeroArt");
    const brand = $("mmBrandStage");
    const scrim = $("mmHeroScrim");
    if (!img || !brand || !scrim) return;
    const f = feed();
    const bg = O().effectiveBackground ? O().effectiveBackground() : null;
    const hasSource = Boolean(f && f.enabled && bg && bg.url);
    if (!hasSource) {
      if (ui.heroRequestedUrl || ui.heroLoadedUrl || ui.heroLoading || ui.heroRetryTimer) {
        stopHeroLoading();
        revokeHeroObjectUrl();
        ui.heroRequestedUrl = "";
        ui.heroLoadedUrl = "";
        ui.heroAttempt = 0;
        ui.heroFailed = false;
        ui.heroLoading = false;
        img.onload = null;
        img.onerror = null;
        img.removeAttribute("src");
      }
      img.hidden = true;
      brand.hidden = false;
      scrim.hidden = true;
      brandStageCopy("local");
      return;
    }
    if (ui.heroRequestedUrl !== bg.url) {
      startHero(bg.url);
      return;
    }
    if (ui.heroLoadedUrl === bg.url) {
      img.hidden = false;
      brand.hidden = true;
      scrim.hidden = false;
      return;
    }
    if (!ui.heroLoading && !ui.heroRetryTimer) scheduleHeroRetry();
    brand.hidden = false;
    scrim.hidden = true;
    img.hidden = true;
  }

  function resetHero() {
    stopHeroLoading();
    revokeHeroObjectUrl();
    ui.heroRequestedUrl = "";
    ui.heroLoadedUrl = "";
    ui.heroAttempt = 0;
    ui.heroFailed = false;
    ui.heroLoading = false;
    const img = $("mmHeroArt");
    if (img) {
      img.onload = null;
      img.onerror = null;
      img.removeAttribute("src");
      img.hidden = true;
    }
    const brand = $("mmBrandStage");
    const scrim = $("mmHeroScrim");
    if (brand) brand.hidden = false;
    if (scrim) scrim.hidden = true;
    brandStageCopy("local");
  }

  function newsPosts(f) {
    const posts = f && f.posts ? f.posts : {};
    const tab = ui.newsTab;
    const list = Array.isArray(posts[tab]) ? posts[tab] : [];
    return list.slice(0, 2);
  }

  function renderNews() {
    const host = $("mmNewsCard");
    if (!host) return;
    const f = feed();
    const banners = f && Array.isArray(f.banners) ? f.banners : [];
    if (!f || !f.enabled || !banners.length) {
      host.hidden = true;
      host.innerHTML = "";
      return;
    }
    host.hidden = false;
    if (ui.bannerIndex >= banners.length) ui.bannerIndex = 0;
    const current = banners[ui.bannerIndex] || banners[0];
    const tabs = [["activity", "活动"], ["announce", "公告"], ["info", "资讯"]];
    const posts = newsPosts(f);
    const newsUrl = f.news_url || NEWS_URL;
    const coverUrl = current.link || newsUrl;
    host.innerHTML = `<div class="nc-head"><span class="news-label">官方速递</span><a class="news-all" href="${esc(newsUrl)}" target="_blank" rel="noopener noreferrer">查看全部${svg("i-arrow", 11)}</a></div><div class="nc-cover"><a class="nc-cover-link" href="${esc(coverUrl)}" target="_blank" rel="noopener noreferrer" aria-label="打开官方活动页面"><img id="mmNewsImg" src="${esc(current.url || "")}" alt="官方活动横幅"><div class="banner-shade"></div><span class="news-thumb-badge">${svg("i-spark", 10)}官方</span></a><button class="banner-nav banner-prev" type="button" data-mm-banner="prev" aria-label="上一张官方横幅" title="上一张">${svg("i-chevron-left", 16)}</button><button class="banner-nav banner-next" type="button" data-mm-banner="next" aria-label="下一张官方横幅" title="下一张">${svg("i-chevron-right", 16)}</button><div class="banner-dots" aria-label="活动横幅切换">${banners.map((_, i) => `<button class="banner-dot${i === ui.bannerIndex ? " is-active" : ""}" type="button" data-mm-banner="go" data-index="${i}" aria-label="第 ${i + 1} 张横幅"></button>`).join("")}</div><button class="banner-pause" type="button" data-mm-banner="pause" aria-label="${ui.bannerPaused ? "继续轮播" : "暂停轮播"}" title="${ui.bannerPaused ? "继续轮播" : "暂停轮播"}">${svg(ui.bannerPaused ? "i-play" : "i-pause", 11)}</button></div><div class="news-tabs" role="tablist" aria-label="官方资讯分类">${tabs.map(([key, label]) => `<button class="news-tab${ui.newsTab === key ? " is-active" : ""}" type="button" role="tab" aria-selected="${ui.newsTab === key}" data-mm-news-tab="${key}">${label}</button>`).join("")}</div><div class="news-list" role="tabpanel">${posts.map((post) => `<a class="news-item" href="${esc(post.link || newsUrl)}" target="_blank" rel="noopener noreferrer"><span class="news-title">${esc(post.title || "")}</span><span class="news-date">${esc(post.date || "")}</span></a>`).join("") || `<p class="set-hint">暂无${ui.newsTab === "activity" ? "活动" : ui.newsTab === "announce" ? "公告" : "资讯"}</p>`}</div>`;
    // 重渲染后旧的焦点/悬停目标可能已被移除：清掉卡住的暂停状态，否则手动切换箭头后自动轮播会停住。
    if (ui.bannerFocused && !host.contains(document.activeElement)) ui.bannerFocused = false;
    if (ui.bannerHovered && typeof host.matches === "function" && !host.matches(":hover")) ui.bannerHovered = false;
  }

  function setupBannerTimer() {
    if (reducedMotion || ui.bannerPaused) {
      if (ui.bannerTimer) { clearInterval(ui.bannerTimer); ui.bannerTimer = null; }
      return;
    }
    // refreshAll 会被 3 秒一次的状态轮询触发；已有计时器时不要重置，否则轮播永远到不了 5.5 秒。
    if (ui.bannerTimer) return;
    ui.bannerTimer = setInterval(() => {
      const f = feed();
      const banners = f && Array.isArray(f.banners) ? f.banners : [];
      if (!banners.length || !$("mmHome") || $("mmHome").classList.contains("is-hidden")) return;
      if (ui.bannerPaused || ui.bannerHovered || ui.bannerFocused) return;
      ui.bannerIndex = (ui.bannerIndex + 1) % banners.length;
      renderNews();
    }, 5500);
  }

  function renderLocalState() {
    const f = feed();
    const newsVisible = Boolean(f && f.enabled && f.banners && f.banners.length);
    const onboardingShown = renderOnboarding();
    const news = $("mmNewsCard");
    const local = $("mmLocalNote");
    const dock = $("mmDock");
    if (news) news.hidden = onboardingShown || !newsVisible;
    if (local) local.hidden = onboardingShown || newsVisible || !f || (f.enabled && f.status !== "unavailable" && f.banners && f.banners.length);
    if (dock) dock.hidden = onboardingShown;
    if (onboardingShown) {
      // keep onboarding card visible over the news slot
    } else if (news) {
      renderNews();
    }
    return { newsVisible, onboardingShown };
  }

  function renderDock() {
    const s = status();
    const accounts = loggedAccounts();
    const loggedIn = accounts.length > 0;
    const running = Boolean(s && ((s.scheduler && s.scheduler.running) || (s.daily_tasks && s.daily_tasks.running)));
    const ran = Boolean(s && s.daily_tasks && s.daily_tasks.ran);
    const signin = $("mmSigninState");
    const tasks = $("mmTaskState");
    if (signin) signin.textContent = !loggedIn ? "请先登录" : running ? "执行中" : ran ? "今日已执行" : "待执行";
    if (tasks) tasks.textContent = !loggedIn ? "尚未执行" : running ? "执行中" : ran ? "今日已执行" : "尚未执行";
    const run = $("runBtn");
    if (run) {
      const disabled = !loggedIn || running;
      run.disabled = disabled;
      run.title = !loggedIn ? "请先登录账号" : running ? "任务正在运行" : "立即签到";
      run.setAttribute("aria-disabled", disabled ? "true" : "false");
    }
    const refresh = $("refreshBtn");
    if (refresh) {
      refresh.disabled = !loggedIn;
      refresh.title = !loggedIn ? "请先登录账号" : "刷新便笺";
    }
    const noteRetry = document.querySelector("[data-mm-note-retry]");
    if (noteRetry) noteRetry.disabled = noteLoading();
  }

  function updateSettingsLink() {
    // only used by local-note / onboarding buttons via delegation
  }

  function refreshAll() {
    const f = feed();
    if (f && f.banners && ui.bannerIndex >= f.banners.length) ui.bannerIndex = 0;
    renderHud();
    renderAvatar();
    renderPopover();
    const state = renderLocalState();
    renderHero();
    renderDock();
    if (state.onboardingShown) { if (ui.bannerTimer) { clearInterval(ui.bannerTimer); ui.bannerTimer = null; } }
    else setupBannerTimer();
  }

  function openSettings(group) {
    if (L().switchView) L().switchView("settings", { animate: false });
    if (window.MomoSettings && typeof window.MomoSettings.openGroup === "function") window.MomoSettings.openGroup(group || "startup");
  }

  function bindEvents() {
    const avatarBtn = $("mmAvatarBtn");
    if (avatarBtn) avatarBtn.setAttribute("data-mm-account-toggle", "");
    document.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const toggle = target.closest("[data-mm-account-toggle]");
      if (toggle) {
        event.preventDefault();
        ui.accountOpen = !ui.accountOpen;
        renderPopover();
        renderHud();
        if (ui.accountOpen) $("mmAccountPop")?.querySelector("button")?.focus?.();
        return;
      }
      if (ui.accountOpen) {
        const selectAccount = target.closest("[data-mm-select-account]");
        if (selectAccount) {
          writeStore(ACCOUNT_KEY, selectAccount.getAttribute("data-mm-select-account") || "");
          ui.accountOpen = false;
          refreshAll();
          return;
        }
        const selectRole = target.closest("[data-mm-select-role]");
        if (selectRole) {
          writeStore(ROLE_KEY, selectRole.getAttribute("data-mm-select-role") || "");
          refreshAll();
          return;
        }
        if (target.closest("[data-mm-account-close]")) { ui.accountOpen = false; refreshAll(); return; }
        if (target.closest("[data-mm-manage-accounts]")) {
          ui.accountOpen = false;
          if (L().switchView) L().switchView("dashboard");
          return;
        }
        if (!target.closest("#mmAccountPop")) { ui.accountOpen = false; renderPopover(); }
      }
      const tab = target.closest("[data-mm-news-tab]");
      if (tab) { ui.newsTab = tab.getAttribute("data-mm-news-tab") || "activity"; renderNews(); return; }
      const banner = target.closest("[data-mm-banner]");
      if (banner) {
        const f = feed();
        const banners = f && f.banners ? f.banners : [];
        if (!banners.length) return;
        const action = banner.getAttribute("data-mm-banner");
        if (action === "prev") ui.bannerIndex = (ui.bannerIndex - 1 + banners.length) % banners.length;
        else if (action === "next") ui.bannerIndex = (ui.bannerIndex + 1) % banners.length;
        else if (action === "go") ui.bannerIndex = Number(banner.getAttribute("data-index")) || 0;
        else if (action === "pause") { ui.bannerPaused = !ui.bannerPaused; setupBannerTimer(); }
        renderNews();
        return;
      }
      if (target.closest("#mmGearBtn")) { openSettings("startup"); return; }
      const action = target.closest("[data-mm-action]");
      if (action) {
        const name = action.getAttribute("data-mm-action");
        if (name === "mm-go-login") { if (L().switchView) L().switchView("dashboard"); }
        else if (name === "mm-go-startup") openSettings("startup");
        return;
      }
      if (target.closest("[data-mm-onboarding-dismiss]")) { writeStore(ONBOARDING_KEY, "1"); refreshAll(); return; }
      if (target.closest("[data-mm-note-retry]")) {
        if (typeof L().loadDailyNote === "function") L().loadDailyNote({ autoVerify: false });
        return;
      }
      const settingsLink = target.closest("[data-mm-settings]");
      if (settingsLink) { openSettings(settingsLink.getAttribute("data-mm-settings") || "official"); return; }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && ui.accountOpen) { ui.accountOpen = false; refreshAll(); $("mmHud")?.querySelector("[data-mm-account-toggle]")?.focus?.(); }
    });
    document.addEventListener("momo:config", refreshAll);
    document.addEventListener("momo:avatars", refreshAll);
    document.addEventListener("momo:note", refreshAll);
    document.addEventListener("momo:status", refreshAll);
    document.addEventListener("momo:desktop", refreshAll);
    document.addEventListener("momo:official", (event) => {
      if (event.detail && event.detail.banners) {
        if (!Array.isArray(event.detail.banners) || ui.bannerIndex >= event.detail.banners.length) ui.bannerIndex = 0;
        if (!event.detail.enabled) { ui.newsTab = ui.newsTab || "activity"; }
      }
      renderHero();
      refreshAll();
    });
    document.addEventListener("momo:view", (event) => {
      if (event.detail === "home") {
        refreshAll();
        if (L().refreshStatus) L().refreshStatus().catch(() => {});
        if (L().loadDesktopInfo) L().loadDesktopInfo();
      }
    });
    $("mmGalleryBtn")?.setAttribute("aria-label", "更换官方背景");
    const newsHost = $("mmNewsCard");
    if (newsHost) {
      newsHost.addEventListener("mouseenter", () => { ui.bannerHovered = true; });
      newsHost.addEventListener("mouseleave", () => { ui.bannerHovered = false; });
      newsHost.addEventListener("focusin", () => { ui.bannerFocused = true; });
      newsHost.addEventListener("focusout", (event) => {
        if (!newsHost.contains(event.relatedTarget)) ui.bannerFocused = false;
      });
    }
  }

  window.MomoHome = {
    init() {
      resetHero();
      bindEvents();
      refreshAll();
    },
    refresh: refreshAll,
    _debug: () => ({ account: currentAccount(), role: currentRole(currentAccount()), feed: feed(), status: status() }),
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", window.MomoHome.init);
  else window.MomoHome.init();
})();
