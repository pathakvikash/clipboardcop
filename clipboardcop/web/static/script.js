"use strict";
// ClipboardCop web UI. No dependencies, no build step, no network beyond the app's own /api routes.

const POLL_INTERVAL = 2000;
const ROUTES = ["overview", "clipboard", "commands", "meetings", "summaries", "chat", "settings"];
const TITLES = {
  overview: "Overview", clipboard: "Clipboard", commands: "Commands", meetings: "Meetings",
  summaries: "Summaries", chat: "Chat", settings: "Settings",
};
const THEME_KEY = "clipboardcop-theme";

const $ = (id) => document.getElementById(id);
const activePolls = new Map();
let currentRoute = "";
let viewerGen = 0; // bumped on every openViewer so late Explain results are dropped
let currentEntryId = null; // entry shown in the viewer dialog (null for transcripts etc.)
let viewerText = ""; // text currently in the viewer, for Copy / Explain
let processingPoll = null; // interval id while a manual recording transcribes
let chatHistory = [];
let chatGen = 0; // bumped by clearChat so in-flight answers are dropped
let chatConnectorsLoaded = false;
let summarizeConnectorsLoaded = false;
const entryCache = new Map(); // id -> entry, so Copy/Explain need no extra request

// ---------- utilities ----------

function esc(text) {
  if (text == null) return "";
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function ico(name) {
  return `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

// Labelled icon button for dynamically rendered rows (handled by one delegated listener).
function ibtn(act, label, icon, attrs = "", cls = "") {
  return `<button type="button" class="icon-btn ${cls}" data-act="${act}" ${attrs} aria-label="${esc(label)}" title="${esc(label)}">${ico(icon)}</button>`;
}

// JSON helper; always resolves with the parsed body (or {}), adding _status and a fallback error.
async function api(method, path, body) {
  const opts = { method };
  if (body !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  let data = {};
  try { data = await resp.json(); } catch (e) { /* non-JSON body */ }
  data._status = resp.status;
  if (!resp.ok && !data.error) data.error = `Request failed (${resp.status})`;
  return data;
}

function toast(message, type = "info") {
  const box = $("app-toasts");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  box.appendChild(el);
  while (box.children.length > 3) box.firstChild.remove();
  setTimeout(() => el.remove(), type === "error" ? 6000 : 4000);
}

function show(el, on = true) { if (el) el.hidden = !on; }

function fmtDate(iso) { return iso ? new Date(iso).toLocaleString() : ""; }
function today() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().split("T")[0];
}

async function withLoading(btnId, fn) {
  const btn = $(btnId);
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  btn.classList.add("loading");
  btn.setAttribute("aria-busy", "true");
  try { await fn(); } finally {
    btn.disabled = false;
    btn.classList.remove("loading");
    btn.removeAttribute("aria-busy");
  }
}

function emptyHtml(msg) { return `<p class="empty">${msg}</p>`; }

// ---------- dialogs ----------

function confirmDialog(message, confirmText = "Delete") {
  return new Promise((resolve) => {
    const dlg = $("dlg-confirm");
    $("dlg-confirm-msg").textContent = message;
    $("dlg-confirm-ok").textContent = confirmText;
    dlg.returnValue = "cancel";
    dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true });
    dlg.showModal();
    $("dlg-confirm-cancel").focus();
  });
}

function promptDialog(label, value) {
  return new Promise((resolve) => {
    const dlg = $("dlg-prompt");
    $("dlg-prompt-label").textContent = label;
    $("dlg-prompt-input").value = value;
    dlg.returnValue = "cancel";
    dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok" ? $("dlg-prompt-input").value.trim() : null), { once: true });
    dlg.showModal();
    $("dlg-prompt-input").select();
  });
}

// Stop Explain polls that write into the shared viewer result box.
function stopViewerPolls() {
  for (const [sid, info] of [...activePolls]) if (info.resultId === "dlg-result") stopPolling(sid);
}

// Open the shared viewer. mode: "text" | "image" | "html"; opts.entryId enables Delete.
function openViewer(title, mode, opts = {}) {
  $("dlg-title").textContent = title;
  show($("dlg-text"), mode === "text");
  show($("dlg-image"), mode === "image");
  show($("dlg-html"), mode === "html");
  show($("dlg-result"), false);
  $("dlg-result").innerHTML = "";
  viewerGen++;
  stopViewerPolls();
  currentEntryId = opts.entryId || null;
  show($("dlg-delete"), !!opts.entryId);
  show($("dlg-copy"), !!opts.copy);
  show($("dlg-explain"), !!opts.explain);
  const dlg = $("dlg-viewer");
  if (!dlg.open) dlg.showModal();
}

function closeViewer() {
  const dlg = $("dlg-viewer");
  if (dlg.open) dlg.close();
  currentEntryId = null;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    // Fallback for browsers/contexts without the async clipboard API.
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    ta.remove();
    if (!ok) { toast("Could not copy to clipboard", "error"); return; }
  }
  toast("Copied to clipboard", "success");
}

// ---------- theme ----------

function effectiveTheme() {
  const set = document.documentElement.getAttribute("data-theme");
  if (set) return set;
  return window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function renderThemeButton() {
  const btn = $("app-theme-toggle");
  const dark = effectiveTheme() === "dark";
  const label = dark ? "Switch to light theme" : "Switch to dark theme";
  btn.setAttribute("aria-label", label);
  btn.title = label;
  btn.innerHTML = ico(dark ? "sun" : "moon");
}

function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem(THEME_KEY); } catch (e) { /* storage blocked */ }
  if (saved === "light" || saved === "dark") document.documentElement.setAttribute("data-theme", saved);
  renderThemeButton();
  $("app-theme-toggle").addEventListener("click", () => {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* storage blocked */ }
    renderThemeButton();
  });
  if (window.matchMedia) {
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", renderThemeButton);
  }
}

// ---------- routing ----------

function routeFromHash() {
  const r = location.hash.replace(/^#/, "");
  return ROUTES.includes(r) ? r : "overview";
}

// Hash changes that are not routes (e.g. an in-page anchor) must not switch the page.
function onHashChange() {
  const r = location.hash.replace(/^#/, "");
  if (ROUTES.includes(r)) showRoute(r, true);
}

function showRoute(route, focus) {
  currentRoute = route;
  ROUTES.forEach((r) => { show($(`view-${r}`), r === route); });
  document.querySelectorAll(".nav-link").forEach((a) => {
    if (a.dataset.route === route) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  document.title = `${TITLES[route]} - ClipboardCop`;
  if (focus) {
    const h = document.querySelector(`#view-${route} h1`);
    if (h) h.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    $("app-main").scrollTop = 0;
  }
  const loaders = {
    overview: () => { updateDaemonStatus(); updateStats(); loadRecentEntries(); checkOllamaStatus(); },
    clipboard: () => loadEntries(),
    commands: () => { loadCommands(); checkCommandHookStatus(); },
    meetings: () => loadMeetingsTab(),
    summaries: () => { checkOllamaStatus(); loadSummarizeConnectors(); },
    chat: () => loadChatTab(),
    settings: () => { loadOllamaConfig(); loadDbInfo(); loadMeetingStatus(); loadModels(); },
  };
  loaders[route]();
}

// ---------- async AI sessions (poll /api/summary/status) ----------

function savePollState() {
  const state = {};
  for (const [sid, info] of activePolls) {
    state[sid] = { resultId: info.resultId, type: info.type, initialData: info.initialData };
  }
  try { sessionStorage.setItem("ai_polls", JSON.stringify(state)); } catch (e) { /* ignore */ }
}

function resumeActivePolls() {
  try {
    const stored = JSON.parse(sessionStorage.getItem("ai_polls") || "{}");
    for (const [sid, info] of Object.entries(stored)) pollStatus(sid, info.resultId, info.type, info.initialData);
  } catch (e) {
    try { sessionStorage.removeItem("ai_polls"); } catch (err) { /* ignore */ }
  }
}

async function pollStatus(sessionId, resultId, type, initialData) {
  if (activePolls.has(sessionId) || !$(resultId)) return;
  const info = { resultId, type, initialData, intervalId: null };
  activePolls.set(sessionId, info);
  savePollState();

  const check = async () => {
    try {
      const resp = await fetch(`/api/summary/status/${sessionId}`);
      if (!resp.ok) {
        if (resp.status === 404) stopPolling(sessionId);
        return;
      }
      const data = await resp.json();
      if (!activePolls.has(sessionId)) return; // stopped while the request was in flight
      if (data.status === "completed") {
        stopPolling(sessionId);
        renderAiResult(resultId, type, initialData, data.result);
      } else if (data.status === "error") {
        stopPolling(sessionId);
        showAiError(resultId, data.error || "AI analysis failed");
      }
    } catch (e) { /* transient; retry on next tick */ }
  };
  info.intervalId = setInterval(check, POLL_INTERVAL);
  check();
}

function stopPolling(sessionId) {
  const info = activePolls.get(sessionId);
  if (!info) return;
  if (info.intervalId) clearInterval(info.intervalId);
  activePolls.delete(sessionId);
  savePollState();
}

function formatAiText(text) {
  if (!text) return "<p>No AI analysis available.</p>";
  return text.split("\n").filter(Boolean).map((l) => `<p>${esc(l)}</p>`).join("");
}

function statsRow(d) {
  return `<div class="chips"><span class="chip">${d.text_entries} text</span><span class="chip">${d.image_entries} images</span><span class="chip">${d.total_size_kb.toFixed(1)} KB</span></div>`;
}

function renderAiResult(resultId, type, init, result) {
  const div = $(resultId);
  if (!div) return;
  div.className = "result success";
  show(div, true);
  let head = "";
  if (type === "daily_summary") {
    head = `<div class="result-head"><strong>Daily summary: ${esc(init.date)}</strong><span class="meta">${init.entry_count} entries</span></div>${statsRow(init)}`;
  } else if (type === "weekly_summary") {
    head = `<div class="result-head"><strong>Weekly summary: ${esc(init.start_date)} to ${esc(init.end_date)}</strong><span class="meta">${init.entry_count} entries</span></div>${statsRow(init)}`;
  } else if (type === "analyze") {
    head = `<div class="result-head"><strong>Analysis of last ${init.entries_analyzed} entries</strong></div>`;
  } else if (type === "explain") {
    head = `<div class="result-head"><strong>Explanation</strong></div>`;
  } else if (type === "summarize") {
    const ctx = init && init.context_title ? `<span class="meta">${esc(init.context_title)}</span>` : "";
    head = `<div class="result-head"><strong>Summary</strong>${ctx}</div>`;
  }
  div.innerHTML = `${head}<div class="ai-text">${formatAiText(result)}</div>`;
}

function showAiError(resultId, msg) {
  const div = $(resultId);
  if (!div) return;
  div.className = "result error";
  show(div, true);
  div.innerHTML = `<p>${esc(msg)}</p>`;
}

function showGenerating(resultId, message) {
  const div = $(resultId);
  if (!div) return;
  div.className = "result loading";
  show(div, true);
  div.innerHTML = `${esc(message)} <span class="spinner"></span>`;
}

function showOllamaUnavailable(resultId, hint) {
  const div = $(resultId);
  if (!div) return;
  div.className = "result";
  show(div, true);
  div.innerHTML = `<p class="muted">${esc(hint || "Ollama is not available. Install and run Ollama, then pick a model in Settings.")}</p>`;
}

// ---------- Ollama ----------

function paintOllamaPills(data, err) {
  ["ov-ollama", "sm-ollama", "ch-ollama"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    if (err) { el.className = "pill bad"; el.textContent = "Connection error"; return; }
    if (data.available) { el.className = "pill ok"; el.textContent = `Ollama: ${data.model}`; return; }
    el.className = "pill bad";
    const hint = data.models && data.models.length ? ` (installed: ${data.models.join(", ")})` : "";
    el.textContent = `Ollama not available${hint}`;
  });
}

async function checkOllamaStatus() {
  try {
    paintOllamaPills(await api("GET", "/api/ollama/status"));
  } catch (e) {
    paintOllamaPills(null, true);
  }
}

async function refreshModelsDropdown(selectModel) {
  const select = $("st-ollama-model");
  select.innerHTML = '<option value="">Loading models…</option>';
  try {
    const data = await api("GET", "/api/ollama/status");
    if (data.models && data.models.length > 0) {
      select.innerHTML = data.models
        .map((m) => `<option value="${esc(m)}" ${m === selectModel ? "selected" : ""}>${esc(m)}</option>`).join("");
    } else {
      select.innerHTML = '<option value="">No models found: run ollama pull &lt;model&gt;</option>';
    }
  } catch (e) {
    select.innerHTML = '<option value="">Could not connect to Ollama</option>';
  }
}

async function loadOllamaConfig() {
  try {
    const data = await api("GET", "/api/ollama/status");
    $("st-ollama-url").value = data.url || "http://localhost:11434";
    await refreshModelsDropdown(data.model);
    paintOllamaPills(data);
  } catch (e) {
    console.error("Error loading Ollama config:", e);
  }
}

async function saveOllamaSettings() {
  const url = $("st-ollama-url").value;
  const model = $("st-ollama-model").value;
  if (!url) { toast("Ollama URL is required", "error"); return; }
  if (!model) { toast("Please select a model", "error"); return; }
  await withLoading("st-ollama-save", async () => {
    try {
      const data = await api("POST", "/api/ollama/config", { url, model });
      if (data.success) {
        toast(`Settings saved. Using model: ${data.model}`, "success");
        checkOllamaStatus();
      } else {
        toast(data.error || "Failed to save settings", "error");
      }
    } catch (e) {
      toast("Error saving settings", "error");
    }
  });
}

async function runOllamaDiagnostics() {
  const out = $("st-ollama-diag-result");
  await withLoading("st-ollama-diag", async () => {
    show(out, true);
    out.className = "result loading";
    out.innerHTML = '<span class="spinner"></span> Checking Ollama…';
    try {
      const d = await api("GET", "/api/ollama/debug");
      if (d.error && !d.ollama_url) { showAiError("st-ollama-diag-result", d.error); return; }
      const errors = d.errors || [];
      const models = d.models_available || [];
      out.className = errors.length ? "result error" : "result success";
      out.innerHTML = `
        <dl class="kv">
          <dt>URL</dt><dd>${esc(d.ollama_url)}</dd>
          <dt>Model</dt><dd>${esc(d.model)}</dd>
          <dt>Timeout</dt><dd>${esc(d.timeout)} s</dd>
          <dt>Service</dt><dd>${d.service_running ? "running" : "not reachable"}</dd>
          <dt>Installed models</dt><dd>${models.length ? esc(models.join(", ")) : "none"}</dd>
        </dl>
        ${errors.length ? `<ul class="issues">${errors.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>` : "<p>No problems found.</p>"}`;
    } catch (e) {
      showAiError("st-ollama-diag-result", "Diagnostics request failed.");
    }
  });
}

// ---------- daemon, services, stats ----------

async function updateDaemonStatus() {
  try {
    const data = await api("GET", "/api/daemon/status");
    const box = $("ov-daemon-status");
    if (data.running) {
      const r = data.resources || {};
      const cpu = r.cpu_percent != null ? r.cpu_percent.toFixed(1) : "?";
      const mem = r.mem_percent != null ? r.mem_percent.toFixed(1) : "?";
      const rss = r.rss_mb != null ? r.rss_mb.toFixed(1) : "?";
      box.className = "status-box running";
      box.innerHTML = `<span class="dot on"></span><strong>Daemon is running</strong>
        <span class="muted">${data.pid != null ? `PID ${esc(data.pid)}` : ""}</span>
        <span class="muted">CPU ${cpu}%</span><span class="muted">Memory ${mem}% (${rss} MB)</span>`;
    } else {
      box.className = "status-box stopped";
      box.innerHTML = '<span class="dot off"></span><strong>Daemon is not running</strong>';
    }
    loadServices();
  } catch (e) {
    console.error("Error checking daemon status:", e);
  }
}

async function startDaemon() {
  try {
    const data = await api("POST", "/api/daemon/start");
    if (data.success) {
      toast(data.already_running ? `Already running (PID ${data.pid})` : `Daemon started (PID ${data.pid})`, data.already_running ? "info" : "success");
      updateDaemonStatus();
    } else {
      toast(data.error || "Failed to start daemon", "error");
    }
  } catch (e) {
    toast("Error starting daemon", "error");
  }
}

async function stopDaemon() {
  try {
    const data = await api("POST", "/api/daemon/stop");
    if (data.success) {
      toast(data.already_stopped ? "Daemon is not running" : `Daemon stopped (PID ${data.pid})`, data.already_stopped ? "info" : "success");
      updateDaemonStatus();
    } else {
      toast(data.error || "Failed to stop daemon", "error");
    }
  } catch (e) {
    toast("Error stopping daemon", "error");
  }
}

async function meetingDaemon(fn) {
  await fn();
  loadMeetingsTab();
  loadServices();
}

async function updateStats() {
  try {
    const d = await api("GET", "/api/stats");
    $("ov-stat-total").textContent = d.total_entries || 0;
    $("ov-stat-text").textContent = d.text_entries || 0;
    $("ov-stat-image").textContent = d.image_entries || 0;
    $("ov-stat-size").textContent = (d.total_size_mb || 0).toFixed(2) + " MB";
  } catch (e) {
    console.error("Error loading statistics:", e);
  }
}

async function loadServices() {
  const el = $("ov-services");
  try {
    const data = await api("GET", "/api/meetings/status");
    const rows = (data.subsystems || []).map((s) =>
      `<div class="svc-row"><span class="dot ${s.running ? "on" : "off"}"></span><span>${esc(s.name)}</span><span class="muted">${s.running ? "running" : "stopped"}</span></div>`).join("");
    const line = data.daemon_running ? `Daemon running (PID ${data.pid})` : "Daemon stopped. Start it to run these services.";
    el.innerHTML = `<p class="muted">${esc(line)}</p>${rows}`;
  } catch (e) {
    el.innerHTML = '<p class="muted">Error loading services</p>';
  }
}

// ---------- clipboard entries ----------

function entryRow(e, compact) {
  entryCache.set(e.id, e);
  const imageUrl = e.image_url || (e.image_path ? `/api/images/${e.image_path}` : "");
  const ts = fmtDate(e.timestamp);
  const size = e.size_kb ? e.size_kb.toFixed(1) + " KB" : "";
  const text = e.content || e.preview || "";
  let preview;
  if (e.type === "text") preview = `<div class="preview">${esc(text.substring(0, compact ? 120 : 200))}</div>`;
  else if (imageUrl) preview = `<div class="preview"><img class="thumb" src="${esc(imageUrl)}" alt="Clipboard image" loading="lazy" /></div>`;
  else preview = `<div class="preview">Image: ${esc(e.image_path || "")}</div>`;
  const pinLabel = e.pinned ? "Unpin" : "Pin to top";
  const acts = [
    ibtn("entry-view", "View entry", "eye", `data-id="${e.id}"`),
    e.type === "text" ? ibtn("entry-copy", "Copy text", "copy", `data-id="${e.id}"`) : "",
    e.type === "text" ? ibtn("entry-explain", "Explain with AI", "bulb", `data-id="${e.id}"`) : "",
    ibtn("entry-pin", pinLabel, "pin", `data-id="${e.id}"`, e.pinned ? "active" : ""),
    ibtn("entry-delete", "Delete entry", "trash", `data-id="${e.id}"`, "danger"),
  ].join("");
  return `<article class="item ${e.type}${e.pinned ? " pinned" : ""}">
    <div class="item-head">
      <div class="item-meta"><span class="badge ${esc(e.type)}">${esc(e.type)}</span>${e.pinned ? '<span class="badge pin">pinned</span>' : ""}<span class="muted">${esc(ts)}</span><span class="muted">${size}</span></div>
      <div class="actions">${acts}</div>
    </div>${preview}</article>`;
}

function groupByPinned(items, render, allLabel) {
  const pinned = items.filter((x) => x.pinned);
  const rest = items.filter((x) => !x.pinned);
  let html = "";
  if (pinned.length) html += `<h3 class="group">Pinned</h3>` + pinned.map(render).join("");
  if (rest.length) {
    if (pinned.length) html += `<h3 class="group">${allLabel}</h3>`;
    html += rest.map(render).join("");
  }
  return html;
}

function entryQuery() {
  const q = {
    limit: $("cb-limit").value || 50,
    pinned: $("cb-pinned").value || "all",
    sort: $("cb-sort").value || "date",
  };
  const type = $("cb-type").value;
  let s = `limit=${encodeURIComponent(q.limit)}&pinned=${q.pinned}&sort=${q.sort}`;
  if (type) s += `&type=${type}`;
  return s;
}

async function loadEntries() {
  const list = $("cb-list"), count = $("cb-count");
  try {
    const data = await api("GET", `/api/entries?${entryQuery()}`);
    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = emptyHtml("No entries found");
      count.textContent = "";
      return;
    }
    count.textContent = `${data.entries.length} entries shown`;
    list.innerHTML = groupByPinned(data.entries, (e) => entryRow(e, false), "All entries");
  } catch (e) {
    list.innerHTML = emptyHtml("Error loading entries");
  }
}

async function searchEntries() {
  const query = $("cb-search").value.trim();
  if (!query) { loadEntries(); return; }
  const list = $("cb-list"), count = $("cb-count");
  try {
    const data = await api("GET", `/api/entries/search?q=${encodeURIComponent(query)}&${entryQuery()}`);
    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = emptyHtml(`No entries matching "${esc(query)}"`);
      count.textContent = "";
      return;
    }
    count.textContent = `${data.entries.length} results for "${query}"`;
    list.innerHTML = groupByPinned(data.entries, (e) => entryRow(e, false), "All entries");
  } catch (e) {
    list.innerHTML = emptyHtml("Error searching entries");
  }
}

async function loadRecentEntries() {
  const box = $("ov-recent");
  try {
    const data = await api("GET", "/api/entries?limit=5");
    if (!data.entries || data.entries.length === 0) {
      box.innerHTML = emptyHtml("No entries yet. Copy something to get started.");
      return;
    }
    const a = box.contains(document.activeElement) ? document.activeElement : null;
    const keep = a && a.dataset.id ? `[data-act="${a.dataset.act}"][data-id="${a.dataset.id}"]` : null;
    box.innerHTML = data.entries.map((e) => entryRow(e, true)).join("");
    if (keep) { const el = box.querySelector(keep); if (el) el.focus({ preventScroll: true }); }
  } catch (e) {
    box.innerHTML = emptyHtml("Error loading entries");
  }
}

function refreshEntryViews() {
  loadEntries();
  loadRecentEntries();
  updateStats();
}

async function viewEntryById(id) {
  openViewer(`Entry #${id}`, "text", { entryId: id });
  $("dlg-text").textContent = "Loading…";
  viewerText = "";
  try {
    const data = await api("GET", `/api/entries/${id}`);
    if (data.error) throw new Error(data.error);
    $("dlg-title").textContent = `Entry #${id} (${data.type})`;
    if (data.type === "image" && data.image_url) {
      show($("dlg-text"), false);
      show($("dlg-image"), true);
      $("dlg-image").innerHTML = `<img src="${esc(data.image_url)}" alt="Clipboard image" />`;
      show($("dlg-copy"), false);
      show($("dlg-explain"), false);
    } else {
      viewerText = data.content || data.preview || "";
      $("dlg-text").textContent = viewerText || "(empty)";
      show($("dlg-copy"), !!viewerText);
      show($("dlg-explain"), !!viewerText);
    }
  } catch (e) {
    $("dlg-text").textContent = "Could not load entry content.";
  }
}

async function deleteEntry(id, fromViewer) {
  if (!(await confirmDialog("Delete this entry?"))) return;
  try {
    const data = await api("DELETE", `/api/entries/${id}`);
    if (data.success) {
      toast("Entry deleted", "success");
      if (fromViewer) closeViewer();
      refreshEntryViews();
    } else {
      toast("Failed to delete entry", "error");
    }
  } catch (e) {
    toast("Error deleting entry", "error");
  }
}

async function togglePin(id) {
  try {
    const data = await api("POST", `/api/entries/${id}/pin`);
    if (data.success) {
      toast(data.pinned ? "Pinned to top" : "Unpinned", "success");
      loadEntries();
      loadRecentEntries();
    } else {
      toast("Failed to toggle pin", "error");
    }
  } catch (e) {
    toast("Error toggling pin", "error");
  }
}

async function deleteByType(type) {
  if (!(await confirmDialog(`Delete all ${type} entries? This cannot be undone.`))) return;
  try {
    const data = await api("DELETE", `/api/entries/by-type/${type}`);
    if (data.success) {
      toast(`Deleted ${data.deleted} ${type} entries`, "success");
      refreshEntryViews();
    } else {
      toast("Failed to delete entries", "error");
    }
  } catch (e) {
    toast("Error deleting entries", "error");
  }
}

async function deleteAll() {
  if (!(await confirmDialog("Delete ALL entries? This cannot be undone."))) return;
  if (!(await confirmDialog("Are you really sure? This will remove all clipboard history.", "Yes, delete everything"))) return;
  try {
    const data = await api("DELETE", "/api/entries/clear-all");
    if (data.success) {
      toast(`Deleted all ${data.deleted} entries`, "success");
      refreshEntryViews();
    } else {
      toast("Failed to clear entries", "error");
    }
  } catch (e) {
    toast("Error clearing entries", "error");
  }
}

// Explain: POST content, then poll the session into the viewer dialog.
async function explainText(content, title) {
  if (!content) return;
  const res = $("dlg-result");
  if (!$("dlg-viewer").open) {
    openViewer(title || "Explain", "text", { copy: true });
    $("dlg-text").textContent = content;
    viewerText = content;
  }
  stopViewerPolls(); // a repeat click replaces the earlier session
  show(res, true);
  res.className = "result loading";
  res.innerHTML = 'Asking the model… <span class="spinner"></span>';
  await startExplain(content, "dlg-result");
}

async function startExplain(content, resultId) {
  const gen = viewerGen;
  try {
    const data = await api("POST", "/api/summary/explain", { content, type: "text" });
    if (resultId === "dlg-result" && gen !== viewerGen) return; // viewer moved to another entry
    if (data.error) { showAiError(resultId, data.error); return; }
    if (!data.ollama_available) { showOllamaUnavailable(resultId); return; }
    if (!data.session_id) { showAiError(resultId, "Could not start explanation."); return; }
    pollStatus(data.session_id, resultId, "explain", data);
  } catch (e) {
    showAiError(resultId, "Request failed.");
  }
}

// ---------- commands ----------

async function checkCommandHookStatus() {
  const badge = $("cmd-status");
  try {
    const data = await api("GET", "/api/commands/stats");
    if (data.total_unique_commands !== undefined) {
      badge.className = "pill ok";
      badge.textContent = `${data.total_runs || 0} runs, ${data.total_unique_commands || 0} unique`;
    } else {
      badge.className = "pill warn";
      badge.textContent = "Hook not capturing";
    }
  } catch (e) {
    badge.className = "pill bad";
    badge.textContent = "Daemon not running";
  }
}

function commandRow(cmd) {
  const ok = cmd.exit_code === 0;
  return `<article class="item command${cmd.pinned ? " pinned" : ""}">
    <div class="item-head">
      <div class="item-meta">
        <span class="badge command">cmd</span>${cmd.pinned ? '<span class="badge pin">pinned</span>' : ""}
        <span class="badge ${ok ? "ok" : "bad"}" title="Exit code">${ok ? "exit 0" : "exit " + esc(cmd.exit_code == null ? "?" : cmd.exit_code)}</span>
        <span class="muted" title="Last run">${esc(fmtDate(cmd.last_run))}</span>
        <span class="muted" title="Times run">x${esc(cmd.run_count)}</span>
      </div>
      <div class="actions">
        ${ibtn("command-copy", "Copy command", "copy", `data-id="${cmd.id}"`)}
        ${ibtn("command-pin", cmd.pinned ? "Unpin" : "Pin to top", "pin", `data-id="${cmd.id}"`, cmd.pinned ? "active" : "")}
        ${ibtn("command-delete", "Delete command", "trash", `data-id="${cmd.id}"`, "danger")}
      </div>
    </div>
    <div class="cmdline"><code>${esc(cmd.command)}</code></div>
    ${cmd.working_dir ? `<div class="muted cwd" title="Working directory">${esc(cmd.working_dir)}</div>` : ""}
  </article>`;
}

const commandCache = new Map();
function renderCommands(entries) {
  entries.forEach((c) => commandCache.set(c.id, c));
  return groupByPinned(entries, commandRow, "All commands");
}

async function loadCommands() {
  const list = $("cmd-list");
  try {
    const limit = $("cmd-limit").value || 50;
    const sort = $("cmd-sort").value || "last_run";
    const pinned = $("cmd-pinned").value || "all";
    const data = await api("GET", `/api/commands?limit=${encodeURIComponent(limit)}&sort=${sort}&pinned=${pinned}`);
    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = emptyHtml("No commands captured yet. Install the shell hook: <code>clipboardcop shell install</code>");
      return;
    }
    list.innerHTML = renderCommands(data.entries);
  } catch (e) {
    list.innerHTML = emptyHtml("Error loading commands");
  }
}

async function searchCommands() {
  const query = $("cmd-search").value.trim();
  if (!query) { loadCommands(); return; }
  const list = $("cmd-list");
  try {
    const limit = $("cmd-limit").value || 50;
    const pinned = $("cmd-pinned").value || "all";
    const sort = $("cmd-sort").value || "last_run";
    const data = await api("GET", `/api/commands/search?q=${encodeURIComponent(query)}&limit=${encodeURIComponent(limit)}&pinned=${pinned}&sort=${sort}`);
    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = emptyHtml(`No commands matching "${esc(query)}"`);
      return;
    }
    list.innerHTML = renderCommands(data.entries);
  } catch (e) {
    list.innerHTML = emptyHtml("Error searching commands");
  }
}

async function deleteAllCommands() {
  if (!(await confirmDialog("Delete ALL captured commands? This cannot be undone."))) return;
  if (!(await confirmDialog("Are you really sure?", "Yes, delete everything"))) return;
  try {
    const data = await api("DELETE", "/api/commands/clear-all");
    if (data.success) {
      toast(`Deleted all ${data.deleted} commands`, "success");
      loadCommands();
      checkCommandHookStatus();
    } else {
      toast("Failed to delete commands", "error");
    }
  } catch (e) {
    toast("Error deleting commands", "error");
  }
}

async function deleteCommandById(id) {
  if (!(await confirmDialog("Delete this command entry?"))) return;
  try {
    const data = await api("DELETE", `/api/commands/${id}`);
    if (data.success) {
      toast("Command deleted", "success");
      loadCommands();
      checkCommandHookStatus();
    } else {
      toast("Failed to delete command", "error");
    }
  } catch (e) {
    toast("Error deleting command", "error");
  }
}

async function togglePinCommand(id) {
  try {
    const data = await api("POST", `/api/commands/${id}/pin`);
    if (data.success) {
      toast(data.pinned ? "Pinned to top" : "Unpinned", "success");
      loadCommands();
    } else {
      toast("Failed to toggle pin", "error");
    }
  } catch (e) {
    toast("Error toggling pin", "error");
  }
}

// ---------- summaries ----------

async function getDailySummary(date, resultId) {
  showGenerating(resultId, "Loading daily summary…");
  try {
    const data = await api("GET", `/api/summary/daily/${encodeURIComponent(date)}`);
    if (data.error) { showAiError(resultId, data.error); return; }
    if (!data.ollama_available) { showOllamaUnavailable(resultId); return; }
    const div = $(resultId);
    div.className = "result success";
    div.innerHTML = `<div class="result-head"><strong>Daily summary: ${esc(date)}</strong><span class="meta">${data.entry_count} entries</span></div>${statsRow(data)}
      <div class="generating"><span class="spinner"></span> Generating AI insights…</div>`;
    if (data.session_id) pollStatus(data.session_id, resultId, "daily_summary", data);
  } catch (e) {
    showAiError(resultId, "Error loading daily summary");
  }
}

async function getWeeklySummary(date, days, resultId) {
  showGenerating(resultId, "Loading weekly summary…");
  try {
    const data = await api("GET", `/api/summary/weekly/${encodeURIComponent(date)}?days=${encodeURIComponent(days || 7)}`);
    if (data.error) { showAiError(resultId, data.error); return; }
    if (!data.ollama_available) { showOllamaUnavailable(resultId); return; }
    const div = $(resultId);
    div.className = "result success";
    div.innerHTML = `<div class="result-head"><strong>Weekly summary: ${esc(data.start_date)} to ${esc(data.end_date)}</strong><span class="meta">${data.entry_count} entries</span></div>${statsRow(data)}
      <div class="generating"><span class="spinner"></span> Generating AI insights…</div>`;
    if (data.session_id) pollStatus(data.session_id, resultId, "weekly_summary", data);
  } catch (e) {
    showAiError(resultId, "Error loading weekly summary");
  }
}

async function analyzeEntries(limit, resultId) {
  showGenerating(resultId, "Analyzing entries…");
  try {
    const data = await api("POST", "/api/summary/analyze", { limit: parseInt(limit, 10) });
    if (data.error) { showAiError(resultId, data.error); return; }
    if (!data.ollama_available) { showOllamaUnavailable(resultId, "Ollama is not available. Ensure the service is running."); return; }
    if (data.session_id) pollStatus(data.session_id, resultId, "analyze", data);
    else showOllamaUnavailable(resultId, "No entries to analyze yet.");
  } catch (e) {
    showAiError(resultId, "Error analyzing entries");
  }
}

// Connector pickers shared by Summaries and Chat.
async function fetchConnectorList() {
  try {
    return (await api("GET", "/api/connectors")).connectors || [];
  } catch (e) {
    return [];
  }
}

function fillConnectorSelect(sel, conns, includeNone) {
  const none = includeNone ? '<option value="">None (just chat)</option>' : "";
  sel.innerHTML = none + conns
    .map((c) => `<option value="${esc(c.id)}" title="${esc(c.description || "")}">${esc(c.label)}</option>`).join("");
}

async function fillItemsSelect(cid, itemSel, hint) {
  itemSel.innerHTML = "";
  if (!cid) { hint.textContent = ""; return; }
  try {
    const items = (await api("GET", `/api/connectors/${encodeURIComponent(cid)}/items?limit=50`)).items || [];
    itemSel.innerHTML = items
      .map((i) => `<option value="${esc(i.id)}">${esc(i.label)}${i.sublabel ? " - " + esc(i.sublabel) : ""}</option>`).join("");
    hint.textContent = items.length
      ? `${items.length} available. Select several with Ctrl/Cmd-click; none selected uses the latest 10.`
      : "No items yet";
  } catch (e) {
    hint.textContent = "Could not load items";
  }
}

// Multi-select gives {ids:[...]}; nothing selected gives {} (connector default of 10).
function pickerParams(itemSel) {
  const ids = Array.from(itemSel.selectedOptions).map((o) => o.value).filter(Boolean);
  return ids.length ? { ids } : {};
}

async function loadSummarizeConnectors() {
  const sel = $("sm-connector");
  if (summarizeConnectorsLoaded) return;
  const conns = await fetchConnectorList();
  fillConnectorSelect(sel, conns, false);
  summarizeConnectorsLoaded = true;
  onSummarizeConnectorChange(sel.value);
}

function onSummarizeConnectorChange(cid) {
  return fillItemsSelect(cid, $("sm-items"), $("sm-hint"));
}

async function runSummarize() {
  const cid = $("sm-connector").value;
  if (!cid) { toast("Pick a context", "error"); return; }
  const params = pickerParams($("sm-items"));
  showGenerating("sm-summarize-result", "Summarizing…");
  try {
    const data = await api("POST", "/api/summarize", { connector: cid, params });
    if (data.error) { showAiError("sm-summarize-result", data.error); return; }
    if (!data.ollama_available) { showAiError("sm-summarize-result", "Ollama is not available."); return; }
    if (!data.session_id) { showAiError("sm-summarize-result", "Could not start summary."); return; }
    pollStatus(data.session_id, "sm-summarize-result", "summarize", { context_title: data.context_title });
  } catch (e) {
    showAiError("sm-summarize-result", "Request failed.");
  }
}

// ---------- chat ----------

async function loadChatTab() {
  checkOllamaStatus();
  if (!chatConnectorsLoaded) {
    const sel = $("ch-connector");
    fillConnectorSelect(sel, await fetchConnectorList(), true);
    chatConnectorsLoaded = true;
    onChatConnectorChange(sel.value);
  }
}

async function onChatConnectorChange(cid) {
  show($("ch-item-wrap"), !!cid);
  await fillItemsSelect(cid, $("ch-items"), $("ch-hint"));
}

function appendChatMessage(role, text, cls) {
  const box = $("ch-messages");
  const empty = box.querySelector(".empty");
  if (empty) empty.remove();
  const el = document.createElement("div");
  el.className = `chat-msg ${role}${cls ? " " + cls : ""}`;
  el.textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

async function sendChat() {
  const input = $("ch-input");
  const question = (input.value || "").trim();
  if (!question) return;
  const connector = $("ch-connector").value;
  const params = pickerParams($("ch-items"));

  input.value = "";
  appendChatMessage("user", question);
  const pending = appendChatMessage("assistant", "Thinking…", "pending");
  const fail = (msg) => { pending.className = "chat-msg assistant error"; pending.textContent = msg; };

  try {
    const data = await api("POST", "/api/chat", { connector, params, question, history: chatHistory });
    if (data.error) { fail(data.error); return; }
    if (!data.ollama_available) { fail("Ollama is not available. Start it and set a model in Settings."); return; }
    if (!data.session_id) { fail("Could not start chat."); return; }
    if (data.context_title) {
      const ctx = document.createElement("div");
      ctx.className = "chat-context";
      ctx.textContent = "context: " + data.context_title;
      pending.parentNode.insertBefore(ctx, pending);
    }
    chatHistory.push({ role: "user", content: question });
    pollChat(data.session_id, pending);
  } catch (e) {
    fail("Request failed.");
  }
}

function pollChat(sessionId, bubble) {
  const gen = chatGen;
  const check = async () => {
    try {
      const resp = await fetch(`/api/summary/status/${sessionId}`);
      if (!resp.ok) {
        if (resp.status === 404) { clearInterval(timer); bubble.className = "chat-msg assistant error"; bubble.textContent = "Session expired."; }
        return;
      }
      const data = await resp.json();
      if (gen !== chatGen) { clearInterval(timer); return; }
      if (data.status === "completed") {
        clearInterval(timer);
        const answer = data.result || "(no answer)";
        bubble.className = "chat-msg assistant";
        bubble.textContent = answer;
        chatHistory.push({ role: "assistant", content: answer });
        $("ch-messages").scrollTop = $("ch-messages").scrollHeight;
      } else if (data.status === "error") {
        clearInterval(timer);
        bubble.className = "chat-msg assistant error";
        bubble.textContent = data.error || "AI failed to answer.";
      }
    } catch (e) { /* retry next tick */ }
  };
  const timer = setInterval(check, POLL_INTERVAL);
  check();
}

function clearChat() {
  chatHistory = [];
  chatGen++;
  $("ch-messages").innerHTML = emptyHtml("Pick a context (or none), then ask a question.");
}

// ---------- meetings ----------

async function loadMeetingsTab() {
  await loadMeetingStatus();
  await loadTranscripts();
}

async function loadMeetingStatus() {
  const statusEl = $("mt-rec-status");
  try {
    const data = await api("GET", "/api/meetings/status");

    $("st-engine").value = data.engine === "whisper" ? "whisper" : "none";
    $("st-debug").checked = !!data.debug;
    $("st-debug-hint").textContent = data.debug ? `Saving to ${data.debug_dir || "debug/"}` : "";

    $("mt-rec-start").disabled = !!(data.manual_recording || data.processing || !data.daemon_running);
    $("mt-rec-stop").disabled = !data.manual_recording;

    if (data.manual_recording) {
      statusEl.className = "pill bad";
      statusEl.textContent = `Recording${data.current_meeting ? ": " + data.current_meeting : ""}`;
    } else if (data.processing) {
      statusEl.className = "pill warn";
      statusEl.innerHTML = '<span class="spinner"></span> Transcribing…';
    } else if (!data.daemon_running) {
      statusEl.className = "pill bad";
      statusEl.textContent = "Daemon stopped";
    } else {
      statusEl.className = "pill";
      statusEl.textContent = "Idle";
    }
    ensureProcessingPoll(data.processing);

    const env = data.environment || {};
    const backends = env.whisper_backends || [];
    const mark = (ok) => `<span class="badge ${ok ? "ok" : "bad"}">${ok ? "ok" : "missing"}</span>`;
    $("st-deps").innerHTML = `
      <div class="dep-row">${mark(env.sounddevice)}<span>sounddevice (microphone)</span></div>
      <div class="dep-row">${mark(env.audiotee)}<span>AudioTee (system audio)</span></div>
      <div class="dep-row">${mark(env.numpy)}<span>numpy (audio conversion)</span></div>
      <div class="dep-row">${mark(backends.length > 0)}<span>Whisper backend: ${backends.length ? esc(backends.join(", ")) : "none installed"}</span></div>
      <p class="muted">${env.ready ? "Libraries ready." : "Missing dependencies. See MEETINGS.md."}</p>`;

    const warn = $("mt-mic-warning");
    if (env.sounddevice) {
      if (currentRoute === "meetings") { // the warning lives on the Meetings page only
        let micOk = false;
        try { micOk = !!(await api("GET", "/api/meetings/mic-test")).available; } catch (e) { micOk = false; }
        show(warn, !micOk);
      }
    } else {
      show(warn, false);
    }
  } catch (e) {
    statusEl.className = "pill bad";
    statusEl.textContent = "Error loading status";
  }
}

// Poll every 5s while a transcription runs; when it finishes, refresh the list.
function ensureProcessingPoll(isProcessing) {
  if (isProcessing && !processingPoll) {
    processingPoll = setInterval(loadMeetingStatus, 5000);
  } else if (!isProcessing && processingPoll) {
    clearInterval(processingPoll);
    processingPoll = null;
    loadTranscripts();
  }
}

async function startRecording() {
  try {
    const data = await api("POST", "/api/meetings/record/start", {});
    if (data.error) toast(data.error, "error");
    else toast("Recording started", "success");
  } catch (e) {
    toast("Error starting recording", "error");
  }
  loadMeetingStatus();
}

async function stopRecording() {
  try {
    const data = await api("POST", "/api/meetings/record/stop");
    if (data.error) toast(data.error, "error");
    else toast("Stopped. Transcribing in the background…", "info");
  } catch (e) {
    toast("Error stopping recording", "error");
  }
  loadMeetingStatus();
}

async function loadTranscripts() {
  const list = $("mt-list");
  try {
    const data = await api("GET", "/api/meetings/transcripts?limit=100");
    const items = data.transcripts || [];
    if (items.length === 0) {
      list.innerHTML = emptyHtml("No transcripts yet. They appear here after your first recorded meeting.");
      return;
    }
    list.innerHTML = items.map((t) => {
      const kb = t.size != null ? (t.size / 1024).toFixed(1) + " KB" : "";
      const n = `data-name="${esc(t.name)}"`;
      return `<article class="item">
        <div class="item-head">
          <div class="item-meta"><span class="badge">transcript</span><strong class="wrap">${esc(t.name)}</strong></div>
          <div class="actions">
            ${ibtn("tr-view", "View transcript", "eye", n)}
            ${t.debug ? ibtn("tr-debug", "View diagnostics", "activity", n) : ""}
            ${ibtn("tr-rename", "Rename transcript", "edit", n)}
            ${ibtn("tr-delete", "Delete transcript", "trash", n, "danger")}
          </div>
        </div>
        <div class="muted">${esc(fmtDate(t.modified))} ${kb ? " - " + kb : ""}</div>
      </article>`;
    }).join("");
  } catch (e) {
    list.innerHTML = emptyHtml("Error loading transcripts");
  }
}

async function viewTranscript(name) {
  openViewer(name, "text", { copy: true });
  $("dlg-text").textContent = "Loading…";
  viewerText = "";
  try {
    const resp = await fetch(`/api/meetings/transcripts/${encodeURIComponent(name)}`);
    if (!resp.ok) throw new Error("not found");
    const data = await resp.json();
    viewerText = data.content || "";
    $("dlg-text").textContent = viewerText || "(empty)";
    show($("dlg-explain"), !!viewerText);
  } catch (e) {
    $("dlg-text").textContent = "Could not load transcript.";
    show($("dlg-copy"), false);
  }
}

async function viewDebugBundle(name) {
  openViewer(`Diagnostics: ${name}`, "html");
  const box = $("dlg-html");
  box.innerHTML = "Loading…";
  try {
    const data = await api("GET", `/api/meetings/debug-bundle/${encodeURIComponent(name)}`);
    if (!data.exists || !(data.files || []).length) {
      box.innerHTML = "<p>No diagnostic bundle for this meeting (it was recorded with diagnostic mode off).</p>";
      return;
    }
    const base = `/api/meetings/debug-bundle/${encodeURIComponent(data.bundle)}/file/`;
    const audio = data.files.filter((f) => f.kind === "audio");
    const texts = data.files.filter((f) => f.kind === "text");
    let html = '<p class="muted">Play the captured tracks to hear what was recorded (mic = you, system = the far end). Garbled or silent audio points to a capture problem; clear audio with wrong text means the model got it wrong.</p>';
    audio.forEach((f) => {
      const url = base + encodeURIComponent(f.name);
      html += `<div class="diag"><div><strong>${esc(f.name)}</strong> <span class="muted">(${(f.size / 1024).toFixed(0)} KB)</span>
        <a class="icon-btn" href="${url}" download aria-label="Download ${esc(f.name)}" title="Download">${ico("download")}</a></div>
        <audio controls preload="none" src="${url}"></audio></div>`;
    });
    for (const f of texts) {
      const url = base + encodeURIComponent(f.name);
      let txt = "";
      try { txt = await (await fetch(url)).text(); } catch (e) { txt = "(could not load)"; }
      html += `<div class="diag"><div><strong>${esc(f.name)}</strong>
        <a class="icon-btn" href="${url}" download aria-label="Download ${esc(f.name)}" title="Download">${ico("download")}</a></div>
        <pre class="pre small">${esc(txt)}</pre></div>`;
    }
    box.innerHTML = html;
  } catch (e) {
    box.innerHTML = "<p>Could not load diagnostics.</p>";
  }
}

async function deleteTranscript(name) {
  if (!(await confirmDialog(`Delete transcript "${name}"? This cannot be undone.`))) return;
  try {
    const data = await api("DELETE", `/api/meetings/transcripts/${encodeURIComponent(name)}`);
    if (data.success) { toast("Transcript deleted", "success"); loadTranscripts(); }
    else toast(data.error || "Failed to delete transcript", "error");
  } catch (e) {
    toast("Error deleting transcript", "error");
  }
}

async function renameTranscript(name) {
  const newName = await promptDialog("Rename transcript to", name.replace(/\.txt$/, ""));
  if (!newName) return;
  try {
    const data = await api("POST", `/api/meetings/transcripts/${encodeURIComponent(name)}/rename`, { name: newName });
    if (data.success) { toast(`Renamed to "${data.transcript.name}"`, "success"); loadTranscripts(); }
    else toast(data.error || "Failed to rename transcript", "error");
  } catch (e) {
    toast("Error renaming transcript", "error");
  }
}

// ---------- settings: transcription setup (Whisper) ----------

async function loadModels() {
  const sel = $("st-model");
  try {
    const data = await api("GET", "/api/meetings/models");
    const models = data.models || [];
    sel.innerHTML = models.map((m) =>
      `<option value="${esc(m.id)}" ${m.id === data.current ? "selected" : ""}>${esc(m.label)} - ${m.cached ? "downloaded" : esc(m.size)}</option>`).join("");
    updateModelHint(models, data.current);
  } catch (e) {
    sel.innerHTML = "<option>Could not load models</option>";
  }
}

function updateModelHint(models, current) {
  const hint = $("st-model-hint");
  const m = (models || []).find((x) => x.id === current);
  show($("st-model-dl"), !!(m && !m.cached));
  show($("st-model-del"), !!(m && m.cached));
  hint.textContent = m ? (m.cached ? "Downloaded" : `Not downloaded (${m.size})`) : "";
}

async function modelAction(btnId, path, failMsg, okMsg, confirmMsg) {
  const modelId = $("st-model").value;
  if (!modelId) return;
  if (confirmMsg && !(await confirmDialog(confirmMsg(modelId)))) return;
  const btn = $(btnId);
  btn.disabled = true;
  try {
    const data = await api("POST", path, { model: modelId });
    toast(data.success ? (data.message || okMsg) : (data.error || failMsg), data.success ? "success" : "error");
  } catch (e) {
    toast(failMsg, "error");
  }
  btn.disabled = false;
  await loadModels();
}

async function setMeetingModel(model) {
  try {
    const data = await api("POST", "/api/meetings/model", { model });
    if (data.success) toast(`Model set to ${data.model}`, "success");
    else toast(data.error || "Failed to set model", "error");
  } catch (e) {
    toast("Error setting model", "error");
  }
  loadModels();
}

async function setMeetingEngine(engine) {
  try {
    const data = await api("POST", "/api/meetings/engine", { engine });
    toast(data.success ? `Engine set to ${data.engine}` : (data.error || "Failed to set engine"), data.success ? "success" : "error");
  } catch (e) {
    toast("Error setting engine", "error");
  }
  loadMeetingStatus();
}

async function setMeetingDebug(enabled) {
  try {
    const data = await api("POST", "/api/meetings/debug", { enabled });
    if (data.success) toast(enabled ? "Diagnostic mode on. Captured audio and raw model output will be saved per meeting." : "Diagnostic mode off", "success");
    else toast(data.error || "Failed to set diagnostic mode", "error");
  } catch (e) {
    toast("Error setting diagnostic mode", "error");
  }
  loadMeetingStatus();
}

async function probeSystemAudio() {
  const out = $("st-probe-result");
  const permBtn = $("st-probe-perm");
  await withLoading("st-probe", async () => {
    out.innerHTML = '<span class="spinner"></span> Sampling system audio (about 3 s)…';
    try {
      const d = await api("POST", "/api/meetings/probe", { seconds: 3 });
      if (d.error) { out.innerHTML = `<div class="bad-text">${esc(d.error)}</div>`; return; }
      if (d.silent || d.peak === 0) {
        out.innerHTML = '<div class="bad-text">Silent: the far end will not be transcribed.</div>' +
          '<div class="muted">Grant the system-audio permission, then quit and reopen your terminal and restart the daemon.</div>';
        show(permBtn, true);
      } else {
        out.innerHTML = `<div class="ok-text">Capturing system audio (peak ${esc(d.peak)}).</div>`;
        show(permBtn, false);
      }
      if (d.note) out.innerHTML += `<div class="muted">${esc(d.note)}</div>`;
    } catch (e) {
      out.innerHTML = '<div class="bad-text">Probe failed.</div>';
    }
  });
}

async function openPermissionSettings() {
  try {
    const d = await api("POST", "/api/meetings/open-permission-settings");
    if (d.success) toast("Opened Screen Recording settings. Enable your terminal or daemon app, then restart it.", "success");
    else toast(d.error || "Could not open settings", "error");
  } catch (e) {
    toast("Could not open settings", "error");
  }
}

async function loadDbInfo() {
  const box = $("st-db-info");
  try {
    const d = await api("GET", "/api/db/info");
    if (d.error) throw new Error(d.error);
    box.innerHTML = `<dl class="kv">
      <dt>Location</dt><dd>${esc(d.path)}</dd>
      <dt>Size</dt><dd>${d.size_kb.toFixed(1)} KB (${d.size_mb.toFixed(2)} MB)</dd>
      <dt>Status</dt><dd class="${d.exists ? "ok-text" : "bad-text"}">${d.exists ? "Available" : "Not found"}</dd></dl>`;
  } catch (e) {
    box.innerHTML = '<p class="muted">Error loading database info</p>';
  }
}

// ---------- wiring ----------

const ACTIONS = {
  "entry-view": (el) => viewEntryById(parseInt(el.dataset.id, 10)),
  "entry-copy": (el) => { const e = entryCache.get(parseInt(el.dataset.id, 10)); if (e) copyText(e.content || e.preview || ""); },
  "entry-explain": (el) => {
    const id = parseInt(el.dataset.id, 10);
    const e = entryCache.get(id);
    if (!e) return;
    openViewer(`Explain entry #${id}`, "text", { entryId: id, copy: true });
    viewerText = e.content || e.preview || "";
    $("dlg-text").textContent = viewerText;
    explainText(viewerText);
  },
  "entry-pin": (el) => togglePin(parseInt(el.dataset.id, 10)),
  "entry-delete": (el) => deleteEntry(parseInt(el.dataset.id, 10), false),
  "command-copy": (el) => { const c = commandCache.get(parseInt(el.dataset.id, 10)); if (c) copyText(c.command); },
  "command-pin": (el) => togglePinCommand(parseInt(el.dataset.id, 10)),
  "command-delete": (el) => deleteCommandById(parseInt(el.dataset.id, 10)),
  "tr-view": (el) => viewTranscript(el.dataset.name),
  "tr-debug": (el) => viewDebugBundle(el.dataset.name),
  "tr-rename": (el) => renameTranscript(el.dataset.name),
  "tr-delete": (el) => deleteTranscript(el.dataset.name),
};

function on(id, evt, fn) { $(id).addEventListener(evt, fn); }
function onEnter(id, fn) { on(id, "keydown", (e) => { if (e.key === "Enter") fn(); }); }

function setupEventListeners() {
  document.addEventListener("click", (e) => {
    const c = e.target.closest("[data-dlg-cancel]");
    if (c) c.closest("dialog").close("cancel");
    const el = e.target.closest("[data-act]");
    if (el && ACTIONS[el.dataset.act]) ACTIONS[el.dataset.act](el);
  });

  // Overview
  on("ov-daemon-start", "click", startDaemon);
  on("ov-daemon-stop", "click", stopDaemon);
  on("ov-daemon-refresh", "click", updateDaemonStatus);
  on("ov-analyze", "click", () => withLoading("ov-analyze", () => analyzeEntries(20, "ov-analysis-result")));
  on("ov-daily", "click", () => withLoading("ov-daily", () => getDailySummary(today(), "ov-daily-result")));
  on("ov-weekly", "click", () => withLoading("ov-weekly", () => getWeeklySummary(today(), 7, "ov-weekly-result")));

  // Clipboard
  on("cb-load", "click", loadEntries);
  on("cb-search-btn", "click", searchEntries);
  onEnter("cb-search", searchEntries);
  onEnter("cb-limit", loadEntries);
  ["cb-type", "cb-pinned", "cb-sort"].forEach((id) => on(id, "change", loadEntries));
  [["cb-del-text", "text"], ["cb-del-image", "image"], ["st-del-text", "text"], ["st-del-image", "image"]]
    .forEach(([id, t]) => on(id, "click", () => deleteByType(t)));
  on("cb-del-all", "click", deleteAll);
  on("st-del-all", "click", deleteAll);

  // Commands
  on("cmd-load", "click", loadCommands);
  on("cmd-search-btn", "click", searchCommands);
  onEnter("cmd-search", searchCommands);
  onEnter("cmd-limit", loadCommands);
  ["cmd-sort", "cmd-pinned"].forEach((id) => on(id, "change", loadCommands));
  on("cmd-del-all", "click", deleteAllCommands);

  // Meetings
  on("mt-refresh", "click", loadMeetingsTab);
  on("mt-transcripts-refresh", "click", loadTranscripts);
  on("mt-daemon-start", "click", () => meetingDaemon(startDaemon));
  on("mt-daemon-stop", "click", () => meetingDaemon(stopDaemon));
  on("mt-rec-start", "click", startRecording);
  on("mt-rec-stop", "click", stopRecording);

  // Summaries
  on("sm-daily-btn", "click", () => withLoading("sm-daily-btn", async () => {
    const date = $("sm-daily-date").value;
    if (date) await getDailySummary(date, "sm-daily-result");
  }));
  on("sm-weekly-btn", "click", () => withLoading("sm-weekly-btn", async () => {
    const date = $("sm-weekly-date").value;
    if (date) await getWeeklySummary(date, $("sm-weekly-days").value, "sm-weekly-result");
  }));
  on("sm-analyze-btn", "click", () => withLoading("sm-analyze-btn", () => analyzeEntries($("sm-analyze-limit").value, "sm-analyze-result")));
  on("sm-connector", "change", (e) => onSummarizeConnectorChange(e.target.value));
  on("sm-summarize-btn", "click", () => withLoading("sm-summarize-btn", runSummarize));
  on("sm-explain-btn", "click", () => withLoading("sm-explain-btn", async () => {
    const text = $("sm-explain-input").value.trim();
    if (!text) { toast("Paste some text to explain", "error"); return; }
    showGenerating("sm-explain-result", "Asking the model…");
    await startExplain(text, "sm-explain-result");
  }));

  // Chat
  on("ch-connector", "change", (e) => onChatConnectorChange(e.target.value));
  on("ch-send", "click", sendChat);
  on("ch-clear", "click", clearChat);
  on("ch-input", "keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(); } });

  // Settings
  on("st-ollama-save", "click", saveOllamaSettings);
  on("st-ollama-refresh", "click", () => refreshModelsDropdown($("st-ollama-model").value));
  on("st-ollama-diag", "click", runOllamaDiagnostics);
  on("st-engine", "change", (e) => setMeetingEngine(e.target.value));
  on("st-debug", "change", (e) => setMeetingDebug(e.target.checked));
  on("st-model", "change", (e) => setMeetingModel(e.target.value));
  on("st-model-dl", "click", () => modelAction("st-model-dl", "/api/meetings/models/download", "Download failed", "Model downloaded"));
  on("st-model-del", "click", () => modelAction("st-model-del", "/api/meetings/models/delete", "Delete failed", "Model deleted",
    (id) => `Delete cached model "${id}"? You can download it again later.`));
  on("st-probe", "click", probeSystemAudio);
  on("st-probe-perm", "click", openPermissionSettings);

  // Viewer dialog
  on("dlg-close", "click", closeViewer);
  on("dlg-viewer", "click", (e) => { if (e.target === $("dlg-viewer")) closeViewer(); }); // backdrop click
  on("dlg-viewer", "close", () => { currentEntryId = null; });
  on("dlg-copy", "click", () => copyText(viewerText));
  on("dlg-explain", "click", () => withLoading("dlg-explain", () => explainText(viewerText)));
  on("dlg-delete", "click", () => { if (currentEntryId) deleteEntry(currentEntryId, true); });
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  setupEventListeners();
  $("sm-daily-date").value = today();
  $("sm-weekly-date").value = today();
  window.addEventListener("hashchange", onHashChange);
  document.querySelector(".skip-link").addEventListener("click", (e) => { e.preventDefault(); $("app-main").focus(); });
  showRoute(routeFromHash(), false);
  resumeActivePolls();

  // Periodic refresh of whatever is on screen (paused while the tab is hidden).
  setInterval(() => {
    if (document.hidden) return;
    if (currentRoute === "overview") { updateStats(); loadRecentEntries(); loadServices(); }
    if (currentRoute === "settings") loadDbInfo();
    if (currentRoute === "meetings") loadMeetingStatus();
    checkOllamaStatus();
  }, 30000);
});
