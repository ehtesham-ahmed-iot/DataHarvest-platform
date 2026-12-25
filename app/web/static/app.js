const TOKEN_KEY = "dh_access_token";
const THEME_KEY = "dh_theme";
const API_BASE_KEY = "dh_api_base";

const DEFAULT_REMOTE_API = "https://dataharvest-api-production.up.railway.app";

function getApiBase() {
  const saved = (localStorage.getItem(API_BASE_KEY) || "").replace(/\/+$/, "");
  if (saved) return saved;
  const host = window.location.hostname;
  if (host !== "localhost" && host !== "127.0.0.1") {
    return DEFAULT_REMOTE_API;
  }
  return "";
}

function apiUrl(path) {
  return `${getApiBase()}${path}`;
}

function syncDocsLinks() {
  const base = getApiBase();
  document.querySelectorAll(".api-docs-link").forEach((el) => {
    el.href = `${base}/docs`;
  });
}

const state = {
  runsPage: 1,
  itemsPage: 1,
  changesPage: 1,
  autoRefreshTimer: null,
  livePollTimer: null,
  activeLiveRunId: null,
  lastAnalysis: null,
};

function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

function showToast(message, isError = false) {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${isError ? "toast-error" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

function applyTheme(theme) {
  const isLight = theme === "light";
  document.body.classList.toggle("light-theme", isLight);
  document.getElementById("themeToggleBtn").textContent = isLight ? "Dark mode" : "Light mode";
  localStorage.setItem(THEME_KEY, theme);
}

function switchTab(tabName) {
  const btn = document.querySelector(`.nav-item[data-tab="${tabName}"]`);
  if (!btn) return;
  document.querySelectorAll(".nav-item").forEach((t) => t.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  btn.classList.add("active");
  document.getElementById("pageTitle").textContent = btn.textContent.trim();
  document.getElementById(`tab-${tabName}`).classList.remove("hidden");
  document.querySelector(".sidebar").classList.remove("open");
}

async function apiFetch(path, options = {}) {
  const token = getToken();
  const headers = new Headers(options.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(apiUrl(path), { ...options, headers });
  if (resp.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    showLogin();
    throw new Error("Unauthorized");
  }
  return resp;
}

function showLogin() {
  stopAutoRefresh();
  stopLivePoll();
  document.getElementById("sidebarLoginBox").classList.remove("hidden");
  document.getElementById("sidebarUserBox").classList.add("hidden");
  document.getElementById("unauthBanner").classList.remove("hidden");
  document.getElementById("authedContent").classList.add("hidden");
  document.querySelector(".nav-list").classList.add("locked");
  document.querySelectorAll(".auth-only").forEach((el) => el.classList.add("hidden"));
  document.getElementById("lastUpdated").textContent = "Not signed in";
}

function showDashboard() {
  document.getElementById("sidebarLoginBox").classList.add("hidden");
  document.getElementById("sidebarUserBox").classList.remove("hidden");
  document.getElementById("unauthBanner").classList.add("hidden");
  document.getElementById("authedContent").classList.remove("hidden");
  document.querySelector(".nav-list").classList.remove("locked");
  document.querySelectorAll(".auth-only").forEach((el) => el.classList.remove("hidden"));
  document.getElementById("sessionUsername").textContent = localStorage.getItem("dh_username") || "Operator";
  loadAll();
}

function fmtBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function statusBadge(status) {
  const ok = status === "completed";
  const bad = status === "failed" || status === "blocked";
  const cls = ok ? "badge-ok" : bad ? "badge-bad" : "badge-warn";
  return `<span class="badge ${cls}">${status}</span>`;
}

function renderBarChart(containerId, labels, seriesA, seriesB = null, unit = "") {
  const el = document.getElementById(containerId);
  if (!labels.length) {
    el.innerHTML = '<span class="muted">No run metrics recorded yet.</span>';
    return;
  }
  const w = 440;
  const h = 140;
  const padL = 34;
  const padB = 22;
  const plotW = w - padL - 10;
  const plotH = h - padB - 12;
  const maxVal = Math.max(1, ...seriesA, ...(seriesB || [0]));
  const step = plotW / labels.length;
  const barW = seriesB ? Math.min(16, step * 0.34) : Math.min(24, step * 0.55);

  let bars = "";
  labels.forEach((lbl, i) => {
    const x0 = padL + i * step + (step - (seriesB ? barW * 2 + 2 : barW)) / 2;
    const hA = (seriesA[i] / maxVal) * plotH;
    bars += `<rect x="${x0}" y="${12 + plotH - hA}" width="${barW}" height="${hA}" rx="2" fill="#60a5fa"><title>${lbl}: ${seriesA[i]}${unit}</title></rect>`;
    if (seriesB) {
      const hB = (seriesB[i] / maxVal) * plotH;
      bars += `<rect x="${x0 + barW + 2}" y="${12 + plotH - hB}" width="${barW}" height="${hB}" rx="2" fill="#2563eb"><title>${lbl}: ${seriesB[i]}${unit}</title></rect>`;
    }
    bars += `<text x="${padL + i * step + step / 2}" y="${h - 5}" text-anchor="middle" font-size="10" fill="#8b95a7">${lbl}</text>`;
  });

  el.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="140">
      <line x1="${padL}" y1="${12 + plotH}" x2="${w - 10}" y2="${12 + plotH}" stroke="rgba(148,163,184,0.25)" />
      <text x="${padL - 4}" y="18" text-anchor="end" font-size="10" fill="#8b95a7">${Math.round(maxVal)}${unit}</text>
      <text x="${padL - 4}" y="${12 + plotH}" text-anchor="end" font-size="10" fill="#8b95a7">0</text>
      ${bars}
    </svg>
  `;
}

async function loadOverview() {
  const resp = await apiFetch("/api/v1/monitoring/overview");
  const d = await resp.json();
  document.getElementById("kpiSources").textContent = `${d.active_sources} / ${d.total_sources}`;
  document.getElementById("kpiRunning").textContent = String(d.running_jobs);
  document.getElementById("kpiSuccessRateSub").textContent = `Success rate: ${d.success_rate_pct}%`;
  document.getElementById("kpiItems").textContent = String(d.valid_items);
  document.getElementById("kpiQualitySub").textContent = `${d.duplicate_items} dup, ${d.invalid_items} invalid`;
  document.getElementById("kpiBandwidth").textContent = `${d.total_bandwidth_mb} MB`;
  document.getElementById("kpiRunsSub").textContent = `${d.completed_runs} completed, ${d.failed_runs} failed`;
  document.getElementById("kpiChanges").textContent = String(d.total_changes);
  document.getElementById("kpiProxiesSub").textContent = `${d.healthy_proxies} / ${d.total_proxies} proxies healthy`;
}

async function loadRuns() {
  const statusFilter = document.getElementById("runsStatusFilter").value;
  const params = new URLSearchParams({ page: String(state.runsPage), page_size: "10" });
  if (statusFilter) params.set("status", statusFilter);
  const resp = await apiFetch(`/api/v1/monitoring/runs?${params.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("runsTableBody");
  tbody.innerHTML = "";

  const onboarding = document.getElementById("emptyOnboarding");
  if (data.total === 0 && !statusFilter) onboarding.classList.remove("hidden");
  else onboarding.classList.add("hidden");

  const chartRuns = [...data.items].slice(0, 8).reverse();
  renderBarChart(
    "itemsChart",
    chartRuns.map((r) => `#${r.id}`),
    chartRuns.map((r) => r.items_extracted),
    chartRuns.map((r) => r.items_valid)
  );
  renderBarChart(
    "bandwidthChart",
    chartRuns.map((r) => `#${r.id}`),
    chartRuns.map((r) => Math.round((r.bytes_downloaded || 0) / 1024)),
    null,
    " KB"
  );

  const liveSelect = document.getElementById("liveRunSelect");
  const prevLiveVal = liveSelect.value;
  liveSelect.innerHTML = "";

  for (const r of data.items) {
    liveSelect.insertAdjacentHTML("beforeend", `<option value="${r.id}">#${r.id} - ${r.source_name || r.source_id} (${r.status})</option>`);
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>#${r.id}</strong></td>
      <td>${r.source_name || r.source_id}</td>
      <td title="${r.error_message || ""}">${statusBadge(r.status)}</td>
      <td>${r.pages_crawled}</td>
      <td>${r.items_valid} / ${r.items_extracted}</td>
      <td>${r.items_deduplicated}</td>
      <td>${r.anomalies_detected}</td>
      <td>${r.changes_detected}</td>
      <td>${fmtBytes(r.bytes_downloaded)}</td>
      <td>${r.duration_ms != null ? r.duration_ms + " ms" : "-"}</td>
      <td><button class="btn btn-secondary" onclick="inspectRun(${r.id})">Inspect</button></td>
    `;
    tbody.appendChild(tr);
  }
  if (state.activeLiveRunId) liveSelect.value = String(state.activeLiveRunId);
  else if (prevLiveVal) liveSelect.value = prevLiveVal;
  else if (data.items.length) liveSelect.value = String(data.items[0].id);

  document.getElementById("runsPageInfo").textContent = `Page ${data.page} of ${data.pages} (${data.total} runs)`;
  document.getElementById("runsPrevBtn").disabled = data.page <= 1;
  document.getElementById("runsNextBtn").disabled = data.page >= data.pages;
}

window.inspectRun = async function (runId) {
  state.activeLiveRunId = runId;
  document.getElementById("liveRunSelect").value = String(runId);
  switchTab("live");
  await pollLiveRun(runId);
};

async function pollLiveRun(runId) {
  stopLivePoll();
  if (!runId) return;
  const fetchOnce = async () => {
    const resp = await apiFetch(`/api/v1/runs/${runId}`);
    if (!resp.ok) return;
    const r = await resp.json();
    document.getElementById("liveStatus").innerHTML = statusBadge(r.status);
    document.getElementById("livePages").textContent = String(r.pages_crawled);
    document.getElementById("liveItems").textContent = `${r.items_extracted} / ${r.items_valid}`;
    document.getElementById("liveDupErr").textContent = `${r.items_deduplicated} / ${r.error_count}`;
    document.getElementById("liveElapsed").textContent = r.duration_ms != null ? `${r.duration_ms} ms` : "Running...";
    document.getElementById("liveCurrentUrl").textContent = `Current URL: ${r.current_url || "-"}`;

    const logs = (r.execution_logs || []).map((l) => `[${l.timestamp}] [${l.level}] ${l.message}`).join("\n");
    const box = document.getElementById("liveLogsBox");
    box.textContent = logs || (r.error_message || "Waiting for worker logs...");
    box.scrollTop = box.scrollHeight;

    const tasksResp = await apiFetch(`/api/v1/runs/${runId}/tasks`);
    if (tasksResp.ok) {
      const tasks = await tasksResp.json();
      const dagBody = document.getElementById("liveDagBody");
      dagBody.innerHTML = "";
      for (const t of tasks) {
        const deps = (t.depends_on || []).join(", ") || "-";
        const summaryStr = t.error_message
          ? t.error_message
          : Object.entries(t.output_summary || {}).map(([k, v]) => `${k}=${v}`).join(", ") || "-";
        const badgeCls =
          t.status === "success" ? "badge-ok" : t.status === "failed" ? "badge-bad" : "badge-warn";
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><code>${t.task_name}</code></td>
          <td class="muted">${deps}</td>
          <td><span class="badge ${badgeCls}">${t.status}</span></td>
          <td>${t.attempt} / ${t.max_retries + 1}</td>
          <td>${t.duration_ms != null ? t.duration_ms + " ms" : "-"}</td>
          <td class="muted">${summaryStr}</td>
        `;
        dagBody.appendChild(tr);
      }
    }

    const isActive = r.status === "queued" || r.status === "running";
    document.getElementById("cancelLiveRunBtn").classList.toggle("hidden", !isActive);
    document.getElementById("viewRunDatasetBtn").classList.toggle("hidden", isActive || r.items_extracted === 0);

    if (!isActive) {
      stopLivePoll();
      loadOverview();
      loadRuns();
    }
  };
  await fetchOnce();
  const currentStatus = document.getElementById("liveStatus").textContent;
  if (currentStatus === "queued" || currentStatus === "running") {
    state.livePollTimer = setInterval(fetchOnce, 1500);
  }
}

function stopLivePoll() {
  if (state.livePollTimer) {
    clearInterval(state.livePollTimer);
    state.livePollTimer = null;
  }
}

async function loadSources() {
  const resp = await apiFetch("/api/v1/sources");
  const sources = await resp.json();
  const tbody = document.getElementById("sourcesTableBody");
  const schedBody = document.getElementById("schedulerTableBody");
  tbody.innerHTML = "";
  schedBody.innerHTML = "";

  const itemFilter = document.getElementById("itemSourceFilter");
  const changeFilter = document.getElementById("changeSourceFilter");
  const prevItemVal = itemFilter.value;
  const prevChangeVal = changeFilter.value;
  itemFilter.innerHTML = '<option value="">All sources</option>';
  changeFilter.innerHTML = '<option value="">All sources</option>';

  for (const s of sources) {
    itemFilter.insertAdjacentHTML("beforeend", `<option value="${s.id}">${s.name}</option>`);
    changeFilter.insertAdjacentHTML("beforeend", `<option value="${s.id}">${s.name}</option>`);

    const healthHtml = s.layout_broken
      ? '<span class="badge badge-bad">Layout broken - repair</span>'
      : `<code>${s.last_dom_fingerprint || "-"}</code>`;
    const schedText = s.cron_expression
      ? `cron: ${s.cron_expression}`
      : `${s.schedule_preset} (${s.schedule_minutes}m)`;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${s.id}</td>
      <td><strong>${s.name}</strong><br><span class="muted">${s.base_url}</span></td>
      <td><span class="badge badge-info">${s.engine}</span> <span class="muted">${s.extraction_mode}</span></td>
      <td><code>${schedText}</code></td>
      <td>${healthHtml}</td>
      <td class="toolbar">
        <button class="btn btn-primary" onclick="triggerRun(${s.id}, false)">Run (Worker)</button>
        <button class="btn btn-secondary" onclick="triggerRun(${s.id}, true)">Run Inline</button>
        <button class="btn btn-danger" onclick="deleteSource(${s.id})">Delete</button>
      </td>
    `;
    tbody.appendChild(tr);

    const str = document.createElement("tr");
    str.innerHTML = `
      <td><strong>${s.name}</strong></td>
      <td><code>${schedText}</code></td>
      <td>${s.is_paused ? '<span class="badge badge-warn">Paused</span>' : '<span class="badge badge-ok">Active</span>'}</td>
      <td>${s.next_run_at ? new Date(s.next_run_at).toLocaleString() : "Manual"}</td>
      <td>${s.allow_concurrent_runs ? "Allowed" : "Prevented"}</td>
      <td class="toolbar">
        ${
          s.is_paused
            ? `<button class="btn btn-primary" onclick="togglePause(${s.id}, false)">Resume</button>`
            : `<button class="btn btn-secondary" onclick="togglePause(${s.id}, true)">Pause</button>`
        }
        <button class="btn btn-secondary" onclick="triggerRun(${s.id}, false)">Run Now</button>
      </td>
    `;
    schedBody.appendChild(str);
  }
  itemFilter.value = prevItemVal;
  changeFilter.value = prevChangeVal;
}

window.togglePause = async function (sourceId, pause) {
  const action = pause ? "pause" : "resume";
  await apiFetch(`/api/v1/sources/${sourceId}/${action}`, { method: "POST" });
  showToast(`Source ${action}d`);
  await loadSources();
  await loadOverview();
};

window.triggerRun = async function (sourceId, inline = false) {
  const resp = await apiFetch(`/api/v1/sources/${sourceId}/run?inline=${inline}`, { method: "POST" });
  if (!resp.ok) {
    const err = await resp.json();
    showToast(err.detail || "Could not start crawl", true);
    return;
  }
  const run = await resp.json();
  showToast(`Run #${run.id} ${run.status}`);
  await loadAll();
  await window.inspectRun(run.id);
};

window.deleteSource = async function (sourceId) {
  await apiFetch(`/api/v1/sources/${sourceId}`, { method: "DELETE" });
  showToast("Source deleted");
  await loadAll();
};

function buildItemQueryParams() {
  const params = new URLSearchParams();
  const sourceId = document.getElementById("itemSourceFilter").value;
  const runId = document.getElementById("itemRunFilter").value;
  const search = document.getElementById("itemSearch").value.trim();
  const minP = document.getElementById("itemMinPrice").value;
  const maxP = document.getElementById("itemMaxPrice").value;
  const latest = document.getElementById("itemLatestOnly").checked;
  const anom = document.getElementById("itemAnomalyOnly").checked;
  if (sourceId) params.set("source_id", sourceId);
  if (runId) params.set("run_id", runId);
  if (search) params.set("search", search);
  if (minP) params.set("min_price", minP);
  if (maxP) params.set("max_price", maxP);
  if (latest) params.set("latest_only", "true");
  if (anom) params.set("is_anomaly", "true");
  return params;
}

async function loadItems() {
  const params = buildItemQueryParams();
  params.set("page", String(state.itemsPage));
  params.set("page_size", "25");
  const resp = await apiFetch(`/api/v1/items?${params.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("itemsTableBody");
  tbody.innerHTML = "";
  for (const it of data.items) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${it.id}</td>
      <td>${it.url ? `<a href="${it.url}" target="_blank" rel="noopener">${it.title}</a>` : it.title}</td>
      <td>${it.price_amount != null ? it.price_amount : "-"}</td>
      <td>${it.currency || "-"}</td>
      <td>${it.availability || "-"}</td>
      <td>${it.is_valid ? '<span class="badge badge-ok">Valid</span>' : '<span class="badge badge-bad">Invalid</span>'}</td>
      <td>${it.is_anomaly ? `<span class="badge badge-warn" title="${it.anomaly_reason || ""}">Anomaly</span>` : "-"}</td>
      <td>${new Date(it.extracted_at).toLocaleString()}</td>
    `;
    tbody.appendChild(tr);
  }
  document.getElementById("itemsPageInfo").textContent = `Page ${data.page} of ${data.pages} (${data.total} items)`;
  document.getElementById("itemsPrevBtn").disabled = data.page <= 1;
  document.getElementById("itemsNextBtn").disabled = data.page >= data.pages;
}

async function downloadExport(endpoint, filename, format) {
  const params = endpoint.includes("items") ? buildItemQueryParams() : new URLSearchParams();
  if (!endpoint.includes("items")) {
    const sId = document.getElementById("changeSourceFilter").value;
    const cType = document.getElementById("changeTypeFilter").value;
    if (sId) params.set("source_id", sId);
    if (cType) params.set("change_type", cType);
  }
  params.set("format", format);
  const resp = await apiFetch(`${endpoint}?${params.toString()}`);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${filename}.${format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast(`Exported ${filename}.${format}`);
}

async function loadChanges() {
  const params = new URLSearchParams({ page: String(state.changesPage), page_size: "25" });
  const sourceId = document.getElementById("changeSourceFilter").value;
  const typeFilter = document.getElementById("changeTypeFilter").value;
  if (sourceId) params.set("source_id", sourceId);
  if (typeFilter) params.set("change_type", typeFilter);

  const resp = await apiFetch(`/api/v1/changes?${params.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("changesTableBody");
  tbody.innerHTML = "";
  for (const c of data.items) {
    const badgeCls =
      c.change_type === "new" ? "badge-ok" : c.change_type === "removed" || c.change_type === "layout_drift" ? "badge-bad" : "badge-warn";
    const deltaText =
      c.price_delta != null ? `${c.price_delta} (${c.price_pct_change}%)` : c.similarity_score != null ? `sim=${c.similarity_score}` : "-";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${new Date(c.detected_at).toLocaleString()}</td>
      <td><span class="badge ${badgeCls}">${c.change_type}</span></td>
      <td><code>${c.item_key.slice(0, 12)}</code></td>
      <td>${c.field_name || "-"}</td>
      <td>${c.old_value || "-"}</td>
      <td>${c.new_value || "-"}</td>
      <td>${deltaText}</td>
    `;
    tbody.appendChild(tr);
  }
  document.getElementById("changesPageInfo").textContent = `Page ${data.page} of ${data.pages} (${data.total} events)`;
  document.getElementById("changesPrevBtn").disabled = data.page <= 1;
  document.getElementById("changesNextBtn").disabled = data.page >= data.pages;
}

async function loadQuality() {
  const resp = await apiFetch("/api/v1/quality/summary");
  const q = await resp.json();
  document.getElementById("qTotal").textContent = String(q.total_records);
  document.getElementById("qValidRate").textContent = `${q.valid_rate_pct}%`;
  document.getElementById("qInvalid").textContent = String(q.invalid_records);
  document.getElementById("qDuplicates").textContent = String(q.duplicate_records);
  document.getElementById("qAnomalies").textContent = String(q.anomalous_records);

  const anomResp = await apiFetch("/api/v1/items?is_anomaly=true&page_size=20");
  const invResp = await apiFetch("/api/v1/items?is_valid=false&page_size=20");
  const flagged = [...(await invResp.json()).items, ...(await anomResp.json()).items];
  const tbody = document.getElementById("qualityTableBody");
  tbody.innerHTML = "";
  for (const it of flagged) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${it.id}</td>
      <td>${it.title}</td>
      <td>${it.raw_price || "-"}</td>
      <td>${(it.validation_errors || []).join("; ") || "-"}</td>
      <td>${it.anomaly_reason || "-"}</td>
    `;
    tbody.appendChild(tr);
  }
}

async function loadProxies() {
  const resp = await apiFetch("/api/v1/proxies");
  const proxies = await resp.json();
  const tbody = document.getElementById("proxiesTableBody");
  tbody.innerHTML = "";
  for (const p of proxies) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${p.label}</strong></td>
      <td><code>${p.url}</code></td>
      <td>${p.is_healthy ? '<span class="badge badge-ok">Healthy</span>' : '<span class="badge badge-bad">Unhealthy</span>'}</td>
      <td>${p.avg_latency_ms != null ? p.avg_latency_ms + " ms" : "-"}</td>
      <td>${p.success_count} / ${p.failure_count}</td>
      <td>
        <button class="btn btn-secondary" onclick="checkProxy(${p.id})">Check</button>
        <button class="btn btn-danger" onclick="deleteProxy(${p.id})">Delete</button>
      </td>
    `;
    tbody.appendChild(tr);
  }
}

window.checkProxy = async function (id) {
  await apiFetch(`/api/v1/proxies/${id}/check`, { method: "POST" });
  showToast("Proxy health check completed");
  await loadProxies();
  await loadOverview();
};

window.deleteProxy = async function (id) {
  await apiFetch(`/api/v1/proxies/${id}`, { method: "DELETE" });
  await loadProxies();
  await loadOverview();
};

async function loadApiKeys() {
  const resp = await apiFetch("/api/v1/api-keys");
  const keys = await resp.json();
  const tbody = document.getElementById("apiKeysTableBody");
  tbody.innerHTML = "";
  for (const k of keys) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${k.name}</td>
      <td><code>${k.key_prefix}...</code></td>
      <td>${k.is_active ? '<span class="badge badge-ok">Active</span>' : '<span class="badge badge-bad">Revoked</span>'}</td>
      <td>${k.last_used_at ? new Date(k.last_used_at).toLocaleString() : "Never"}</td>
      <td>${k.is_active ? `<button class="btn btn-danger" onclick="revokeKey(${k.id})">Revoke</button>` : "-"}</td>
    `;
    tbody.appendChild(tr);
  }
}

window.revokeKey = async function (id) {
  await apiFetch(`/api/v1/api-keys/${id}`, { method: "DELETE" });
  showToast("API key revoked");
  await loadApiKeys();
};

async function loadAll() {
  await Promise.all([
    loadOverview(),
    loadRuns(),
    loadSources(),
    loadItems(),
    loadChanges(),
    loadQuality(),
    loadProxies(),
    loadApiKeys(),
  ]);
  document.getElementById("lastUpdated").textContent = `Synced: ${new Date().toLocaleTimeString()}`;
}

async function runAnalyze(useCustom = false) {
  const url = document.getElementById("analyzeUrl").value.trim();
  const forceEngine = document.getElementById("analyzeEngineOverride").value || null;
  const body = { url, force_engine: forceEngine };
  if (useCustom) {
    body.custom_item_selector = document.getElementById("azItemSelector").value.trim();
    body.custom_pagination_selector = document.getElementById("azPaginationSelector").value.trim() || null;
    body.custom_field_selectors = JSON.parse(document.getElementById("azFieldSelectors").value);
  }

  const btn = document.getElementById("analyzeBtn");
  btn.disabled = true;
  btn.textContent = "Analyzing...";
  document.getElementById("analyzeRestriction").classList.add("hidden");

  try {
    const resp = await apiFetch("/api/v1/scraper/analyze", { method: "POST", body: JSON.stringify(body) });
    const data = await resp.json();
    if (!resp.ok) {
      document.getElementById("analyzeRestriction").textContent = data.detail || "Analysis failed";
      document.getElementById("analyzeRestriction").classList.remove("hidden");
      return;
    }
    if (data.restricted_reason) {
      document.getElementById("analyzeRestriction").textContent = data.restricted_reason;
      document.getElementById("analyzeRestriction").classList.remove("hidden");
      document.getElementById("analyzeSummary").classList.add("hidden");
      return;
    }
    state.lastAnalysis = data;
    document.getElementById("analyzeSummary").classList.remove("hidden");
    document.getElementById("azEngine").textContent = data.recommended_engine;
    document.getElementById("azMode").textContent = data.extraction_mode;
    document.getElementById("azRobots").textContent = data.robots_allowed ? "Allowed" : "Disallowed";
    document.getElementById("azMeta").textContent = `${data.json_ld_count} JSON-LD / ${Object.keys(data.meta_tags_found).length} Meta`;

    document.getElementById("azItemSelector").value = data.suggested_item_selector;
    document.getElementById("azPaginationSelector").value = data.suggested_pagination_selector || "";
    document.getElementById("azFieldSelectors").value = JSON.stringify(data.suggested_field_selectors, null, 2);

    const cbWrap = document.getElementById("azFieldCheckboxes");
    cbWrap.innerHTML = "";
    for (const f of Object.keys(data.suggested_field_selectors)) {
      cbWrap.insertAdjacentHTML(
        "beforeend",
        `<label class="checkbox-label"><input type="checkbox" class="az-field-cb" value="${f}" checked /> ${f}</label>`
      );
    }

    const previewHead = document.getElementById("azPreviewHead");
    const previewBody = document.getElementById("azPreviewBody");
    const cols = data.detected_fields.length ? data.detected_fields : ["title", "price", "availability", "url"];
    previewHead.innerHTML = `<tr>${cols.map((c) => `<th>${c.replace(/_/g, " ")}</th>`).join("")}</tr>`;
    previewBody.innerHTML = "";
    for (const p of data.preview_items) {
      const tr = document.createElement("tr");
      tr.innerHTML = cols
        .map((c) => {
          const v = p[c];
          if (!v) return "<td>-</td>";
          if ((c === "url" || c === "link" || c === "image_url") && String(v).startsWith("http")) {
            return `<td><a href="${v}" target="_blank" rel="noopener">link</a></td>`;
          }
          return `<td>${v}</td>`;
        })
        .join("");
      previewBody.appendChild(tr);
    }
    showToast(`Analyzed ${data.final_url}: ${data.preview_items.length} preview records`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Analyze Website";
  }
}

async function saveAnalyzedSource(runImmediately = false) {
  if (!state.lastAnalysis) return;
  let allSelectors = JSON.parse(document.getElementById("azFieldSelectors").value);
  const selectedFields = Array.from(document.querySelectorAll(".az-field-cb:checked")).map((c) => c.value);
  const filteredSelectors = {};
  for (const k of selectedFields) {
    if (allSelectors[k]) filteredSelectors[k] = allSelectors[k];
  }
  const payload = {
    name: document.getElementById("azName").value.trim(),
    base_url: state.lastAnalysis.final_url,
    engine: state.lastAnalysis.recommended_engine,
    extraction_mode: state.lastAnalysis.extraction_mode,
    item_selector: document.getElementById("azItemSelector").value.trim(),
    pagination_selector: document.getElementById("azPaginationSelector").value.trim() || null,
    max_pages: Number(document.getElementById("azMaxPages").value),
    schedule_preset: document.getElementById("azSchedulePreset").value,
    cron_expression:
      document.getElementById("azSchedulePreset").value === "cron"
        ? document.getElementById("azCronExpression").value.trim() || null
        : null,
    throttle_seconds: Number(document.getElementById("azThrottle").value),
    field_selectors: Object.keys(filteredSelectors).length ? filteredSelectors : allSelectors,
  };
  const resp = await apiFetch("/api/v1/sources", { method: "POST", body: JSON.stringify(payload) });
  const data = await resp.json();
  if (!resp.ok) {
    showToast(data.detail || "Failed to save source", true);
    return;
  }
  showToast(`Saved "${data.name}"`);
  await loadAll();
  if (runImmediately) {
    const useInline = getApiBase().includes("onrender.com");
    await window.triggerRun(data.id, useInline);
  } else {
    switchTab("sources");
  }
}

function stopAutoRefresh() {
  if (state.autoRefreshTimer) {
    clearInterval(state.autoRefreshTimer);
    state.autoRefreshTimer = null;
  }
}

document.getElementById("autoRefreshToggle").addEventListener("change", (e) => {
  stopAutoRefresh();
  if (e.target.checked) state.autoRefreshTimer = setInterval(loadAll, 15000);
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("loginError");
  errEl.classList.add("hidden");
  const apiBaseVal = document.getElementById("apiBaseInput").value.trim().replace(/\/+$/, "");
  if (apiBaseVal) localStorage.setItem(API_BASE_KEY, apiBaseVal);
  else localStorage.removeItem(API_BASE_KEY);
  syncDocsLinks();

  if (window.location.hostname.endsWith("vercel.app") && !getApiBase()) {
    errEl.textContent = "Enter your FastAPI Backend URL in the API URL field (Vercel hosts the frontend only).";
    errEl.classList.remove("hidden");
    return;
  }
  const uname = document.getElementById("loginUsername").value.trim();
  const resp = await fetch(apiUrl("/api/v1/auth/token"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: uname, password: document.getElementById("loginPassword").value }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    errEl.textContent = err.detail || "Invalid credentials.";
    errEl.classList.remove("hidden");
    return;
  }
  const data = await resp.json();
  localStorage.setItem(TOKEN_KEY, data.access_token);
  localStorage.setItem("dh_username", uname);
  showDashboard();
});

document.getElementById("logoutBtn").addEventListener("click", () => {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem("dh_username");
  showLogin();
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.getElementById("analyzeForm").addEventListener("submit", (e) => {
  e.preventDefault();
  runAnalyze(false);
});
document.getElementById("retestSelectorsBtn").addEventListener("click", () => runAnalyze(true));
document.getElementById("saveAnalyzedForm").addEventListener("submit", (e) => {
  e.preventDefault();
  saveAnalyzedSource(false);
});
document.getElementById("saveAndRunBtn").addEventListener("click", () => saveAnalyzedSource(true));

document.getElementById("proxyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const resp = await apiFetch("/api/v1/proxies", {
    method: "POST",
    body: JSON.stringify({
      label: document.getElementById("proxyLabel").value.trim(),
      url: document.getElementById("proxyUrl").value.trim(),
    }),
  });
  if (!resp.ok) {
    showToast("Could not add proxy", true);
    return;
  }
  showToast("Proxy added");
  e.target.reset();
  await loadProxies();
  await loadOverview();
});

document.getElementById("apiKeyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const resp = await apiFetch("/api/v1/api-keys", {
    method: "POST",
    body: JSON.stringify({ name: document.getElementById("apiKeyName").value.trim() }),
  });
  const data = await resp.json();
  const banner = document.getElementById("newKeyBanner");
  banner.textContent = `Save this key now (shown once): ${data.plaintext_key}`;
  banner.classList.remove("hidden");
  showToast("API key generated");
  e.target.reset();
  await loadApiKeys();
});

document.getElementById("azSchedulePreset").addEventListener("change", (e) => {
  document.getElementById("azCronWrap").classList.toggle("hidden", e.target.value !== "cron");
});
document.getElementById("globalRefreshBtn").addEventListener("click", loadAll);
document.getElementById("mobileMenuBtn").addEventListener("click", () => {
  document.querySelector(".sidebar").classList.toggle("open");
});
document.getElementById("quickNewScrapeBtn").addEventListener("click", () => switchTab("scraper"));
document.getElementById("goToScraperBtn").addEventListener("click", () => switchTab("scraper"));
document.getElementById("togglePasswordBtn").addEventListener("click", () => {
  const input = document.getElementById("loginPassword");
  input.type = input.type === "password" ? "text" : "password";
});

const toggleThemeHandler = () => {
  const next = document.body.classList.contains("light-theme") ? "dark" : "light";
  applyTheme(next);
};
document.getElementById("themeToggleBtn").addEventListener("click", toggleThemeHandler);
document.getElementById("settingsThemeBtn").addEventListener("click", toggleThemeHandler);

document.getElementById("liveRunSelect").addEventListener("change", (e) => {
  state.activeLiveRunId = Number(e.target.value);
  pollLiveRun(state.activeLiveRunId);
});
document.getElementById("cancelLiveRunBtn").addEventListener("click", async () => {
  if (!state.activeLiveRunId) return;
  await apiFetch(`/api/v1/runs/${state.activeLiveRunId}/cancel`, { method: "POST" });
  showToast(`Cancellation requested for run #${state.activeLiveRunId}`);
  await pollLiveRun(state.activeLiveRunId);
});
document.getElementById("viewRunDatasetBtn").addEventListener("click", () => {
  if (!state.activeLiveRunId) return;
  document.getElementById("itemRunFilter").value = String(state.activeLiveRunId);
  state.itemsPage = 1;
  switchTab("items");
  loadItems();
});

document.getElementById("runsStatusFilter").addEventListener("change", () => {
  state.runsPage = 1;
  loadRuns();
});
document.getElementById("filterItemsBtn").addEventListener("click", () => {
  state.itemsPage = 1;
  loadItems();
});
document.getElementById("changeSourceFilter").addEventListener("change", () => {
  state.changesPage = 1;
  loadChanges();
});
document.getElementById("changeTypeFilter").addEventListener("change", () => {
  state.changesPage = 1;
  loadChanges();
});
document.getElementById("runsPrevBtn").addEventListener("click", () => {
  if (state.runsPage > 1) { state.runsPage -= 1; loadRuns(); }
});
document.getElementById("runsNextBtn").addEventListener("click", () => { state.runsPage += 1; loadRuns(); });
document.getElementById("itemsPrevBtn").addEventListener("click", () => {
  if (state.itemsPage > 1) { state.itemsPage -= 1; loadItems(); }
});
document.getElementById("itemsNextBtn").addEventListener("click", () => { state.itemsPage += 1; loadItems(); });
document.getElementById("changesPrevBtn").addEventListener("click", () => {
  if (state.changesPage > 1) { state.changesPage -= 1; loadChanges(); }
});
document.getElementById("changesNextBtn").addEventListener("click", () => { state.changesPage += 1; loadChanges(); });

document.getElementById("exportCsvBtn").addEventListener("click", () => downloadExport("/api/v1/exports/items", "dataharvest_items", "csv"));
document.getElementById("exportJsonBtn").addEventListener("click", () => downloadExport("/api/v1/exports/items", "dataharvest_items", "json"));
document.getElementById("exportChangesCsvBtn").addEventListener("click", () => downloadExport("/api/v1/exports/changes", "dataharvest_changes", "csv"));
document.getElementById("exportChangesJsonBtn").addEventListener("click", () => downloadExport("/api/v1/exports/changes", "dataharvest_changes", "json"));

document.getElementById("apiBaseInput").value = getApiBase();
syncDocsLinks();
applyTheme(localStorage.getItem(THEME_KEY) || "dark");
if (getToken()) showDashboard();
else showLogin();
