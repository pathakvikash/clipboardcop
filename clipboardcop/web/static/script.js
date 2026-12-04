const POLL_INTERVAL = 2000;
const activePolls = new Map();
let currentEntryId = null;
let daemonRunning = false;
let processingPoll = null; // interval id while a manual recording transcribes

document.addEventListener("DOMContentLoaded", function () {
  setupTabNavigation();
  setupEventListeners();
  setupDatePickers();
  loadInitialData();
  resumeActivePolls();
});

async function withLoading(buttonId, fn) {
  const btn = document.getElementById(buttonId);
  if (!btn || btn.disabled) return;
  const originalText = btn.textContent;
  const loadingText = btn.getAttribute("data-loading-text") || "Loading...";
  btn.disabled = true;
  btn.textContent = loadingText;
  btn.classList.add("loading");
  try {
    await fn();
  } finally {
    btn.disabled = false;
    btn.textContent = originalText;
    btn.classList.remove("loading");
  }
}

function savePollState() {
  const state = {};
  for (const [sessionId, info] of activePolls) {
    state[sessionId] = {
      resultDivId: info.resultDivId,
      type: info.type,
      initialData: info.initialData,
      startTime: info.startTime,
    };
  }
  sessionStorage.setItem("ai_polls", JSON.stringify(state));
}

function resumeActivePolls() {
  try {
    const stored = JSON.parse(sessionStorage.getItem("ai_polls") || "{}");
    for (const [sessionId, info] of Object.entries(stored)) {
      pollStatus(sessionId, info.resultDivId, info.type, info.initialData);
    }
  } catch (e) {
    sessionStorage.removeItem("ai_polls");
  }
}

async function pollStatus(sessionId, resultDivId, type, initialData) {
  if (activePolls.has(sessionId)) return;
  const resultDiv = document.getElementById(resultDivId);
  if (!resultDiv) return;

  const pollInfo = {
    resultDivId,
    type,
    initialData,
    startTime: initialData?.startTime || Date.now(),
    intervalId: null,
  };
  activePolls.set(sessionId, pollInfo);
  savePollState();

  const check = async () => {
    try {
      const resp = await fetch(`/api/summary/status/${sessionId}`);
      if (!resp.ok) {
        if (resp.status === 404) { stopPolling(sessionId, false); return; }
        return;
      }
      const data = await resp.json();
      if (data.status === "completed") {
        stopPolling(sessionId, true);
        renderAiResult(resultDivId, type, initialData, data.result);
      } else if (data.status === "error") {
        stopPolling(sessionId, false);
        showAiError(resultDiv, data.error || "AI analysis failed");
      }
    } catch (e) {}
  };

  pollInfo.intervalId = setInterval(check, POLL_INTERVAL);
  check();
}

function stopPolling(sessionId, completed) {
  const info = activePolls.get(sessionId);
  if (!info) return;
  if (info.intervalId) clearInterval(info.intervalId);
  activePolls.delete(sessionId);
  if (completed) savePollState();
  else {
    const state = JSON.parse(sessionStorage.getItem("ai_polls") || "{}");
    delete state[sessionId];
    sessionStorage.setItem("ai_polls", JSON.stringify(state));
  }
}

function formatAiText(text) {
  if (!text) return "No AI analysis available.";
  const lines = text.split("\n").filter(Boolean);
  return lines.map((l) => `<p>${escapeHtml(l)}</p>`).join("");
}

function renderAiResult(resultDivId, type, initialData, result) {
  const resultDiv = document.getElementById(resultDivId);
  if (!resultDiv) return;

  const dashMap = {
    "daily-result": "dashboard-daily-result",
    "weekly-result": "dashboard-weekly-result",
    "analysis-result": "dashboard-analysis-result",
  };
  const dashId = dashMap[resultDivId];
  const dashDiv = dashId ? document.getElementById(dashId) : null;

  const render = (div) => {
    if (!div) return;
    if (type === "daily_summary" || type === "weekly_summary") {
      div.className = "summary-result success";
      div.style.display = "block";
      const isDaily = type === "daily_summary";
      const title = isDaily
        ? `Daily Summary - ${initialData.date}`
        : `Weekly Summary - ${initialData.start_date} to ${initialData.end_date}`;
      div.innerHTML = `
        <div class="summary-header"><strong>${title}</strong> <span class="summary-meta">${initialData.entry_count} entries, ${initialData.total_size_kb.toFixed(1)} KB</span></div>
        <div class="summary-stats">
          <span class="summary-stat">📝 ${initialData.text_entries} text</span>
          <span class="summary-stat">🖼 ${initialData.image_entries} images</span>
        </div>
        <div class="summary-ai-content">${formatAiText(result)}</div>
      `;
    } else if (type === "analyze") {
      div.className = "summary-result success";
      div.style.display = "block";
      div.innerHTML = `
        <div class="summary-header"><strong>Analysis of Last ${initialData.entries_analyzed} Entries</strong></div>
        <div class="summary-ai-content">${formatAiText(result)}</div>
      `;
    } else if (type === "explain") {
      div.className = "summary-result success";
      div.style.display = "block";
      div.innerHTML = `
        <div class="summary-header"><strong>Explanation</strong></div>
        <div class="summary-ai-content">${formatAiText(result)}</div>
      `;
    } else if (type === "summarize") {
      div.className = "summary-result success";
      div.style.display = "block";
      const ctx = initialData && initialData.context_title
        ? `<span class="summary-meta">${escapeHtml(initialData.context_title)}</span>` : "";
      div.innerHTML = `
        <div class="summary-header"><strong>Summary</strong> ${ctx}</div>
        <div class="summary-ai-content">${formatAiText(result)}</div>
      `;
    }
  };

  render(resultDiv);
  if (dashDiv) render(dashDiv);
}

function showAiError(resultDiv, errorMsg) {
  if (!resultDiv) return;
  resultDiv.className = "summary-result error";
  resultDiv.innerHTML = `<p>${escapeHtml(errorMsg)}</p>`;
}

function showGenerating(resultDivId, message) {
  const div = document.getElementById(resultDivId);
  if (!div) return;
  div.className = "summary-result loading";
  div.style.display = "block";
  div.innerHTML = `${escapeHtml(message)} <span class="spinner"></span>`;
}

function showOllamaUnavailable(resultDivId) {
  const resultDiv = document.getElementById(resultDivId);
  if (!resultDiv) return;
  resultDiv.className = "summary-result success";
  resultDiv.style.display = "block";
  resultDiv.innerHTML = '<p style="color: var(--text-secondary);">Ollama not available — install and run Ollama to get AI insights</p>';
}

async function refreshModelsDropdown(selectModel) {
  const select = document.getElementById("ollama-model");
  select.innerHTML = '<option value="">Loading models...</option>';
  try {
    const response = await fetch("/api/ollama/status");
    const data = await response.json();
    if (data.models && data.models.length > 0) {
      select.innerHTML = data.models
        .map((m) => `<option value="${m}" ${m === selectModel ? "selected" : ""}>${m}</option>`)
        .join("");
    } else {
      select.innerHTML = '<option value="">No models found — run ollama pull &lt;model&gt;</option>';
    }
  } catch (e) {
    select.innerHTML = '<option value="">Could not connect to Ollama</option>';
  }
}

function setupTabNavigation() {
  const navItems = document.querySelectorAll(".nav-item");
  const tabContents = document.querySelectorAll(".tab-content");

  navItems.forEach((item) => {
    item.addEventListener("click", function () {
      const tabName = this.getAttribute("data-tab");
      switchToTab(tabName);
    });
  });
}

function switchToTab(tabName) {
  document.querySelectorAll(".nav-item").forEach((btn) => btn.classList.remove("active"));
  document.querySelectorAll(".tab-content").forEach((content) => content.classList.remove("active"));
  const nav = document.querySelector(`.nav-item[data-tab="${tabName}"]`);
  if (nav) nav.classList.add("active");
  const target = document.getElementById(tabName);
  if (target) target.classList.add("active");

  if (tabName === "settings") { loadOllamaConfig(); loadDbInfo(); }
  if (tabName === "entries") { loadEntries(); }
  if (tabName === "commands") { loadCommands(); checkCommandHookStatus(); }
  if (tabName === "meetings") { loadMeetingsTab(); }
  if (tabName === "chat") { loadChatTab(); }
  if (tabName === "summaries") { loadSummarizeConnectors(); }
}

function setupEventListeners() {
  document.getElementById("start-daemon").addEventListener("click", startDaemon);
  document.getElementById("stop-daemon").addEventListener("click", stopDaemon);
  document.getElementById("refresh-status").addEventListener("click", updateDaemonStatus);

  document.getElementById("load-entries-btn").addEventListener("click", loadEntries);
  document.getElementById("entry-search-btn").addEventListener("click", searchEntries);
  document.getElementById("entry-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") searchEntries(); });
  document.getElementById("delete-text-btn").addEventListener("click", () => deleteByType("text"));
  document.getElementById("delete-image-btn").addEventListener("click", () => deleteByType("image"));
  document.getElementById("delete-all-btn").addEventListener("click", deleteAll);
  document.getElementById("settings-delete-text-btn").addEventListener("click", () => deleteByType("text"));
  document.getElementById("settings-delete-image-btn").addEventListener("click", () => deleteByType("image"));
  document.getElementById("settings-delete-all-btn").addEventListener("click", deleteAll);

  document.getElementById("analyze-btn").addEventListener("click", () => withLoading("analyze-btn", analyzeLastEntries));
  document.getElementById("daily-summary-btn").addEventListener("click", () => {
    withLoading("daily-summary-btn", async () => {
      const today = new Date().toISOString().split("T")[0];
      await getDailySummary(today);
    });
  });
  document.getElementById("weekly-summary-btn").addEventListener("click", () => {
    withLoading("weekly-summary-btn", async () => {
      const today = new Date().toISOString().split("T")[0];
      await getWeeklySummary(today);
    });
  });

  document.getElementById("get-daily-btn").addEventListener("click", () => {
    withLoading("get-daily-btn", async () => {
      const date = document.getElementById("daily-date").value;
      if (date) await getDailySummary(date);
    });
  });
  document.getElementById("get-weekly-btn").addEventListener("click", () => {
    withLoading("get-weekly-btn", async () => {
      const date = document.getElementById("weekly-date").value;
      const days = document.getElementById("weekly-days").value;
      if (date) await getWeeklySummary(date, days);
    });
  });
  document.getElementById("analyze-custom-btn").addEventListener("click", () => {
    withLoading("analyze-custom-btn", async () => {
      const limit = document.getElementById("analyze-limit").value;
      await analyzeEntries(limit);
    });
  });

  document.getElementById("save-ollama-settings").addEventListener("click", saveOllamaSettings);
  document.getElementById("refresh-models").addEventListener("click", () => refreshModelsDropdown());

  document.querySelectorAll(".close").forEach((el) => el.addEventListener("click", closeModal));
  window.addEventListener("click", function (event) {
    if (event.target === document.getElementById("entry-modal")) closeModal();
  });

  document.getElementById("modal-delete-btn").addEventListener("click", modalDeleteEntry);
  document.getElementById("limit-input").addEventListener("keydown", (e) => { if (e.key === "Enter") loadEntries(); });
  document.getElementById("type-filter").addEventListener("change", loadEntries);
  document.getElementById("pinned-filter").addEventListener("change", loadEntries);
  document.getElementById("sort-filter").addEventListener("change", loadEntries);

  // Commands tab
  document.getElementById("load-commands-btn").addEventListener("click", loadCommands);
  document.getElementById("cmd-search-btn").addEventListener("click", searchCommands);
  document.getElementById("cmd-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") searchCommands(); });
  document.getElementById("cmd-sort").addEventListener("change", loadCommands);
  document.getElementById("cmd-pinned-filter").addEventListener("change", loadCommands);
  document.getElementById("cmd-limit").addEventListener("keydown", (e) => { if (e.key === "Enter") loadCommands(); });
  document.getElementById("delete-all-commands-btn").addEventListener("click", deleteAllCommands);

  // Meetings tab
  document.getElementById("meeting-refresh-btn").addEventListener("click", loadMeetingsTab);
  document.getElementById("meeting-transcripts-refresh").addEventListener("click", loadTranscripts);
  document.getElementById("meeting-daemon-start").addEventListener("click", meetingStartDaemon);
  document.getElementById("meeting-daemon-stop").addEventListener("click", meetingStopDaemon);
  document.getElementById("meeting-engine-select").addEventListener("change", (e) => setMeetingEngine(e.target.value));
  document.getElementById("meeting-debug-toggle").addEventListener("change", (e) => setMeetingDebug(e.target.checked));
  document.getElementById("meeting-model-select").addEventListener("change", (e) => setMeetingModel(e.target.value));
  document.getElementById("meeting-model-download-btn").addEventListener("click", downloadMeetingModel);
  document.getElementById("meeting-model-delete-btn").addEventListener("click", deleteMeetingModel);
  document.getElementById("meeting-record-start").addEventListener("click", startRecording);
  document.getElementById("meeting-record-stop").addEventListener("click", stopRecording);
  document.getElementById("meeting-probe-btn").addEventListener("click", probeSystemAudio);
  document.getElementById("meeting-open-perm-btn").addEventListener("click", openPermissionSettings);

  // Chat tab
  document.getElementById("chat-connector").addEventListener("change", (e) => onChatConnectorChange(e.target.value));
  document.getElementById("chat-send").addEventListener("click", sendChat);
  document.getElementById("chat-clear").addEventListener("click", clearChat);
  document.getElementById("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChat(); }
  });

  // AI Summaries — connector-based summarize
  document.getElementById("summarize-connector").addEventListener("change", (e) => onSummarizeConnectorChange(e.target.value));
  document.getElementById("summarize-btn").addEventListener("click", runSummarize);
}

function setupDatePickers() {
  const today = new Date().toISOString().split("T")[0];
  document.getElementById("daily-date").value = today;
  document.getElementById("weekly-date").value = today;
}

function loadInitialData() {
  updateDaemonStatus();
  updateStats();
  checkOllamaStatus();
  loadEntries();
  loadRecentEntries();
  loadOllamaConfig();
  loadDbInfo();
  loadServices();
}

// --- Daemon ---

async function updateDaemonStatus() {
  try {
    const response = await fetch("/api/daemon/status");
    const data = await response.json();
    const statusBox = document.getElementById("daemon-status");
    daemonRunning = data.running;
    if (data.running) {
      const r = data.resources || {};
      const cpu = r.cpu_percent != null ? r.cpu_percent.toFixed(1) : "?";
      const mem = r.mem_percent != null ? r.mem_percent.toFixed(1) : "?";
      const rss = r.rss_mb != null ? r.rss_mb.toFixed(1) : "?";
      const pidDisplay = data.pid != null ? `(PID: ${data.pid})` : "";
      statusBox.className = "status-box running";
      statusBox.innerHTML = `
        ● Daemon is running <span style="opacity:0.6;font-size:0.85em;">${pidDisplay}</span>
        <span class="daemon-resources">
          <span class="res-item" title="CPU usage">🔄 ${cpu}%</span>
          <span class="res-item" title="Memory usage">💾 ${mem}% (${rss} MB)</span>
        </span>
      `;
    } else {
      statusBox.className = "status-box stopped";
      statusBox.innerHTML = "○ Daemon is not running";
    }
    loadServices();
  } catch (error) {
    console.error("Error checking daemon status:", error);
  }
}

async function startDaemon() {
  try {
    const response = await fetch("/api/daemon/start", { method: "POST" });
    const data = await response.json();
    if (data.success) {
      if (data.already_running) {
        showNotification(`Already running (PID: ${data.pid})`, "info");
      } else {
        showNotification(`Daemon started (PID: ${data.pid})`, "success");
      }
      updateDaemonStatus();
    } else {
      showNotification(data.error || "Failed to start daemon", "error");
    }
  } catch (error) {
    showNotification("Error starting daemon", "error");
  }
}

async function stopDaemon() {
  try {
    const response = await fetch("/api/daemon/stop", { method: "POST" });
    const data = await response.json();
    if (data.success) {
      if (data.already_stopped) {
        showNotification("Daemon is not running", "info");
      } else {
        showNotification(`Daemon stopped (PID: ${data.pid})`, "success");
      }
      updateDaemonStatus();
    } else {
      showNotification(data.error || "Failed to stop daemon", "error");
    }
  } catch (error) {
    showNotification("Error stopping daemon", "error");
  }
}

// --- Stats ---

async function updateStats() {
  try {
    const response = await fetch("/api/stats");
    const data = await response.json();
    document.getElementById("stat-total").textContent = data.total_entries || 0;
    document.getElementById("stat-text").textContent = data.text_entries || 0;
    document.getElementById("stat-image").textContent = data.image_entries || 0;
    document.getElementById("stat-size").textContent = (data.total_size_mb || 0).toFixed(2) + " MB";
  } catch (error) {
    console.error("Error loading statistics:", error);
  }
}

// --- Entries ---

function renderEntryItem(entry) {
  const content = entry.content || entry.preview || "";
  const imageUrl = entry.image_url || (entry.image_path ? `/api/images/${entry.image_path}` : "");
  const size = entry.size_kb ? entry.size_kb.toFixed(1) + " KB" : "";
  const ts = entry.timestamp ? new Date(entry.timestamp).toLocaleString() : "";
  const pinIcon = entry.pinned ? "📌" : "📍";
  const pinTitle = entry.pinned ? "Unpin" : "Pin to top";
  const previewHtml = entry.type === "text"
    ? `<div class="entry-preview">${escapeHtml((entry.preview || content || "").substring(0, 200))}</div>`
    : (imageUrl ? `<div class="entry-image-preview"><img src="${imageUrl}" /></div>` : `<div class="entry-preview">Image: ${escapeHtml(entry.image_path || "")}</div>`);
  return `
    <div class="entry-item ${entry.type}${entry.pinned ? ' pinned' : ''}">
      <div class="entry-header">
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="entry-type-badge ${entry.type}">${escapeHtml(entry.type)}</span>
          ${entry.pinned ? '<span class="pinned-badge">📌 Pinned</span>' : ''}
          <span class="entry-timestamp">${escapeHtml(ts)}</span>
        </div>
        <span class="entry-size-badge">${size}</span>
      </div>
      ${previewHtml}
      <div class="entry-actions">
        <button class="btn btn-sm btn-ghost entry-view-btn" data-id="${entry.id}">View</button>
        <button class="btn btn-sm entry-pin-btn" data-id="${entry.id}" title="${pinTitle}" style="font-size:0.85em;padding:4px 8px;background:transparent;border:1px solid var(--border);border-radius:var(--radius-sm);cursor:pointer;">${pinIcon}</button>
        <button class="btn btn-sm btn-danger entry-delete-btn" data-id="${entry.id}">Delete</button>
      </div>
    </div>
  `;
}

function renderEntriesWithSections(entries) {
  const pinned = entries.filter(e => e.pinned);
  const unpinned = entries.filter(e => !e.pinned);
  let html = "";
  if (pinned.length > 0) {
    html += '<div class="entries-section-header">📌 Pinned</div>';
    html += pinned.map(renderEntryItem).join("");
  }
  if (unpinned.length > 0) {
    if (pinned.length > 0) {
      html += '<div class="entries-section-divider"></div>';
      html += '<div class="entries-section-header">📋 All Entries</div>';
    }
    html += unpinned.map(renderEntryItem).join("");
  }
  return html;
}

async function loadEntries() {
  const entriesList = document.getElementById("entries-list");
  const countEl = document.getElementById("entry-count");
  try {
    const limit = document.getElementById("limit-input").value || 50;
    const type = document.getElementById("type-filter").value || "";
    const pinned = document.getElementById("pinned-filter").value || "all";
    const sort = document.getElementById("sort-filter").value || "date";
    let url = `/api/entries?limit=${limit}&pinned=${pinned}&sort=${sort}`;
    if (type) url += `&type=${type}`;

    const response = await fetch(url);
    const data = await response.json();

    if (!data.entries || data.entries.length === 0) {
      entriesList.innerHTML = '<div class="empty-state"><div class="empty-icon">📄</div><p>No entries found</p></div>';
      if (countEl) countEl.textContent = "";
      return;
    }

    if (countEl) countEl.textContent = `${data.entries.length} entries shown`;
    entriesList.innerHTML = renderEntriesWithSections(data.entries);
  } catch (error) {
    entriesList.innerHTML = '<div class="empty-state"><div class="empty-icon">⚠️</div><p>Error loading entries</p></div>';
  }
}

async function searchEntries() {
  const query = document.getElementById("entry-search-input").value.trim();
  const entriesList = document.getElementById("entries-list");
  const countEl = document.getElementById("entry-count");
  if (!query) { loadEntries(); return; }
  try {
    const limit = document.getElementById("limit-input").value || 50;
    const type = document.getElementById("type-filter").value || "";
    const pinned = document.getElementById("pinned-filter").value || "all";
    const sort = document.getElementById("sort-filter").value || "date";
    let url = `/api/entries/search?q=${encodeURIComponent(query)}&limit=${limit}&pinned=${pinned}&sort=${sort}`;
    if (type) url += `&type=${type}`;

    const response = await fetch(url);
    const data = await response.json();

    if (!data.entries || data.entries.length === 0) {
      entriesList.innerHTML = `<div class="empty-state"><div class="empty-icon">🔍</div><p>No entries matching "${escapeHtml(query)}"</p></div>`;
      if (countEl) countEl.textContent = "";
      return;
    }

    if (countEl) countEl.textContent = `${data.entries.length} results for "${escapeHtml(query)}"`;

    entriesList.innerHTML = renderEntriesWithSections(data.entries);
  } catch (e) {
    entriesList.innerHTML = '<div class="empty-state"><div class="empty-icon">⚠️</div><p>Error searching entries</p></div>';
  }
}

// Event delegation for entry actions
document.addEventListener("click", function (e) {
  const viewBtn = e.target.closest(".entry-view-btn");
  if (viewBtn) {
    const id = parseInt(viewBtn.dataset.id);
    viewEntryById(id);
    return;
  }
  const deleteBtn = e.target.closest(".entry-delete-btn");
  if (deleteBtn) {
    const id = parseInt(deleteBtn.dataset.id);
    deleteEntry(id);
    return;
  }
  const pinBtn = e.target.closest(".entry-pin-btn");
  if (pinBtn) {
    const id = parseInt(pinBtn.dataset.id);
    togglePin(id);
    return;
  }
});

async function viewEntryById(id) {
  const modal = document.getElementById("entry-modal");
  const title = document.getElementById("modal-title");
  const contentPre = document.getElementById("modal-content-text");

  title.textContent = `Entry #${id} — Loading...`;
  contentPre.textContent = "Loading...";
  modal.classList.add("show");
  currentEntryId = id;
  // Restore the delete button (the transcript viewer hides it).
  const delBtn = document.getElementById("modal-delete-btn");
  if (delBtn) delBtn.style.display = "";

  try {
    const resp = await fetch(`/api/entries/${id}`);
    if (!resp.ok) throw new Error("Not found");
    const data = await resp.json();
    title.textContent = `Entry #${id} (${data.type.toUpperCase()})`;
    if (data.type === "image" && data.image_url) {
      contentPre.style.display = "none";
      let container = document.getElementById("modal-image-container");
      if (!container) {
        container = document.createElement("div");
        container.id = "modal-image-container";
        container.className = "modal-image-container";
        contentPre.parentNode.insertBefore(container, contentPre);
      }
      container.innerHTML = `<img src="${data.image_url}" alt="Clipboard image" />`;
      container.style.display = "";
    } else {
      const container = document.getElementById("modal-image-container");
      if (container) container.style.display = "none";
      contentPre.style.display = "";
      contentPre.textContent = data.content || data.preview || "(empty)";
    }
  } catch (e) {
    title.textContent = `Entry #${id}`;
    contentPre.textContent = "Could not load entry content.";
  }
}

async function deleteEntry(entryId) {
  if (!confirm("Delete this entry?")) return;
  try {
    const response = await fetch(`/api/entries/${entryId}`, { method: "DELETE" });
    const data = await response.json();
    if (data.success) {
      showNotification("Entry deleted", "success");
      loadEntries();
      updateStats();
    } else {
      showNotification("Failed to delete entry", "error");
    }
  } catch (error) {
    showNotification("Error deleting entry", "error");
  }
}

async function togglePin(entryId) {
  try {
    const response = await fetch(`/api/entries/${entryId}/pin`, { method: "POST" });
    const data = await response.json();
    if (data.success) {
      showNotification(data.pinned ? "Pinned to top" : "Unpinned", "success");
      loadEntries();
      loadRecentEntries();
    } else {
      showNotification("Failed to toggle pin", "error");
    }
  } catch (error) {
    showNotification("Error toggling pin", "error");
  }
}

async function deleteByType(type) {
  if (!confirm(`Delete all ${type} entries? This cannot be undone!`)) return;
  try {
    const response = await fetch(`/api/entries/by-type/${type}`, { method: "DELETE" });
    const data = await response.json();
    if (data.success) {
      showNotification(`Deleted ${data.deleted} ${type} entries`, "success");
      loadEntries();
      updateStats();
    } else {
      showNotification("Failed to delete entries", "error");
    }
  } catch (error) {
    showNotification("Error deleting entries", "error");
  }
}

async function deleteAll() {
  if (!confirm("Delete ALL entries? This cannot be undone!")) return;
  if (!confirm("Are you really sure? This will remove all clipboard history.")) return;
  try {
    const response = await fetch("/api/entries/clear-all", { method: "DELETE" });
    const data = await response.json();
    if (data.success) {
      showNotification(`Deleted all ${data.deleted} entries`, "success");
      loadEntries();
      loadRecentEntries();
      updateStats();
    } else {
      showNotification("Failed to clear entries", "error");
    }
  } catch (error) {
    showNotification("Error clearing entries", "error");
  }
}

async function loadRecentEntries() {
  const container = document.getElementById("dashboard-recent-entries");
  if (!container) return;
  try {
    const resp = await fetch("/api/entries?limit=5");
    const data = await resp.json();
    if (!data.entries || data.entries.length === 0) {
      container.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:16px;">No entries yet — copy something to get started</div>';
      return;
    }
    container.innerHTML = data.entries.map((e) => {
      const ts = e.timestamp ? new Date(e.timestamp).toLocaleString() : "";
      const imageUrl = e.image_url || (e.image_path ? `/api/images/${e.image_path}` : "");
      const preview = e.type === "text"
        ? escapeHtml((e.preview || "").substring(0, 120))
        : (imageUrl ? `<img src="${imageUrl}" style="max-height:40px;max-width:100%;border-radius:4px;vertical-align:middle;" />` : `[Image]`);
      const pinIcon = e.pinned ? "📌" : "📍";
      return `<div class="entry-item ${e.type}${e.pinned ? ' pinned' : ''}" style="padding:10px 12px;margin-bottom:0;border-radius:0;border-left-width:2px;border-bottom:0;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div style="display:flex;align-items:center;gap:6px;min-width:0;">
            <span class="entry-type-badge ${e.type}" style="font-size:0.65em;">${e.type}</span>
            ${e.pinned ? '<span class="pinned-badge" style="font-size:0.85em;">📌 Pinned</span>' : ''}
            <span style="font-size:0.78em;color:var(--text-muted);white-space:nowrap;">${escapeHtml(ts)}</span>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0;">
            <button class="btn btn-sm entry-pin-btn" data-id="${e.id}" style="font-size:0.75em;padding:2px 6px;background:transparent;border:1px solid var(--border);border-radius:var(--radius-sm);cursor:pointer;">${pinIcon}</button>
            <button class="btn btn-sm btn-ghost entry-view-btn" data-id="${e.id}" style="padding:3px 8px;font-size:0.75em;">View</button>
            <button class="btn btn-sm btn-danger entry-delete-btn" data-id="${e.id}" style="padding:3px 8px;font-size:0.75em;">Del</button>
          </div>
        </div>
        <div style="font-size:0.78em;color:var(--text-secondary);margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${preview}</div>
      </div>`;
      return `<div class="entry-item ${e.type}${e.pinned ? ' pinned' : ''}" style="padding:10px 12px;margin-bottom:0;border-radius:0;border-left-width:2px;border-bottom:0;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div style="display:flex;align-items:center;gap:6px;min-width:0;">
            <span class="entry-type-badge ${e.type}" style="font-size:0.65em;">${e.type}</span>
            ${e.pinned ? '<span class="pinned-badge" style="font-size:0.85em;">📌 Pinned</span>' : ''}
            <span style="font-size:0.78em;color:var(--text-muted);white-space:nowrap;">${escapeHtml(ts)}</span>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0;">
            <button class="btn btn-sm entry-pin-btn" data-id="${e.id}" style="font-size:0.75em;padding:2px 6px;background:transparent;border:1px solid var(--border);border-radius:var(--radius-sm);cursor:pointer;">${pinIcon}</button>
            <button class="btn btn-sm btn-ghost entry-view-btn" data-id="${e.id}" style="padding:3px 8px;font-size:0.75em;">View</button>
            <button class="btn btn-sm btn-danger entry-delete-btn" data-id="${e.id}" style="padding:3px 8px;font-size:0.75em;">Del</button>
          </div>
        </div>
        <div style="font-size:0.78em;color:var(--text-secondary);margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${preview}</div>
      </div>`;
    }).join("");
  } catch (e) {
    container.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:16px;">Error loading entries</div>';
  }
}

// --- Commands ---

async function checkCommandHookStatus() {
  const badge = document.getElementById("commands-status-badge");
  if (!badge) return;
  try {
    const resp = await fetch("/api/commands/stats");
    const data = await resp.json();
    if (data.total_unique_commands !== undefined) {
      badge.className = "badge badge-success";
      badge.innerHTML = `✓ ${data.total_runs || 0} runs, ${data.total_unique_commands || 0} unique`;
    } else {
      badge.className = "badge badge-warning";
      badge.textContent = "Hook not capturing";
    }
  } catch (e) {
    badge.className = "badge badge-error";
    badge.textContent = "Daemon not running";
  }
}

function renderCommandItem(cmd) {
  const exitIcon = cmd.exit_code === 0 ? "✓" : `✗(${cmd.exit_code || "?"})`;
  const exitClass = cmd.exit_code === 0 ? "exit-success" : "exit-fail";
  const lastRun = cmd.last_run ? new Date(cmd.last_run).toLocaleString() : "";
  const pinIcon = cmd.pinned ? "📌" : "📍";
  const pinTitle = cmd.pinned ? "Unpin" : "Pin to top";
  return `
    <div class="entry-item command${cmd.pinned ? ' pinned' : ''}">
      <div class="entry-header">
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="entry-type-badge command">cmd</span>
          ${cmd.pinned ? '<span class="pinned-badge">📌 Pinned</span>' : ''}
          <span class="entry-timestamp" title="Last run">${escapeHtml(lastRun)}</span>
          <span class="cmd-exit-badge ${exitClass}">${exitIcon}</span>
        </div>
        <div style="display:flex;align-items:center;gap:12px;">
          <span class="cmd-run-count" title="Times run">×${cmd.run_count}</span>
          <button class="btn btn-sm cmd-pin-btn" data-id="${cmd.id}" title="${pinTitle}" style="font-size:0.85em;padding:4px 8px;background:transparent;border:1px solid var(--border);border-radius:var(--radius-sm);cursor:pointer;">${pinIcon}</button>
          <button class="btn btn-sm btn-danger cmd-delete-btn" data-id="${cmd.id}">Delete</button>
        </div>
      </div>
      <div class="cmd-text"><code>${escapeHtml(cmd.command)}</code></div>
      ${cmd.working_dir ? `<div class="cmd-cwd" title="Working directory">${escapeHtml(cmd.working_dir)}</div>` : ""}
    </div>
  `;
}

function renderCommandsWithSections(entries) {
  const pinned = entries.filter(e => e.pinned);
  const unpinned = entries.filter(e => !e.pinned);
  let html = "";
  if (pinned.length > 0) {
    html += '<div class="entries-section-header">📌 Pinned</div>';
    html += pinned.map(renderCommandItem).join("");
  }
  if (unpinned.length > 0) {
    if (pinned.length > 0) {
      html += '<div class="entries-section-divider"></div>';
      html += '<div class="entries-section-header">⌨️ All Commands</div>';
    }
    html += unpinned.map(renderCommandItem).join("");
  }
  return html;
}

async function loadCommands() {
  const list = document.getElementById("commands-list");
  if (!list) return;
  try {
    const limit = document.getElementById("cmd-limit").value || 50;
    const sort = document.getElementById("cmd-sort").value || "last_run";
    const pinned = document.getElementById("cmd-pinned-filter").value || "all";
    const resp = await fetch(`/api/commands?limit=${limit}&sort=${sort}&pinned=${pinned}`);
    const data = await resp.json();

    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = '<div class="empty-state"><div class="empty-icon">⌨️</div><p>No commands captured yet. Install the shell hook: <code>clipboardcop shell install</code></p></div>';
      return;
    }

    list.innerHTML = renderCommandsWithSections(data.entries);
  } catch (e) {
    list.innerHTML = '<div class="empty-state"><div class="empty-icon">⚠️</div><p>Error loading commands</p></div>';
  }
}

async function searchCommands() {
  const query = document.getElementById("cmd-search-input").value.trim();
  if (!query) { loadCommands(); return; }
  const list = document.getElementById("commands-list");
  if (!list) return;
  try {
    const limit = document.getElementById("cmd-limit").value || 50;
    const pinned = document.getElementById("cmd-pinned-filter").value || "all";
    const sort = document.getElementById("cmd-sort").value || "last_run";
    const resp = await fetch(`/api/commands/search?q=${encodeURIComponent(query)}&limit=${limit}&pinned=${pinned}&sort=${sort}`);
    const data = await resp.json();

    if (!data.entries || data.entries.length === 0) {
      list.innerHTML = `<div class="empty-state"><div class="empty-icon">🔍</div><p>No commands matching "${escapeHtml(query)}"</p></div>`;
      return;
    }

    list.innerHTML = renderCommandsWithSections(data.entries);
  } catch (e) {
    list.innerHTML = '<div class="empty-state"><div class="empty-icon">⚠️</div><p>Error searching commands</p></div>';
  }
}

async function deleteAllCommands() {
  if (!confirm("Delete ALL captured commands? This cannot be undone!")) return;
  if (!confirm("Are you really sure?")) return;
  try {
    const resp = await fetch("/api/commands/clear-all", { method: "DELETE" });
    const data = await resp.json();
    if (data.success) {
      showNotification(`Deleted all ${data.deleted} commands`, "success");
      loadCommands();
      checkCommandHookStatus();
    } else {
      showNotification("Failed to delete commands", "error");
    }
  } catch (e) {
    showNotification("Error deleting commands", "error");
  }
}

// Event delegation for command delete and pin buttons
document.addEventListener("click", function (e) {
  const delBtn = e.target.closest(".cmd-delete-btn");
  if (delBtn) {
    const id = parseInt(delBtn.dataset.id);
    deleteCommandById(id);
  }
  const pinBtn = e.target.closest(".cmd-pin-btn");
  if (pinBtn) {
    const id = parseInt(pinBtn.dataset.id);
    togglePinCommand(id);
  }
});

async function deleteCommandById(id) {
  if (!confirm("Delete this command entry?")) return;
  try {
    const resp = await fetch(`/api/commands/${id}`, { method: "DELETE" });
    const data = await resp.json();
    if (data.success) {
      showNotification("Command deleted", "success");
      loadCommands();
      checkCommandHookStatus();
    } else {
      showNotification("Failed to delete command", "error");
    }
  } catch (e) {
    showNotification("Error deleting command", "error");
  }
}

async function togglePinCommand(cmdId) {
  try {
    const response = await fetch(`/api/commands/${cmdId}/pin`, { method: "POST" });
    const data = await response.json();
    if (data.success) {
      showNotification(data.pinned ? "Pinned to top" : "Unpinned", "success");
      loadCommands();
    } else {
      showNotification("Failed to toggle pin", "error");
    }
  } catch (error) {
    showNotification("Error toggling pin", "error");
  }
}

// --- AI / Ollama ---

async function checkOllamaStatus() {
  try {
    const response = await fetch("/api/ollama/status");
    const data = await response.json();
    const badge = document.getElementById("ollama-status");
    if (data.available) {
      badge.className = "ollama-badge available";
      badge.innerHTML = `✓ ${escapeHtml(data.model)}`;
    } else {
      badge.className = "ollama-badge unavailable";
      const hint = (data.models && data.models.length > 0) ? ` (available: ${data.models.join(", ")})` : "";
      badge.innerHTML = `✗ Not available${hint}`;
    }
  } catch (error) {
    const badge = document.getElementById("ollama-status");
    badge.className = "ollama-badge unavailable";
    badge.innerHTML = "✗ Connection error";
  }
}

async function loadOllamaConfig() {
  try {
    const response = await fetch("/api/ollama/status");
    const data = await response.json();
    document.getElementById("ollama-url").value = data.url || "http://localhost:11434";
    await refreshModelsDropdown(data.model);
    checkOllamaStatus();
  } catch (e) {
    console.error("Error loading Ollama config:", e);
  }
}

// --- Helpers for dual-tab rendering ---

function showStatsAndGenerating(resultDivId, dashboardDivId, html) {
  const main = document.getElementById(resultDivId);
  const dash = dashboardDivId ? document.getElementById(dashboardDivId) : null;
  if (main) { main.className = "summary-result success"; main.style.display = "block"; main.innerHTML = html; }
  if (dash) { dash.className = "summary-result success"; dash.style.display = "block"; dash.innerHTML = html; }
}

function showBothError(resultDivId, dashboardDivId, msg) {
  const main = document.getElementById(resultDivId);
  const dash = dashboardDivId ? document.getElementById(dashboardDivId) : null;
  if (main) { main.className = "summary-result error"; main.style.display = "block"; main.innerHTML = msg; }
  if (dash) { dash.className = "summary-result error"; dash.style.display = "block"; dash.innerHTML = msg; }
}

// --- Async AI ---

async function getDailySummary(date) {
  const resultDivId = "daily-result";
  const dashDivId = "dashboard-daily-result";
  showGenerating(resultDivId, "Loading daily summary...");
  if (dashDivId && document.getElementById(dashDivId)) {
    document.getElementById(dashDivId).style.display = "none";
  }

  try {
    const response = await fetch(`/api/summary/daily/${date}`);
    const data = await response.json();
    if (!data.ollama_available) { showOllamaUnavailable(resultDivId); return; }

    const html = `
      <div class="summary-header"><strong>Daily Summary — ${escapeHtml(date)}</strong> <span class="summary-meta">${data.entry_count} entries</span></div>
      <div class="summary-stats">
        <span class="summary-stat">📝 ${data.text_entries} text</span>
        <span class="summary-stat">🖼 ${data.image_entries} images</span>
        <span class="summary-stat">📦 ${data.total_size_kb.toFixed(1)} KB</span>
      </div>
      <div class="generating-ai"><span class="spinner"></span> Generating AI insights...</div>
    `;
    showStatsAndGenerating(resultDivId, dashDivId, html);
    if (data.session_id) pollStatus(data.session_id, resultDivId, "daily_summary", data);
  } catch (error) {
    showBothError(resultDivId, dashDivId, "Error loading daily summary");
  }
}

async function getWeeklySummary(date, days = 7) {
  const resultDivId = "weekly-result";
  const dashDivId = "dashboard-weekly-result";
  showGenerating(resultDivId, "Loading weekly summary...");
  if (dashDivId && document.getElementById(dashDivId)) {
    document.getElementById(dashDivId).style.display = "none";
  }

  try {
    const response = await fetch(`/api/summary/weekly/${date}?days=${days}`);
    const data = await response.json();
    if (!data.ollama_available) { showOllamaUnavailable(resultDivId); return; }

    const html = `
      <div class="summary-header"><strong>Weekly Summary — ${escapeHtml(data.start_date)} to ${escapeHtml(data.end_date)}</strong> <span class="summary-meta">${data.entry_count} entries</span></div>
      <div class="summary-stats">
        <span class="summary-stat">📝 ${data.text_entries} text</span>
        <span class="summary-stat">🖼 ${data.image_entries} images</span>
        <span class="summary-stat">📦 ${data.total_size_kb.toFixed(1)} KB</span>
      </div>
      <div class="generating-ai"><span class="spinner"></span> Generating AI insights...</div>
    `;
    showStatsAndGenerating(resultDivId, dashDivId, html);
    if (data.session_id) pollStatus(data.session_id, resultDivId, "weekly_summary", data);
  } catch (error) {
    showBothError(resultDivId, dashDivId, "Error loading weekly summary");
  }
}

async function analyzeLastEntries() { await analyzeEntries(20); }

async function analyzeEntries(limit) {
  const resultDivId = "analysis-result";
  const dashDivId = "dashboard-analysis-result";
  showGenerating(resultDivId, "Analyzing entries...");

  try {
    const response = await fetch("/api/summary/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit: parseInt(limit) }),
    });
    const data = await response.json();
    if (!data.ollama_available) {
      const msg = '<p style="color: var(--text-secondary);">Ollama not available — ensure service is running</p>';
      const main = document.getElementById(resultDivId);
      const dash = document.getElementById(dashDivId);
      if (main) { main.className = "summary-result success"; main.style.display = "block"; main.innerHTML = msg; }
      if (dash) { dash.className = "summary-result success"; dash.style.display = "block"; dash.innerHTML = msg; }
      return;
    }
    if (data.session_id) {
      showGenerating(resultDivId, "Analyzing entries...");
      pollStatus(data.session_id, resultDivId, "analyze", data);
    }
  } catch (error) {
    showBothError(resultDivId, dashDivId, "Error analyzing entries");
  }
}

// --- Settings ---

async function saveOllamaSettings() {
  const url = document.getElementById("ollama-url").value;
  const model = document.getElementById("ollama-model").value;
  const btn = document.getElementById("save-ollama-settings");
  if (!url) { showNotification("Ollama URL is required", "error"); return; }
  if (!model) { showNotification("Please select a model", "error"); return; }

  btn.disabled = true;
  btn.textContent = "Saving...";
  try {
    const response = await fetch("/api/ollama/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, model }),
    });
    const data = await response.json();
    if (data.success) {
      showNotification(`Settings saved — using model: ${data.model}`, "success");
      checkOllamaStatus();
    } else {
      showNotification("Failed to save settings", "error");
    }
  } catch (error) {
    showNotification("Error saving settings", "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save Settings";
  }
}

// --- Modal ---

function closeModal() {
  document.getElementById("entry-modal").classList.remove("show");
  currentEntryId = null;
}

async function modalDeleteEntry() {
  if (!currentEntryId) return;
  if (!confirm("Delete this entry?")) return;
  try {
    const resp = await fetch(`/api/entries/${currentEntryId}`, { method: "DELETE" });
    const data = await resp.json();
    if (data.success) {
      showNotification("Entry deleted", "success");
      closeModal();
      loadEntries();
      updateStats();
    } else {
      showNotification("Failed to delete entry", "error");
    }
  } catch (e) {
    showNotification("Error deleting entry", "error");
  }
}

// --- DB Info ---

async function loadDbInfo() {
  const container = document.getElementById("db-info");
  if (!container) return;
  try {
    const resp = await fetch("/api/db/info");
    const data = await resp.json();
    container.innerHTML = `
      <div class="db-info-row"><span class="db-label">Location</span> <span class="db-value">${escapeHtml(data.path)}</span></div>
      <div class="db-info-row"><span class="db-label">Size</span> <span class="db-value">${data.size_kb.toFixed(1)} KB (${data.size_mb.toFixed(2)} MB)</span></div>
      <div class="db-info-row"><span class="db-label">Status</span> <span class="db-value" style="color:${data.exists ? "var(--success)" : "var(--danger)"};">${data.exists ? "✓ Available" : "✗ Not found"}</span></div>
    `;
  } catch (e) {
    container.innerHTML = '<div class="db-info-row"><span class="db-value">Error loading database info</span></div>';
  }
}

// --- Meetings ---

async function fetchMeetingStatus() {
  const resp = await fetch("/api/meetings/status");
  return await resp.json();
}

async function loadServices() {
  const el = document.getElementById("services-list");
  if (!el) return;
  try {
    const data = await fetchMeetingStatus();
    const dot = (on) => `<span class="svc-dot ${on ? "on" : "off"}"></span>`;
    const rows = (data.subsystems || [])
      .map(
        (s) =>
          `<div class="svc-row">${dot(s.running)}<span class="svc-name">${escapeHtml(s.name)}</span>` +
          `<span class="svc-state">${s.running ? "running" : "stopped"}</span></div>`
      )
      .join("");
    const daemonLine = data.daemon_running
      ? `Daemon running (PID ${data.pid})`
      : "Daemon stopped — start it to run these services";
    el.innerHTML = `<div class="svc-daemon">${escapeHtml(daemonLine)}</div>${rows}`;
  } catch (e) {
    el.innerHTML =
      '<div style="color:var(--text-muted);text-align:center;padding:8px;">Error loading services</div>';
  }
}

async function loadMeetingsTab() {
  await loadMeetingStatus();
  await loadModels();
  await loadTranscripts();
}

async function loadModels() {
  const sel = document.getElementById("meeting-model-select");
  if (!sel) return;
  try {
    const resp = await fetch("/api/meetings/models");
    const data = await resp.json();
    const models = data.models || [];
    sel.innerHTML = models
      .map((m) => `<option value="${m.id}" ${m.id === data.current ? "selected" : ""}>` +
                  `${escapeHtml(m.label)} — ${m.cached ? "✓ downloaded" : "⬇ " + escapeHtml(m.size)}</option>`)
      .join("");
    updateModelHint(models, data.current);
  } catch (e) {
    sel.innerHTML = "<option>Could not load models</option>";
  }
}

function updateModelHint(models, current) {
  const hint = document.getElementById("meeting-model-hint");
  const dlBtn = document.getElementById("meeting-model-download-btn");
  const delBtn = document.getElementById("meeting-model-delete-btn");
  if (!hint) return;
  const m = (models || []).find((x) => x.id === current);
  if (m && !m.cached) {
    hint.textContent = `Not downloaded — ${m.size}`;
    if (dlBtn) { dlBtn.style.display = ""; dlBtn.disabled = false; dlBtn.textContent = "⬇ Download"; }
    if (delBtn) delBtn.style.display = "none";
  } else if (m && m.cached) {
    hint.textContent = "Downloaded ✓";
    if (dlBtn) dlBtn.style.display = "none";
    if (delBtn) { delBtn.style.display = ""; delBtn.disabled = false; }
  } else {
    hint.textContent = "";
    if (dlBtn) dlBtn.style.display = "none";
    if (delBtn) delBtn.style.display = "none";
  }
}

async function downloadMeetingModel() {
  const sel = document.getElementById("meeting-model-select");
  const dlBtn = document.getElementById("meeting-model-download-btn");
  if (!sel || !dlBtn) return;
  const modelId = sel.value;
  if (!modelId) return;
  dlBtn.disabled = true;
  dlBtn.textContent = "⏳ Downloading…";
  try {
    const resp = await fetch("/api/meetings/models/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: modelId }),
    });
    const data = await resp.json();
    if (data.success) {
      showNotification(data.message || "Model downloaded", "success");
    } else {
      showNotification(data.error || "Download failed", "error");
    }
  } catch (e) {
    showNotification("Error downloading model", "error");
  }
  dlBtn.disabled = false;
  dlBtn.textContent = "⬇ Download";
  await loadModels();
}

async function deleteMeetingModel() {
  const sel = document.getElementById("meeting-model-select");
  const delBtn = document.getElementById("meeting-model-delete-btn");
  if (!sel || !delBtn) return;
  const modelId = sel.value;
  if (!modelId) return;
  if (!confirm(`Delete cached model "${modelId}"? You can download it again later.`)) return;
  delBtn.disabled = true;
  delBtn.textContent = "⏳ Deleting…";
  try {
    const resp = await fetch("/api/meetings/models/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: modelId }),
    });
    const data = await resp.json();
    if (data.success) {
      showNotification(data.message || "Model deleted", "success");
    } else {
      showNotification(data.error || "Delete failed", "error");
    }
  } catch (e) {
    showNotification("Error deleting model", "error");
  }
  delBtn.disabled = false;
  delBtn.textContent = "🗑 Delete";
  await loadModels();
}

async function setMeetingModel(model) {
  try {
    const resp = await fetch("/api/meetings/model", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model }),
    });
    const data = await resp.json();
    if (data.success) showNotification(`Model set to ${data.model}`, "success");
    else showNotification(data.error || "Failed to set model", "error");
  } catch (e) {
    showNotification("Error setting model", "error");
  }
  loadModels();
}

async function loadMeetingStatus() {
  const statusEl = document.getElementById("meeting-recording-status");
  const recBtn = document.getElementById("meeting-record-start");
  const stopBtn = document.getElementById("meeting-record-stop");
  const deps = document.getElementById("meeting-deps");
  const micWarn = document.getElementById("meeting-mic-warning");
  try {
    const data = await fetchMeetingStatus();

    const sel = document.getElementById("meeting-engine-select");
    if (sel) sel.value = data.engine === "whisper" ? "whisper" : "none";

    const dbgToggle = document.getElementById("meeting-debug-toggle");
    if (dbgToggle) dbgToggle.checked = !!data.debug;
    const dbgHint = document.getElementById("meeting-debug-hint");
    if (dbgHint) dbgHint.textContent = data.debug ? `Saving to ${data.debug_dir || "debug/"}` : "";

    if (recBtn) recBtn.disabled = !!(data.manual_recording || data.processing || !data.daemon_running);
    if (stopBtn) stopBtn.disabled = !data.manual_recording;

    if (statusEl) {
      if (data.manual_recording) {
        statusEl.className = "badge badge-success";
        statusEl.innerHTML = `🔴 Recording${data.current_meeting ? ": " + escapeHtml(data.current_meeting) : ""}`;
      } else if (data.processing) {
        statusEl.className = "badge badge-warning";
        statusEl.innerHTML = '<span class="spinner"></span> Transcribing…';
      } else if (!data.daemon_running) {
        statusEl.className = "badge badge-error";
        statusEl.textContent = "Daemon stopped";
      } else {
        statusEl.className = "badge badge-info";
        statusEl.textContent = "Idle";
      }
    }

    ensureProcessingPoll(data.processing);

    // Setup readiness
    if (deps) {
      const env = data.environment || {};
      const backends = env.whisper_backends || [];
      const mark = (ok) => (ok ? '<span class="dep-badge ok">✓</span>' : '<span class="dep-badge no">✗</span>');
      deps.innerHTML = `
        <div class="dep-row">${mark(env.sounddevice)}<span>sounddevice (microphone)</span></div>
        <div class="dep-row">${mark(env.audiotee)}<span>AudioTee (far-end / system audio)</span></div>
        <div class="dep-row">${mark(env.numpy)}<span>numpy (audio conversion)</span></div>
        <div class="dep-row">${mark(backends.length > 0)}<span>Whisper backend: ${backends.length ? escapeHtml(backends.join(", ")) : "none installed"}</span></div>
        <div style="margin-top:8px;font-size:0.82em;color:var(--text-secondary);">
          ${env.ready ? "Libraries ready." : "Missing dependencies — see MEETINGS.md."}
        </div>
      `;

      // Show mic permission warning if sounddevice is installed but might lack access
      if (env.sounddevice && micWarn) {
        try {
          const sdOk = await testMicPermission();
          micWarn.style.display = sdOk ? "none" : "block";
        } catch (e) {
          micWarn.style.display = "none";
        }
      } else if (micWarn) {
        micWarn.style.display = "none";
      }
    }
  } catch (e) {
    if (statusEl) {
      statusEl.className = "badge badge-error";
      statusEl.textContent = "Error loading status";
    }
  }
}

async function testMicPermission() {
  try {
    const resp = await fetch("/api/meetings/mic-test");
    return (await resp.json()).available;
  } catch (e) {
    return false;
  }
}

async function meetingStartDaemon() {
  await startDaemon();
  loadMeetingsTab();
  loadServices();
}

async function meetingStopDaemon() {
  await stopDaemon();
  loadMeetingsTab();
  loadServices();
}

async function setMeetingEngine(engine) {
  try {
    const resp = await fetch("/api/meetings/engine", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ engine }),
    });
    const data = await resp.json();
    showNotification(data.success ? `Engine set to ${data.engine}` : (data.error || "Failed to set engine"), data.success ? "success" : "error");
  } catch (e) {
    showNotification("Error setting engine", "error");
  }
  loadMeetingStatus();
}

async function setMeetingDebug(enabled) {
  try {
    const resp = await fetch("/api/meetings/debug", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    const data = await resp.json();
    if (data.success) {
      showNotification(enabled
        ? "Diagnostic mode on — captured audio + raw model output will be saved per meeting"
        : "Diagnostic mode off", "success");
    } else {
      showNotification(data.error || "Failed to set diagnostic mode", "error");
    }
  } catch (e) {
    showNotification("Error setting diagnostic mode", "error");
  }
  loadMeetingStatus();
}

async function probeSystemAudio() {
  const btn = document.getElementById("meeting-probe-btn");
  const out = document.getElementById("meeting-probe-result");
  const permBtn = document.getElementById("meeting-open-perm-btn");
  if (btn) btn.disabled = true;
  if (out) out.innerHTML = '<span class="spinner"></span> Sampling system audio (~3s)…';
  try {
    const resp = await fetch("/api/meetings/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seconds: 3 }),
    });
    const d = await resp.json();
    if (d.error) {
      out.innerHTML = `<span style="color:var(--danger);">✗ ${escapeHtml(d.error)}</span>`;
      return;
    }
    const silent = d.silent || d.peak === 0;
    if (silent) {
      out.innerHTML =
        '<div style="color:var(--danger);">✗ Silent — the far end won\'t be transcribed.</div>' +
        '<div style="color:var(--text-secondary);margin-top:4px;">Grant the system-audio permission below, then quit &amp; reopen your terminal and restart the daemon.</div>';
      if (permBtn) permBtn.style.display = "";
    } else {
      out.innerHTML = `<div style="color:var(--success);">✓ Capturing system audio (peak ${d.peak}).</div>`;
      if (permBtn) permBtn.style.display = "none";
    }
    if (d.note) out.innerHTML += `<div style="color:var(--text-muted);margin-top:4px;">${escapeHtml(d.note)}</div>`;
  } catch (e) {
    out.innerHTML = '<span style="color:var(--danger);">✗ Probe failed.</span>';
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function openPermissionSettings() {
  try {
    const resp = await fetch("/api/meetings/open-permission-settings", { method: "POST" });
    const d = await resp.json();
    if (d.success) {
      showNotification("Opened Screen Recording settings — enable your terminal/daemon app, then restart it", "success");
    } else {
      showNotification(d.error || "Could not open settings", "error");
    }
  } catch (e) {
    showNotification("Could not open settings", "error");
  }
}

async function startRecording() {
  try {
    const resp = await fetch("/api/meetings/record/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await resp.json();
    if (data.error) {
      showNotification(data.error, "error");
    } else {
      showNotification("Recording started", "success");
    }
  } catch (e) {
    showNotification("Error starting recording", "error");
  }
  loadMeetingStatus();
}

async function stopRecording() {
  try {
    const resp = await fetch("/api/meetings/record/stop", { method: "POST" });
    const data = await resp.json();
    if (data.error) {
      showNotification(data.error, "error");
    } else {
      showNotification("Stopped — transcribing in the background…", "info");
    }
  } catch (e) {
    showNotification("Error stopping recording", "error");
  }
  loadMeetingStatus();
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

async function loadTranscripts() {
  const list = document.getElementById("transcripts-list");
  if (!list) return;
  try {
    const resp = await fetch("/api/meetings/transcripts?limit=100");
    const data = await resp.json();
    const items = data.transcripts || [];
    if (items.length === 0) {
      list.innerHTML =
        '<div class="empty-state"><div class="empty-icon">🎙️</div><p>No transcripts yet. They appear here after your first recorded meeting.</p></div>';
      return;
    }
    list.innerHTML = items
      .map((t) => {
        const kb = t.size != null ? (t.size / 1024).toFixed(1) + " KB" : "";
        const when = t.modified ? new Date(t.modified).toLocaleString() : "";
        return `
          <div class="entry-item">
            <div class="entry-header">
              <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                <span class="entry-type-badge">🎙️</span>
                <span class="entry-timestamp" style="white-space:normal;">${escapeHtml(t.name)}</span>
              </div>
              <span class="entry-size-badge">${kb}</span>
            </div>
            <div class="entry-preview" style="color:var(--text-muted);font-size:0.8em;">${escapeHtml(when)}</div>
            <div class="entry-actions">
              <button class="btn btn-sm btn-ghost transcript-view-btn" data-name="${escapeHtml(t.name)}">View</button>
              ${t.debug ? `<button class="btn btn-sm btn-ghost transcript-debug-btn" data-name="${escapeHtml(t.name)}">🔎 Debug</button>` : ""}
              <button class="btn btn-sm btn-ghost transcript-rename-btn" data-name="${escapeHtml(t.name)}">Rename</button>
              <button class="btn btn-sm btn-danger transcript-delete-btn" data-name="${escapeHtml(t.name)}">Delete</button>
            </div>
          </div>
        `;
      })
      .join("");
  } catch (e) {
    list.innerHTML = '<div class="empty-state"><div class="empty-icon">⚠️</div><p>Error loading transcripts</p></div>';
  }
}

async function viewTranscript(name) {
  const modal = document.getElementById("entry-modal");
  const title = document.getElementById("modal-title");
  const contentPre = document.getElementById("modal-content-text");
  const contentHtml = document.getElementById("modal-content-html");
  const delBtn = document.getElementById("modal-delete-btn");
  currentEntryId = null;
  if (delBtn) delBtn.style.display = "none"; // transcripts aren't deletable from here
  if (contentHtml) { contentHtml.style.display = "none"; contentHtml.innerHTML = ""; }
  if (contentPre) contentPre.style.display = "";
  title.textContent = name;
  contentPre.textContent = "Loading...";
  modal.classList.add("show");
  try {
    const resp = await fetch(`/api/meetings/transcripts/${encodeURIComponent(name)}`);
    if (!resp.ok) throw new Error("not found");
    const data = await resp.json();
    contentPre.textContent = data.content || "(empty)";
  } catch (e) {
    contentPre.textContent = "Could not load transcript.";
  }
}

async function viewDebugBundle(name) {
  const modal = document.getElementById("entry-modal");
  const title = document.getElementById("modal-title");
  const contentPre = document.getElementById("modal-content-text");
  const contentHtml = document.getElementById("modal-content-html");
  const delBtn = document.getElementById("modal-delete-btn");
  currentEntryId = null;
  if (delBtn) delBtn.style.display = "none";
  if (contentPre) contentPre.style.display = "none";
  if (contentHtml) { contentHtml.style.display = "block"; contentHtml.innerHTML = "Loading…"; }
  title.textContent = "🔎 Diagnostics — " + name;
  modal.classList.add("show");
  try {
    const resp = await fetch(`/api/meetings/debug-bundle/${encodeURIComponent(name)}`);
    const data = await resp.json();
    if (!data.exists || !(data.files || []).length) {
      contentHtml.innerHTML =
        "<p>No diagnostic bundle for this meeting (it was recorded with diagnostic mode off).</p>";
      return;
    }
    const base = `/api/meetings/debug-bundle/${encodeURIComponent(data.bundle)}/file/`;
    const audio = data.files.filter((f) => f.kind === "audio");
    const texts = data.files.filter((f) => f.kind === "text");
    let html =
      '<p style="color:var(--text-secondary);font-size:0.88em;margin-bottom:8px;">' +
      "Play the <strong>captured</strong> tracks to hear what was recorded (<em>mic</em> = you, " +
      "<em>system</em> = the far end). Garbled/silent audio → capture problem; clear audio but wrong " +
      "text → the model hallucinated.</p>";
    audio.forEach((f) => {
      const url = base + encodeURIComponent(f.name);
      html +=
        `<div style="margin:10px 0;">` +
        `<div style="font-weight:600;font-size:0.88em;">${escapeHtml(f.name)} ` +
        `<span style="color:var(--text-muted);font-weight:400;">(${(f.size / 1024).toFixed(0)} KB)</span></div>` +
        `<audio controls preload="none" src="${url}" style="width:100%;margin-top:4px;"></audio>` +
        `<div><a href="${url}" download class="btn btn-sm btn-ghost">⬇ Download</a></div>` +
        `</div>`;
    });
    for (const f of texts) {
      const url = base + encodeURIComponent(f.name);
      let txt = "";
      try { txt = await (await fetch(url)).text(); } catch (e) { txt = "(could not load)"; }
      html +=
        `<div style="margin:14px 0;">` +
        `<div style="font-weight:600;font-size:0.88em;margin-bottom:4px;">${escapeHtml(f.name)} ` +
        `<a href="${url}" download class="btn btn-sm btn-ghost">⬇</a></div>` +
        `<pre style="white-space:pre-wrap;background:var(--bg-secondary);padding:10px;border-radius:6px;` +
        `font-size:0.78em;max-height:260px;overflow:auto;border:1px solid var(--border);">${escapeHtml(txt)}</pre>` +
        `</div>`;
    }
    contentHtml.innerHTML = html;
  } catch (e) {
    contentHtml.innerHTML = "<p>Could not load diagnostics.</p>";
  }
}

// Event delegation for transcript view + rename + delete buttons
document.addEventListener("click", function (e) {
  const viewBtn = e.target.closest(".transcript-view-btn");
  if (viewBtn) { viewTranscript(viewBtn.dataset.name); return; }
  const debugBtn = e.target.closest(".transcript-debug-btn");
  if (debugBtn) { viewDebugBundle(debugBtn.dataset.name); return; }
  const renameBtn = e.target.closest(".transcript-rename-btn");
  if (renameBtn) { renameTranscript(renameBtn.dataset.name); return; }
  const delBtn = e.target.closest(".transcript-delete-btn");
  if (delBtn) { deleteTranscript(delBtn.dataset.name); }
});

async function deleteTranscript(name) {
  if (!confirm(`Delete transcript "${name}"? This cannot be undone.`)) return;
  try {
    const resp = await fetch(`/api/meetings/transcripts/${encodeURIComponent(name)}`, { method: "DELETE" });
    const data = await resp.json();
    if (data.success) {
      showNotification("Transcript deleted", "success");
      loadTranscripts();
    } else {
      showNotification(data.error || "Failed to delete transcript", "error");
    }
  } catch (e) {
    showNotification("Error deleting transcript", "error");
  }
}

async function renameTranscript(name) {
  const newName = prompt("Rename transcript to:", name.replace(/\.txt$/, ""));
  if (!newName || !newName.trim()) return;
  try {
    const resp = await fetch(`/api/meetings/transcripts/${encodeURIComponent(name)}/rename`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName.trim() }),
    });
    const data = await resp.json();
    if (data.success) {
      showNotification(`Renamed to "${data.transcript.name}"`, "success");
      loadTranscripts();
    } else {
      showNotification(data.error || "Failed to rename transcript", "error");
    }
  } catch (e) {
    showNotification("Error renaming transcript", "error");
  }
}

// --- Chat (pluggable connectors) ---

let chatHistory = [];
let chatConnectorsLoaded = false;

async function loadChatTab() {
  // Reuse the ollama badge logic for the chat status pill.
  try {
    const resp = await fetch("/api/ollama/status");
    const data = await resp.json();
    const badge = document.getElementById("chat-ollama-status");
    if (badge) {
      if (data.available) {
        badge.className = "ollama-badge available";
        badge.innerHTML = `✓ ${escapeHtml(data.model || "ready")}`;
      } else {
        badge.className = "ollama-badge unavailable";
        badge.innerHTML = "✗ Ollama not available";
      }
    }
  } catch (e) {}
  if (!chatConnectorsLoaded) await loadChatConnectors();
}

// Shared connector-picker helpers (used by both Chat and AI Summaries).
async function fetchConnectorList() {
  try {
    const resp = await fetch("/api/connectors");
    return (await resp.json()).connectors || [];
  } catch (e) {
    return [];
  }
}

function fillConnectorSelect(sel, conns, includeNone) {
  const none = includeNone ? '<option value="">None (just chat)</option>' : "";
  sel.innerHTML =
    none +
    conns
      .map((c) => `<option value="${escapeHtml(c.id)}" title="${escapeHtml(c.description || "")}">${escapeHtml(c.label)}</option>`)
      .join("");
}

async function fillItemsSelect(cid, itemSel, hint) {
  if (!itemSel) return;
  itemSel.innerHTML = "";
  if (!cid) {
    if (hint) hint.textContent = "";
    return;
  }
  try {
    const resp = await fetch(`/api/connectors/${encodeURIComponent(cid)}/items?limit=50`);
    const items = (await resp.json()).items || [];
    itemSel.innerHTML = items
      .map((i) => `<option value="${escapeHtml(i.id)}">${escapeHtml(i.label)}${i.sublabel ? " · " + escapeHtml(i.sublabel) : ""}</option>`)
      .join("");
    if (hint) {
      hint.textContent = items.length
        ? `${items.length} available · select multiple (⌘/Ctrl-click); none selected = latest 10`
        : "no items yet";
    }
  } catch (e) {
    if (hint) hint.textContent = "could not load items";
  }
}

// Multi-select → {ids:[...]}; nothing selected → {} (connector uses its default of 10).
function pickerParams(itemSel) {
  if (!itemSel) return {};
  const ids = Array.from(itemSel.selectedOptions).map((o) => o.value).filter(Boolean);
  return ids.length ? { ids } : {};
}

async function loadChatConnectors() {
  const sel = document.getElementById("chat-connector");
  if (!sel) return;
  const conns = await fetchConnectorList();
  fillConnectorSelect(sel, conns, true);
  chatConnectorsLoaded = true;
  onChatConnectorChange(sel.value);
}

async function onChatConnectorChange(cid) {
  const wrap = document.getElementById("chat-item-wrap");
  if (wrap) wrap.style.display = cid ? "flex" : "none";
  await fillItemsSelect(
    cid, document.getElementById("chat-item"), document.getElementById("chat-connector-hint"));
}

function appendChatMessage(role, text, cls) {
  const box = document.getElementById("chat-messages");
  if (!box) return null;
  const empty = box.querySelector(".empty-state");
  if (empty) empty.remove();
  const el = document.createElement("div");
  el.className = `chat-msg ${role}${cls ? " " + cls : ""}`;
  el.textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

async function sendChat() {
  const input = document.getElementById("chat-input");
  const question = (input.value || "").trim();
  if (!question) return;
  const connector = document.getElementById("chat-connector").value;
  const params = pickerParams(document.getElementById("chat-item"));

  input.value = "";
  appendChatMessage("user", question);
  const pending = appendChatMessage("assistant", "Thinking…", "pending");

  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ connector, params, question, history: chatHistory }),
    });
    const data = await resp.json();
    if (!data.ollama_available) {
      pending.className = "chat-msg assistant error";
      pending.textContent = "Ollama is not available. Start it and set a model in Settings.";
      return;
    }
    if (data.error || !data.session_id) {
      pending.className = "chat-msg assistant error";
      pending.textContent = data.error || "Could not start chat.";
      return;
    }
    if (data.context_title) {
      const ctx = document.createElement("div");
      ctx.className = "chat-msg-context";
      ctx.textContent = "context: " + data.context_title;
      pending.parentNode.insertBefore(ctx, pending);
    }
    chatHistory.push({ role: "user", content: question });
    pollChat(data.session_id, pending, question);
  } catch (e) {
    pending.className = "chat-msg assistant error";
    pending.textContent = "Request failed.";
  }
}

function pollChat(sessionId, bubbleEl, question) {
  const check = async () => {
    try {
      const resp = await fetch(`/api/summary/status/${sessionId}`);
      if (!resp.ok) {
        if (resp.status === 404) {
          clearInterval(timer);
          bubbleEl.className = "chat-msg assistant error";
          bubbleEl.textContent = "Session expired.";
        }
        return;
      }
      const data = await resp.json();
      if (data.status === "completed") {
        clearInterval(timer);
        const answer = data.result || "(no answer)";
        bubbleEl.className = "chat-msg assistant";
        bubbleEl.textContent = answer;
        chatHistory.push({ role: "assistant", content: answer });
      } else if (data.status === "error") {
        clearInterval(timer);
        bubbleEl.className = "chat-msg assistant error";
        bubbleEl.textContent = data.error || "AI failed to answer.";
      }
    } catch (e) {}
  };
  const timer = setInterval(check, POLL_INTERVAL);
  check();
}

function clearChat() {
  chatHistory = [];
  const box = document.getElementById("chat-messages");
  if (box) {
    box.innerHTML =
      '<div class="empty-state"><div class="empty-icon">💬</div><p>Pick a context connector (or none), then ask a question.</p></div>';
  }
}

// --- AI Summaries: connector-based summarize ---

let summarizeConnectorsLoaded = false;

async function loadSummarizeConnectors() {
  const sel = document.getElementById("summarize-connector");
  if (!sel || summarizeConnectorsLoaded) return;
  const conns = await fetchConnectorList();
  fillConnectorSelect(sel, conns, false); // no "None" — a summary needs a source
  summarizeConnectorsLoaded = true;
  onSummarizeConnectorChange(sel.value);
}

async function onSummarizeConnectorChange(cid) {
  await fillItemsSelect(
    cid, document.getElementById("summarize-items"), document.getElementById("summarize-hint"));
}

async function runSummarize() {
  const cid = document.getElementById("summarize-connector").value;
  if (!cid) { showNotification("Pick a context connector", "error"); return; }
  const params = pickerParams(document.getElementById("summarize-items"));
  const resultDiv = document.getElementById("summarize-result");
  if (resultDiv) {
    resultDiv.style.display = "block";
    resultDiv.className = "summary-result";
    resultDiv.innerHTML = '<span class="spinner"></span> Summarizing…';
  }
  try {
    const resp = await fetch("/api/summarize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ connector: cid, params }),
    });
    const data = await resp.json();
    if (!data.ollama_available) { showAiError(resultDiv, "Ollama is not available."); return; }
    if (data.error || !data.session_id) {
      showAiError(resultDiv, data.error || "Could not start summary.");
      return;
    }
    pollStatus(data.session_id, "summarize-result", "summarize", {
      context_title: data.context_title,
      startTime: Date.now(),
    });
  } catch (e) {
    showAiError(resultDiv, "Request failed.");
  }
}

// --- Utilities ---

function showNotification(message, type = "info") {
  removeToast();
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.textContent = message;
  document.body.appendChild(toast);
  setTimeout(() => { if (toast.parentNode) toast.remove(); }, 4000);
}

function removeToast() {
  const t = document.querySelector(".toast");
  if (t) t.remove();
}

function escapeHtml(text) {
  if (text == null) return "";
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

// Periodic refresh
setInterval(() => {
  updateStats();
  checkOllamaStatus();
  loadDbInfo();
  loadRecentEntries();
  loadServices();
  const meetingsTab = document.getElementById("meetings");
  if (meetingsTab && meetingsTab.classList.contains("active")) loadMeetingStatus();
}, 30000);
