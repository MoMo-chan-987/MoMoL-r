/* MoMoLauncher — 启动后端与云控策略 UI（ExH / GFU）。 */
(function () {
  "use strict";

  const POLL_MS = 30000;
  let info = null;
  let status = null;
  let showingNoticeKey = "";
  let syncingDesktop = false;
  let busy = false;
  let banner = null;
  let modal = null;

  function $(id) { return document.getElementById(id); }
  function L() { return window.MomoLegacy || {}; }
  function toast(message) { if (L().showToast) L().showToast(message); else if (window.showToast) window.showToast(message); }
  function asInt(value) { const n = Number(value); return Number.isFinite(n) ? Math.trunc(n) : NaN; }
  function backendLabel(value) { return value === "gfu" ? "GFU（备用）" : "ExH（默认）"; }
  function statusLabel(value) {
    if (value === "fresh") return "在线策略";
    if (value === "stale") return "沿用上次有效策略（最近检查失败）";
    if (value === "never") return "尚未取得策略";
    return "未知";
  }
  function policySummary(s) {
    if (!s) return "尚未读取云控策略。";
    const bits = [statusLabel(s.status), `revision ${s.revision == null ? "-" : s.revision}`];
    if (s.rule_id) bits.push(`规则 ${s.rule_id}`);
    if (s.action === "force_gfu") bits.push(s.override_active ? "已手动例外：仍用 ExH" : "云控强制 GFU");
    if (s.action === "restore_exh") bits.push("新版 ExH 已兼容");
    if (s.last_checked_at) bits.push(`最近检查 ${s.last_checked_at}`);
    if (s.last_error) bits.push(`错误：${s.last_error}`);
    return bits.join(" · ");
  }

  async function getJson(path, options) {
    const response = await fetch(path, { headers: { "Content-Type": "application/json" }, cache: "no-store", ...(options || {}) });
    let data = {};
    try { data = await response.json(); } catch (_) { /* ignore */ }
    if (!response.ok) throw new Error(data.error || "请求失败");
    return data;
  }

  function ensureOverlay() {
    if (banner || modal) return;
    banner = document.createElement("div");
    banner.id = "launchPolicyBanner";
    banner.className = "launch-policy-banner is-hidden";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-live", "polite");
    banner.innerHTML = '<div class="launch-policy-banner-copy"><strong id="launchPolicyBannerTitle"></strong><p id="launchPolicyBannerDesc"></p></div><button class="btn ghost" id="launchPolicyBannerDetails" type="button">查看详情</button>';
    document.body.appendChild(banner);
    $("launchPolicyBannerDetails").addEventListener("click", openSettings);

    modal = document.createElement("div");
    modal.id = "launchPolicyModalLayer";
    modal.className = "modal-layer launch-policy-modal";
    modal.setAttribute("role", "presentation");
    modal.hidden = true;
    modal.innerHTML = '<button class="modal-scrim" id="launchPolicyModalScrim" type="button" aria-label="关闭启动策略通知"></button><div class="dialog launch-policy-dialog" role="dialog" aria-modal="true" aria-labelledby="launchPolicyModalTitle"><div class="dialog-head"><div><div class="eyebrow">LAUNCH POLICY</div><h2 id="launchPolicyModalTitle">启动策略更新</h2><p id="launchPolicyModalSub"></p></div><button class="icon-btn" id="launchPolicyModalClose" type="button" aria-label="关闭"><svg class="ic" width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-x"></use></svg></button></div><div class="launch-policy-modal-body"><p id="launchPolicyModalDesc"></p><p id="launchPolicyModalDetail" class="muted"></p></div><div class="dialog-foot"><span class="muted">云控只切换随包的 ExH / GFU，不会下载或执行远程程序。</span><div class="btn-row"><button class="btn ghost is-hidden" id="launchPolicyModalOverride" type="button">仍使用 ExH（我已知晓风险）</button><button class="btn primary" id="launchPolicyModalAck" type="button">知道了</button></div></div></div>';
    document.body.appendChild(modal);
    $("launchPolicyModalScrim").addEventListener("click", ackCurrent);
    $("launchPolicyModalClose").addEventListener("click", ackCurrent);
    $("launchPolicyModalAck").addEventListener("click", ackCurrent);
    $("launchPolicyModalOverride").addEventListener("click", overrideFromModal);
  }

  function openSettings() {
    if (L().switchView) L().switchView("settings", { animate: false });
    if (window.MomoSettings && typeof window.MomoSettings.openGroup === "function") window.MomoSettings.openGroup("startup");
  }

  function applyBackendControls() {
    const i = info || {};
    const local = i.local !== false;
    const select = $("desktopLaunchBackend");
    const fps = $("desktopGfuFps");
    const hint = $("desktopLaunchBackendHint");
    const save = $("desktopLaunchSaveBtn");
    if (select) {
      const current = String(i.launch_backend_preference || "exh");
      const gfuOption = select.querySelector('option[value="gfu"]');
      if (gfuOption) gfuOption.disabled = !i.gfu_available;
      select.value = current === "gfu" && i.gfu_available ? "gfu" : current === "gfu" ? "gfu" : "exh";
      select.disabled = !local || busy;
    }
    if (fps) {
      fps.value = String(i.gfu_fps == null ? 120 : i.gfu_fps);
      fps.disabled = !local || busy;
    }
    if (hint) {
      if (!local) hint.textContent = "仅可在运行 MoMoLauncher 的电脑上修改启动后端。";
      else if (!i.gfu_available) hint.textContent = "未找到随包 GFU，暂不能选择 GFU；ExH 仍可使用。";
      else hint.textContent = `当前偏好：${backendLabel(i.launch_backend_preference)}；有效后端：${backendLabel(i.launch_backend_effective)}；GFU v${i.gfu_version || "3.6.1"} 已就绪。`;
    }
    if (save) save.disabled = !local || busy || !i.gfu_available && select && select.value === "gfu";
  }

  function renderStatus() {
    const s = status || (info && info.launch_policy) || null;
    const host = $("desktopLaunchPolicyStatus");
    if (host) host.textContent = policySummary(s);
    const check = $("desktopLaunchPolicyCheckBtn");
    if (check) check.disabled = busy;
    const override = $("desktopLaunchOverrideBtn");
    if (override) {
      const show = Boolean(s && s.action === "force_gfu" && s.preference === "exh" && !s.override_active);
      override.classList.toggle("is-hidden", !show);
      override.disabled = busy || !info || info.local === false;
    }
    const clear = $("desktopLaunchClearOverrideBtn");
    if (clear) {
      clear.classList.toggle("is-hidden", !(s && s.override_active));
      clear.disabled = busy || !info || info.local === false;
    }
  }

  function renderBanner() {
    if (!banner) return;
    const s = status || (info && info.launch_policy) || null;
    if (!s || s.action !== "force_gfu") { banner.classList.add("is-hidden"); return; }
    const title = $("launchPolicyBannerTitle");
    const desc = $("launchPolicyBannerDesc");
    banner.classList.remove("is-hidden");
    banner.classList.toggle("is-warning", Boolean(s.override_active));
    if (s.override_active) {
      title.textContent = "已手动跳过云控：仍在使用 ExH";
      desc.textContent = "你已知晓 ExH 可能与当前游戏版本不兼容。下一次启动仍会使用 ExH，直到你改回或发布新的云控策略。";
    } else {
      title.textContent = "云控已切换到备用启动器 GFU";
      desc.textContent = s.notice || "当前 ExH 与游戏版本可能存在兼容问题，已临时切换到 GFU。";
    }
  }

  function showNoticeIfNeeded() {
    ensureOverlay();
    const s = status || (info && info.launch_policy) || null;
    if (!s || !s.notice_unseen || !s.notice_key) return;
    if (showingNoticeKey === s.notice_key) return;
    showingNoticeKey = s.notice_key;
    const forced = s.action === "force_gfu";
    $("launchPolicyModalTitle").textContent = forced ? "ExH 兼容性提醒" : "ExH 已恢复兼容";
    $("launchPolicyModalSub").textContent = forced ? "云控策略已生效" : "云控策略已恢复";
    let desc = s.notice || "";
    if (!forced && s.preference === "gfu") desc += " 你当前手动选择了 GFU，仍将使用 GFU。";
    $("launchPolicyModalDesc").textContent = desc;
    $("launchPolicyModalDetail").textContent = `revision ${s.revision == null ? "-" : s.revision} · ${s.reason || ""}`;
    const override = $("launchPolicyModalOverride");
    override.classList.toggle("is-hidden", !(forced && s.preference === "exh"));
    override.disabled = false;
    modal.hidden = false;
  }

  async function refresh() {
    try {
      const data = await getJson("/api/desktop/info");
      info = data;
      status = data.launch_policy || null;
      ensureOverlay();
      applyBackendControls();
      renderStatus();
      renderBanner();
      showNoticeIfNeeded();
      if (L().loadDesktopInfo && !syncingDesktop) {
        // Keep the legacy launch button/state in sync with the effective backend.
        syncingDesktop = true;
        try { await L().loadDesktopInfo(); } catch (_) { /* ignore */ } finally { syncingDesktop = false; }
      }
    } catch (error) {
      const host = $("desktopLaunchPolicyStatus");
      if (host) host.textContent = `无法读取启动策略：${String(error && error.message || error)}`;
    }
  }

  async function postAction(path, payload) {
    if (busy) return;
    busy = true;
    try {
      return await getJson(path, { method: "POST", body: JSON.stringify(payload || {}) });
    } finally {
      busy = false;
    }
  }

  async function ackCurrent() {
    ensureOverlay();
    const s = status || (info && info.launch_policy) || null;
    const key = s && s.notice_key;
    modal.hidden = true;
    showingNoticeKey = "";
    if (!key) return;
    try {
      await postAction("/api/launch-policy/notice/ack", { key });
    } catch (error) {
      toast(`启动策略通知确认失败：${String(error && error.message || error)}`);
    }
    await refresh();
  }

  async function overrideFromModal() {
    ensureOverlay();
    const s = status || (info && info.launch_policy) || null;
    if (!s || s.action !== "force_gfu" || s.preference !== "exh") return;
    try {
      await postAction("/api/launch-policy/override", { action: "use_exh" });
      toast("已知晓风险：当前云控 revision 内继续使用 ExH");
      modal.hidden = true;
      showingNoticeKey = "";
      if (s.notice_key) { try { await postAction("/api/launch-policy/notice/ack", { key: s.notice_key }); } catch (_) {} }
    } catch (error) {
      toast(`设置手动例外失败：${String(error && error.message || error)}`);
    }
    await refresh();
  }

  async function saveBackend() {
    if (busy) return;
    const select = $("desktopLaunchBackend");
    const fpsInput = $("desktopGfuFps");
    if (!select || !fpsInput) return;
    const value = select.value === "gfu" ? "gfu" : "exh";
    const fps = asInt(fpsInput.value);
    if (!Number.isFinite(fps) || fps < 1 || fps > 1000) { toast("GFU 帧率上限必须是 1–1000 的整数"); return; }
    busy = true;
    try {
      await getJson("/api/desktop/settings", { method: "POST", body: JSON.stringify({ launch_backend: value, gfu_fps: fps }) });
      toast("启动后端设置已保存");
    } catch (error) {
      toast(`保存启动后端失败：${String(error && error.message || error)}`);
    } finally {
      busy = false;
      await refresh();
    }
  }

  async function checkPolicy() {
    if (busy) return;
    busy = true;
    try {
      await getJson("/api/launch-policy/check", { method: "POST", body: "{}" });
      toast("已检查启动策略");
    } catch (error) {
      toast(`检查启动策略失败：${String(error && error.message || error)}`);
    } finally {
      busy = false;
      await refresh();
    }
  }

  async function overrideFromSettings() {
    if (!window.confirm("仍使用 ExH 可能遇到与当前游戏版本的兼容性问题，且风险自负。确定在本云控 revision 内继续使用 ExH 吗？")) return;
    try {
      await postAction("/api/launch-policy/override", { action: "use_exh" });
      toast("已记录手动例外：本云控 revision 内仍用 ExH");
    } catch (error) {
      toast(`设置手动例外失败：${String(error && error.message || error)}`);
    }
    await refresh();
  }

  async function clearOverride() {
    try {
      await postAction("/api/launch-policy/override", { action: "clear" });
      toast("已恢复云控强制 GFU");
    } catch (error) {
      toast(`恢复云控强制失败：${String(error && error.message || error)}`);
    }
    await refresh();
  }

  function bind() {
    ensureOverlay();
    $("desktopLaunchSaveBtn")?.addEventListener("click", saveBackend);
    $("desktopLaunchPolicyCheckBtn")?.addEventListener("click", checkPolicy);
    $("desktopLaunchOverrideBtn")?.addEventListener("click", overrideFromSettings);
    $("desktopLaunchClearOverrideBtn")?.addEventListener("click", clearOverride);
    document.addEventListener("momo:desktop", () => { if (!syncingDesktop) refresh(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
    window.addEventListener("focus", () => { refresh(); });
    refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bind);
  else bind();
})();
