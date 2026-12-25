/* MoMoLauncher — five settings groups inside the new shell. */
(function () {
  "use strict";

  const groups = ["startup", "window", "official", "diagnostics", "about"];
  let activeGroup = "startup";

  function L() { return window.MomoLegacy || {}; }
  function $(id) { return document.getElementById(id); }
  function svg(name, size) {
    return `<svg class="ic" width="${size || 16}" height="${size || 16}" viewBox="0 0 24 24" aria-hidden="true"><use href="#${name}"></use></svg>`;
  }
  function toast(message) {
    if (L().showToast) L().showToast(message);
  }

  function updateMeta() {
    const info = L().getDesktopInfo ? L().getDesktopInfo() : null;
    const version = info && info.version ? String(info.version).replace(/^v/i, "") : "";
    if (version) {
      const chip = $("mmVersionChip"); if (chip) chip.textContent = "v" + version;
      const pill = $("mmVersionPill"); if (pill) pill.textContent = "v" + version;
    }
    const startupPill = $("mmStartupPill");
    if (startupPill) {
      if (!info) startupPill.textContent = "读取中";
      else if (info.local === false) startupPill.textContent = "仅本机";
      else if (info.exm_available === false) startupPill.textContent = "缺少 Ex_M";
      else if (info.game_path_valid === false) startupPill.textContent = "待设路径";
      else startupPill.textContent = "环境就绪";
      startupPill.className = "pill" + (info && info.local !== false && info.exm_available !== false && info.game_path_valid !== false ? " ok" : "");
    }
  }

  function applyGroup(name) {
    const next = groups.includes(name) ? name : "startup";
    activeGroup = next;
    document.querySelectorAll("[data-mm-settings-group]").forEach((button) => {
      const active = button.getAttribute("data-mm-settings-group") === next;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-current", active ? "page" : "false");
    });
    document.querySelectorAll("[data-mm-group]").forEach((section) => {
      section.hidden = section.getAttribute("data-mm-group") !== next;
    });
    if (next === "official" && window.MomoOfficial && window.MomoOfficial.renderSettings) window.MomoOfficial.renderSettings();
    if (next === "startup" && L().loadDesktopInfo) L().loadDesktopInfo();
    updateMeta();
    if (next === "about" && L().getUpdateState && L().getUpdateState()) {
      if (typeof renderUpdatePanel === "function") renderUpdatePanel();
    }
    try { document.dispatchEvent(new CustomEvent("momo:settings-group", { detail: next })); } catch {}
  }

  async function openGroup(name) {
    const next = groups.includes(name) ? name : "startup";
    if (next === activeGroup) { updateMeta(); return true; }
    if (typeof L().guardUnsavedDesktopChanges === "function") {
      try {
        const allowed = await L().guardUnsavedDesktopChanges();
        if (!allowed) return false;
      } catch {
        return false;
      }
    }
    applyGroup(next);
    return true;
  }

  async function copyText(text, okMessage) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); toast(okMessage); return; }
    } catch {}
    try {
      const area = document.createElement("textarea");
      area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select(); document.execCommand("copy"); area.remove(); toast(okMessage);
    } catch { toast("复制失败，请手动选择文本"); }
  }

  function bindEvents() {
    document.querySelectorAll("[data-mm-settings-group]").forEach((button) => {
      button.addEventListener("click", () => openGroup(button.getAttribute("data-mm-settings-group") || "startup"));
    });
    $("mmWindowSaveBtn")?.addEventListener("click", async () => {
      if (!L().saveDesktopSettings) return;
      await L().saveDesktopSettings();
      updateMeta();
    });
    $("mmCheckinRunBtn")?.addEventListener("click", () => {
      if (!L().runNow) return;
      L().runNow().catch((error) => toast(String(error && error.message ? error.message : "任务启动失败")));
    });
    $("mmCopyLogsBtn")?.addEventListener("click", async () => {
      const box = $("logs");
      const text = box ? String(box.textContent || "") : "";
      if (!text.trim()) { toast("暂无可复制的日志"); return; }
      await copyText(text, "日志已复制");
    });
    document.addEventListener("momo:desktop", updateMeta);
    document.addEventListener("momo:view", (event) => {
      if (event.detail === "settings") { updateMeta(); if (activeGroup === "startup" && L().loadDesktopInfo) L().loadDesktopInfo(); }
    });
    document.addEventListener("momo:config", updateMeta);
  }

  window.MomoSettings = {
    openGroup,
    getActiveGroup: () => activeGroup,
    init() { bindEvents(); applyGroup(activeGroup); updateMeta(); },
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", window.MomoSettings.init);
  else window.MomoSettings.init();
})();
