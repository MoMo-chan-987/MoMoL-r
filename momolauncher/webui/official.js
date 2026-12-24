/* MoMoLauncher — official content (Genshin-only, runtime fetched, local cache). */
(function () {
  "use strict";

  const NEWS_URL = "https://ys.mihoyo.com/main/news";
  const state = {
    feed: null,
    loading: false,
    error: "",
    busy: "",
    galleryOpen: false,
    pending: "auto",
    galleryError: "",
  };
  let feedRequest = null;

  function emit(detail) {
    try {
      document.dispatchEvent(new CustomEvent("momo:official", { detail: detail || state.feed }));
    } catch {}
  }

  function emptyFeed() {
    return {
      ok: true,
      enabled: false,
      status: "unavailable",
      fetched_at: "",
      backgrounds: [],
      banners: [],
      posts: { activity: [], announce: [], info: [] },
      selected_background: "auto",
      effective_background: null,
      background_missing: false,
      news_url: NEWS_URL,
    };
  }

  async function request(path, options) {
    const response = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, options || {}));
    let data = {};
    try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) {
      const error = new Error(data.error || "请求失败");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function normalizeFeed(raw) {
    const feed = Object.assign(emptyFeed(), raw || {});
    feed.posts = Object.assign({ activity: [], announce: [], info: [] }, feed.posts || {});
    ["activity", "announce", "info"].forEach((key) => {
      if (!Array.isArray(feed.posts[key])) feed.posts[key] = [];
    });
    if (!Array.isArray(feed.backgrounds)) feed.backgrounds = [];
    if (!Array.isArray(feed.banners)) feed.banners = [];
    if (!feed.news_url) feed.news_url = NEWS_URL;
    return feed;
  }

  async function refreshFeed(options) {
    const force = Boolean(options && options.force);
    if (feedRequest && !force) return feedRequest;
    state.loading = true;
    state.error = "";
    emit(state.feed);
    const work = (async () => {
      try {
        const path = force ? "/api/official/refresh" : "/api/official/feed";
        const data = await request(path, force ? { method: "POST", body: "{}" } : undefined);
        state.feed = normalizeFeed(data);
        state.error = "";
      } catch (error) {
        state.error = String(error && error.message ? error.message : "无法连接本地服务");
        if (!state.feed) state.feed = emptyFeed();
      } finally {
        state.loading = false;
        emit(state.feed);
      }
      return state.feed;
    })();
    feedRequest = work;
    try { return await work; } finally { if (feedRequest === work) feedRequest = null; }
  }

  function effectiveBackground(feed) {
    const f = feed || state.feed;
    if (!f || !f.enabled) return null;
    const list = Array.isArray(f.backgrounds) ? f.backgrounds : [];
    const wanted = f.effective_background || (f.selected_background && f.selected_background !== "auto" ? f.selected_background : "");
    if (wanted) {
      const hit = list.find((item) => item && item.id === wanted);
      if (hit) return hit;
    }
    return list.length ? list[0] : null;
  }

  function selectedLabel(feed) {
    const f = feed || state.feed;
    if (!f) return "官方内容";
    if (f.selected_background === "auto") return "跟随官方最新";
    return "已选官方背景";
  }

  function fmtTime(iso) {
    const text = String(iso || "").trim();
    if (!text) return "";
    const d = new Date(text);
    if (Number.isNaN(d.getTime())) return text;
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function statusText(feed) {
    const f = feed || state.feed;
    if (!f) return { text: "读取中", tone: "" };
    if (!f.enabled) return { text: "已关闭", tone: "" };
    if (f.status === "fresh") return { text: "已启用", tone: "ok" };
    if (f.status === "stale") return { text: "离线缓存", tone: "warn" };
    return { text: "不可用", tone: "warn" };
  }

  function icon(name, size) {
    return `<svg class="ic" width="${size || 16}" height="${size || 16}" viewBox="0 0 24 24" aria-hidden="true"><use href="#${name}"></use></svg>`;
  }

  /* ---------------- settings group ---------------- */
  function renderSettings() {
    const host = document.getElementById("mmOfficialSettings");
    if (host) {
      const feed = state.feed;
      if (!feed) {
        host.innerHTML = `<p class="set-hint">${state.error ? "无法读取官方内容：" + escapeHtml(state.error) : "正在读取官方内容…"}</p>`;
      } else {
        const enabled = Boolean(feed.enabled);
        const list = Array.isArray(feed.backgrounds) ? feed.backgrounds : [];
        const effective = effectiveBackground(feed);
        const thumbs = list.map((item, i) => {
          const current = effective && item.id === effective.id;
          return `<button class="bg-thumb${current ? " is-current" : ""}" type="button" data-mm-official="open-gallery" data-background="${escapeAttr(item.id)}" aria-label="官方背景 ${String(i + 1).padStart(2, "0")}"><img src="${escapeAttr(item.url)}" alt=""><span>${current && feed.selected_background === "auto" ? "跟随最新" : "官方背景 " + String(i + 1).padStart(2, "0")}</span>${current ? `<em>${icon("i-check", 11)}</em>` : ""}</button>`;
        }).join("");
        const status = statusText(feed);
        const selected = feed.selected_background === "auto" ? "跟随官方最新" : "手动选择";
        const statusLine = !enabled
          ? "官方内容已关闭；不会请求官方接口，也不会读取本机缓存。"
          : feed.status === "stale"
            ? "当前网络不可用，正在使用上次成功获取的本机缓存。"
            : feed.status === "unavailable"
              ? "暂时无法获取官方内容，首页将使用本地品牌舞台。"
              : "已启用：首页显示官方 KV、横幅与资讯；关闭后不联网，也不读取本机缓存。";
        host.innerHTML = `
          <div class="set-row">
            <div><div class="set-label">显示官方 KV 与资讯</div><div class="set-hint">${escapeHtml(statusLine)}</div></div>
            <button class="switch${enabled ? " is-on" : ""}" type="button" role="switch" aria-checked="${enabled ? "true" : "false"}" aria-label="显示官方 KV 与资讯" data-mm-official="toggle"><span></span></button>
          </div>
          <div class="set-block">
            <div class="inline-between">
              <div><div class="set-label">当前背景</div><p class="set-hint">${escapeHtml(selected)} · 上次同步 ${escapeHtml(fmtTime(feed.fetched_at) || "尚未同步")}${feed.background_missing ? " · 原选背景不可用，已回退最新" : ""}</p></div>
              <span class="pill soft">${list.length ? list.length + " 张官方背景可用" : "暂无背景"}</span>
            </div>
            <div class="bg-grid">${thumbs || `<p class="set-hint">${enabled ? "官方背景暂不可用；稍后刷新重试。" : "启用后加载官方背景。"}</p>`}</div>
            <div class="set-actions">
              <span class="muted">${icon("i-shield", 13)}仅本机缓存，可随时清除</span>
              <div class="btn-row">
                <button class="btn ghost" type="button" data-mm-official="refresh" ${state.busy === "refresh" || state.busy === "clear" ? "disabled" : ""}>${icon("i-refresh", 15)}${state.busy === "refresh" ? "刷新中…" : "刷新"}</button>
                <button class="btn ghost" type="button" data-mm-official="clear" ${state.busy === "refresh" || state.busy === "clear" ? "disabled" : ""}>清除缓存</button>
                <button class="btn primary" type="button" data-mm-official="open-gallery">${icon("i-image", 15)}更换背景</button>
              </div>
            </div>
          </div>
          <div class="source-note"><span>${icon("i-info", 15)}</span><p><strong>内容来源</strong>　米哈游启动器公开接口 / 官方 CDN。背景、banner 与资讯版权归米哈游所有，本工具只做运行时展示与跳转；可在上方关闭。</p></div>`;
      }
    }
    const pill = document.getElementById("mmOfficialPill");
    if (pill) {
      const st = statusText();
      pill.textContent = st.text;
      pill.className = "pill" + (st.tone === "ok" ? " ok" : "");
    }
    document.dispatchEvent(new CustomEvent("momo:official-rendered"));
  }

  async function setEnabled(enabled) {
    if (state.busy) return;
    state.busy = "toggle";
    try {
      await request("/api/official/settings", { method: "POST", body: JSON.stringify({ enabled: Boolean(enabled) }) });
      state.feed = normalizeFeed(await request("/api/official/feed"));
      emit(state.feed);
      renderSettings();
      if (window.MomoLegacy && window.MomoLegacy.showToast) {
        window.MomoLegacy.showToast(enabled ? "已启用官方内容" : "已关闭官方内容，使用本地舞台");
      }
    } catch (error) {
      if (window.MomoLegacy && window.MomoLegacy.showToast) window.MomoLegacy.showToast("设置官方内容失败：" + error.message);
    } finally {
      state.busy = "";
      renderSettings();
    }
  }

  async function refreshOfficial() {
    if (state.busy) return;
    state.busy = "refresh";
    renderSettings();
    const feed = await refreshFeed({ force: true });
    state.busy = "";
    renderSettings();
    if (window.MomoLegacy && window.MomoLegacy.showToast) {
      const msg = feed.enabled
        ? feed.status === "fresh" ? "官方内容已刷新" : feed.status === "stale" ? "刷新失败，继续使用本机缓存" : "刷新失败：无法获取官方内容"
        : "官方内容当前已关闭";
      window.MomoLegacy.showToast(msg);
    }
  }

  async function clearOfficialCache() {
    if (state.busy) return;
    state.busy = "clear";
    renderSettings();
    try {
      await request("/api/official/cache/clear", { method: "POST", body: "{}" });
      state.feed = normalizeFeed(await request("/api/official/feed"));
      emit(state.feed);
      if (window.MomoLegacy && window.MomoLegacy.showToast) window.MomoLegacy.showToast("官方内容缓存已清除");
    } catch (error) {
      if (window.MomoLegacy && window.MomoLegacy.showToast) window.MomoLegacy.showToast("清除缓存失败：" + error.message);
    } finally {
      state.busy = "";
      renderSettings();
    }
  }

  /* ---------------- background gallery ---------------- */
  function galleryLayer() { return document.getElementById("mmGalleryLayer"); }

  function renderGallery() {
    const grid = document.getElementById("mmGalleryGrid");
    const layer = galleryLayer();
    if (!grid || !layer) return;
    const feed = state.feed || emptyFeed();
    const list = Array.isArray(feed.backgrounds) ? feed.backgrounds : [];
    grid.innerHTML = list.length
      ? list.map((item, i) => {
          const selected = state.pending === item.id;
          return `<button class="gallery-item${selected ? " is-selected" : ""}" type="button" data-mm-gallery="pick" data-background="${escapeAttr(item.id)}" aria-pressed="${selected}"><img src="${escapeAttr(item.url)}" alt="官方背景 ${i + 1}"><span><strong>官方背景 ${String(i + 1).padStart(2, "0")}${i === 0 ? " · 最新" : ""}</strong><small>${i === 0 ? "跟随官方最新" : "官方活动 KV"}</small></span>${selected ? `<em>${icon("i-check", 13)}</em>` : ""}</button>`;
        }).join("")
      : `<p class="set-hint">${state.galleryError || "暂无官方背景可用；请先启用官方内容并检查网络。"}</p>`;
    const auto = document.getElementById("mmGalleryAuto");
    if (auto) auto.classList.toggle("is-active", state.pending === "auto");
    const apply = document.getElementById("mmGalleryApply");
    if (apply) {
      apply.disabled = Boolean(state.busy) || (!list.length && state.pending !== "auto");
      apply.textContent = state.busy === "apply" ? "应用中…" : "应用背景";
    }
  }

  function openGallery(backgroundId) {
    if (!state.feed) refreshFeed();
    state.galleryError = "";
    state.pending = backgroundId || (state.feed && state.feed.selected_background) || "auto";
    const layer = galleryLayer();
    if (!layer) return;
    layer.hidden = false;
    state.galleryOpen = true;
    renderGallery();
    document.getElementById("mmGalleryClose")?.focus?.();
    if (window.MomoLegacy?.refreshStatus && !state.feed) refreshFeed();
  }

  function closeGallery() {
    const layer = galleryLayer();
    if (layer) layer.hidden = true;
    state.galleryOpen = false;
    document.getElementById("mmGalleryBtn")?.focus?.();
  }

  async function applyGallery() {
    if (state.busy) return;
    state.busy = "apply";
    renderGallery();
    try {
      const background = state.pending === "auto" ? "auto" : state.pending;
      await request("/api/official/settings", { method: "POST", body: JSON.stringify({ background }) });
      state.feed = normalizeFeed(await request("/api/official/feed"));
      emit(state.feed);
      state.busy = "";
      closeGallery();
      renderSettings();
      if (window.MomoLegacy && window.MomoLegacy.showToast) window.MomoLegacy.showToast(background === "auto" ? "已跟随官方最新背景" : "已应用所选官方背景");
    } catch (error) {
      state.busy = "";
      state.galleryError = "应用背景失败：" + error.message;
      renderGallery();
      if (window.MomoLegacy && window.MomoLegacy.showToast) window.MomoLegacy.showToast(state.galleryError);
    }
  }

  function bindEvents() {
    document.getElementById("mmGalleryBtn")?.addEventListener("click", () => openGallery());
    document.getElementById("mmGalleryClose")?.addEventListener("click", closeGallery);
    document.getElementById("mmGalleryScrim")?.addEventListener("click", closeGallery);
    document.getElementById("mmGalleryAuto")?.addEventListener("click", () => { state.pending = "auto"; renderGallery(); });
    document.getElementById("mmGalleryApply")?.addEventListener("click", applyGallery);
    document.getElementById("mmGalleryGrid")?.addEventListener("click", (event) => {
      const target = event.target?.closest?.("[data-mm-gallery]");
      if (!target || target.disabled) return;
      if (target.dataset.mmGallery === "pick") {
        state.pending = target.dataset.background || "auto";
        renderGallery();
      }
    });
    document.getElementById("mmOfficialSettings")?.addEventListener("click", (event) => {
      const target = event.target?.closest?.("[data-mm-official]");
      if (!target || target.disabled) return;
      const action = target.dataset.mmOfficial;
      if (action === "toggle") setEnabled(!(state.feed && state.feed.enabled));
      else if (action === "refresh") refreshOfficial();
      else if (action === "clear") clearOfficialCache();
      else if (action === "open-gallery") openGallery(target.dataset.background || undefined);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && state.galleryOpen) closeGallery();
    });
    document.addEventListener("momo:view", (event) => {
      if (event.detail === "settings" || event.detail === "home") renderSettings();
    });
  }

  window.MomoOfficial = {
    init() {
      bindEvents();
      document.addEventListener("momo:official", renderSettings);
      document.addEventListener("momo:official", renderGallery);
      renderSettings();
      refreshFeed();
      // 官方内容的 TTL 是 30 分钟；这里每 15 分钟向本机 feed 要一次，长时间停留也能更新。
      setInterval(() => {
        if (!document.hidden && !state.busy) refreshFeed();
      }, 15 * 60 * 1000);
    },
    refreshFeed,
    refreshOfficial,
    clearCache: clearOfficialCache,
    openGallery,
    closeGallery,
    renderSettings,
    getFeed: () => state.feed,
    isLoading: () => state.loading,
    getError: () => state.error,
    effectiveBackground: () => effectiveBackground(state.feed),
  };

  // helpers local to this module (escapeHtml is defined by app.js globally)
  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }
  function escapeAttr(value) { return escapeHtml(value); }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", window.MomoOfficial.init);
  else window.MomoOfficial.init();
})();
