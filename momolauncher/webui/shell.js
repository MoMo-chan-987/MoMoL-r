/* MoMoLauncher — new shell glue: page titles, gallery button visibility, activity drawer. */
(function () {
  "use strict";

  const TITLES = { home: "启动台", note: "便笺", dashboard: "签到", shop: "兑换", settings: "设置" };
  let drawerOpen = false;
  let drawerTimer = 0;
  let drawerRestoreFocus = null;
  let drawerBusy = false;

  function L() { return window.MomoLegacy || {}; }
  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? "" : value)
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  }
  function svg(name, size) {
    return `<svg class="ic" width="${size || 16}" height="${size || 16}" viewBox="0 0 24 24" aria-hidden="true"><use href="#${name}"></use></svg>`;
  }
  function toast(message) { if (L().showToast) L().showToast(message); else if (window.showToast) window.showToast(message); }
  function currentView() {
    if (L().getActiveView) return L().getActiveView();
    return "home";
  }

  function applyViewChrome(view) {
    const title = TITLES[view] || "启动台";
    const el = $("mmPageTitle");
    if (el) el.textContent = title;
    const gallery = $("mmGalleryBtn");
    if (gallery) gallery.hidden = view !== "home";
    // 更新入口与检测到更新后的小横幅仅属于首页，其它页面不常驻。
    const updateBadge = $("updateBadgeBtn");
    if (updateBadge) updateBadge.hidden = view !== "home";
    const updateMini = $("updateMiniBanner");
    if (updateMini) updateMini.hidden = view !== "home";
    document.body.dataset.mmView = view;
    if (drawerOpen && view !== currentView()) closeDrawer(false);
  }

  function logsFromStatus() {
    const status = L().getLastStatus ? L().getLastStatus() : null;
    const lines = status && Array.isArray(status.logs) ? status.logs : [];
    return lines.slice(-50);
  }

  function renderDrawerLogs(lines) {
    const host = $("mmDrawerLogs");
    if (!host) return;
    if (!lines.length) { host.innerHTML = `<div class="mm-drawer-empty">暂时没有日志。</div>`; return; }
    host.innerHTML = lines.map((line) => `<div>${esc(line)}</div>`).join("");
    host.scrollTop = host.scrollHeight;
  }

  async function refreshDrawerLogs() {
    if (drawerBusy) return;
    drawerBusy = true;
    try {
      if (L().refreshStatus) await L().refreshStatus();
    } catch {}
    drawerBusy = false;
    if (drawerOpen) renderDrawerLogs(logsFromStatus());
  }

  function focusableIn(root) {
    return Array.from(root.querySelectorAll('button:not([disabled]),[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')).filter((el) => el.offsetParent !== null);
  }

  function openDrawer() {
    const layer = $("mmDrawerLayer");
    if (!layer || drawerOpen) return;
    drawerRestoreFocus = document.activeElement;
    layer.hidden = false;
    drawerOpen = true;
    renderDrawerLogs(logsFromStatus());
    refreshDrawerLogs();
    if (drawerTimer) clearInterval(drawerTimer);
    drawerTimer = setInterval(() => { if (drawerOpen) refreshDrawerLogs(); }, 3000);
    setTimeout(() => $("mmDrawerClose")?.focus?.(), 0);
  }

  function closeDrawer(restoreFocus) {
    const layer = $("mmDrawerLayer");
    if (!layer || !drawerOpen) return;
    layer.hidden = true;
    drawerOpen = false;
    if (drawerTimer) { clearInterval(drawerTimer); drawerTimer = 0; }
    if (restoreFocus !== false) {
      if (drawerRestoreFocus && drawerRestoreFocus.isConnected && typeof drawerRestoreFocus.focus === "function") drawerRestoreFocus.focus({ preventScroll: true });
      else $("mmLogsBtn")?.focus?.();
    }
    drawerRestoreFocus = null;
  }

  async function copyDrawerLogs() {
    const text = logsFromStatus().join("\n");
    if (!text.trim()) { toast("暂无可复制的日志"); return; }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); toast("最近日志已复制"); return; }
    } catch {}
    try {
      const area = document.createElement("textarea"); area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select(); document.execCommand("copy"); area.remove(); toast("最近日志已复制");
    } catch { toast("复制失败，请手动选择文本"); }
  }

  function bindEvents() {
    $("mmLogsBtn")?.addEventListener("click", openDrawer);
    $("mmDrawerClose")?.addEventListener("click", () => closeDrawer(true));
    $("mmDrawerScrim")?.addEventListener("click", () => closeDrawer(true));
    $("mmCopyDrawerLogs")?.addEventListener("click", copyDrawerLogs);
    document.addEventListener("keydown", (event) => {
      const layer = $("mmDrawerLayer");
      if (!layer || !drawerOpen) return;
      if (event.key === "Escape") { event.preventDefault(); closeDrawer(true); return; }
      if (event.key === "Tab") {
        const items = focusableIn(layer);
        if (!items.length) return;
        const first = items[0], last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    document.addEventListener("momo:view", (event) => applyViewChrome(event.detail));
    document.querySelectorAll("[data-view]").forEach((button) => {
      button.addEventListener("click", () => applyViewChrome(button.dataset.view));
    });
  }

  window.MomoUI = {
    openDrawer,
    closeDrawer,
    getDrawerOpen: () => drawerOpen,
    applyViewChrome,
  };

  function init() {
    bindEvents();
    applyViewChrome(currentView());
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
