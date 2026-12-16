const TOKEN_KEY = "dh_access_token";

const state = {
  runsPage: 1,
  itemsPage: 1,
  changesPage: 1,
  autoRefreshTimer: null,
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

async function apiFetch(path, options = {}) {
  const token = getToken();
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...options, headers });
  if (resp.status === 401) {
    localStorage.removeItem(TOKEN_KEY);
    showLogin();
    throw new Error("Unauthorized");
  }
  return resp;
}

function showLogin() {
  stopAutoRefresh();
  document.getElementById("sidebarLoginBox").classList.remove("hidden");
  document.getElementById("sidebarUserBox").classList.add("hidden");
  document.getElementById("unauthBanner").classList.remove("hidden");
  document.getElementById("authedContent").classList.add("hidden");
  document.querySelectorAll(".auth-only").forEach((el) => el.classList.add("hidden"));
  document.getElementById("lastUpdated").textContent = "Not signed in";
}

function showDashboard() {
  document.getElementById("sidebarLoginBox").classList.add("hidden");
  document.getElementById("sidebarUserBox").classList.remove("hidden");
  document.getElementById("unauthBanner").classList.add("hidden");
  document.getElementById("authedContent").classList.remove("hidden");
  document.querySelectorAll(".auth-only").forEach((el) => el.classList.remove("hidden"));
  loadAll();
}

function fmtBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function renderBarChart(containerId, labels, seriesA, seriesB = null, unit = "") {
  const el = document.getElementById(containerId);
  if (!labels.length) {
    el.innerHTML = '<span class="muted">No run metrics recorded yet.</span>';
    return;
  }
  const w = 440;
  const h = 140;
  const padL = 32;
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
    bars += `<rect x="${x0}" y="${12 + plotH - hA}" width="${barW}" height="${hA}" rx="2" fill="#93c5fd"><title>${lbl}: ${seriesA[i]}${unit}</title></rect>`;
    if (seriesB) {
      const hB = (seriesB[i] / maxVal) * plotH;
      bars += `<rect x="${x0 + barW + 2}" y="${12 + plotH - hB}" width="${barW}" height="${hB}" rx="2" fill="#1d4ed8"><title>${lbl}: ${seriesB[i]}${unit}</title></rect>`;
    }
    bars += `<text x="${padL + i * step + step / 2}" y="${h - 5}" text-anchor="middle" font-size="10" fill="#64748b">${lbl}</text>`;
  });

  el.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="140">
      <line x1="${padL}" y1="${12 + plotH}" x2="${w - 10}" y2="${12 + plotH}" stroke="rgba(255,255,255,0.12)" />
      <text x="${padL - 4}" y="18" text-anchor="end" font-size="10" fill="#8b95a7">${Math.round(maxVal)}${unit}</text>
      <text x="${padL - 4}" y="${12 + plotH}" text-anchor="end" font-size="10" fill="#8b95a7">0</text>
      ${bars}
    </svg>
  `;
}

async function loadOverview() {
  const resp = await apiFetch("/api/v1/monitoring/overview");
  const data = await resp.json();
  document.getElementById("kpiSources").textContent = `${data.active_sources} / ${data.total_sources}`;
  document.getElementById("kpiSuccessRate").textContent = `${data.success_rate_pct}%`;
  document.getElementById("kpiRunsSub").textContent = `${data.completed_runs} completed, ${data.failed_runs} failed`;
  document.getElementById("kpiItems").textContent = `${data.valid_items}`;
  document.getElementById("kpiAnomaliesSub").textContent = `${data.anomalies_detected} anomalies flagged`;
  document.getElementById("kpiBandwidth").textContent = `${data.total_bandwidth_mb} MB`;
  document.getElementById("kpiProxies").textContent = `${data.healthy_proxies} / ${data.total_proxies}`;
}

async function loadRuns() {
  const resp = await apiFetch(`/api/v1/monitoring/runs?page=${state.runsPage}&page_size=10`);
  const data = await resp.json();
  const tbody = document.getElementById("runsTableBody");
  tbody.innerHTML = "";

  const onboarding = document.getElementById("emptyOnboarding");
  if (data.total === 0) {
    onboarding.classList.remove("hidden");
  } else {
    onboarding.classList.add("hidden");
  }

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

  for (const r of data.items) {
    const badgeCls = r.status === "completed" ? "badge-ok" : r.status === "failed" ? "badge-bad" : "badge-warn";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>#${r.id}</strong></td>
      <td>${r.source_name || r.source_id}</td>
      <td><span class="badge ${badgeCls}" title="${r.error_message || ""}">${r.status}</span></td>
      <td>${r.pages_crawled}</td>
      <td>${r.items_valid} / ${r.items_extracted}</td>
      <td>${r.items_deduplicated}</td>
      <td>${r.anomalies_detected}</td>
      <td>${r.changes_detected}</td>
      <td>${fmtBytes(r.bytes_downloaded)}</td>
      <td>${r.duration_ms != null ? r.duration_ms + " ms" : "-"}</td>
      <td>${r.layout_drift_detected ? '<span class="badge badge-warn">Drift</span>' : "No"}</td>
    `;
    tbody.appendChild(tr);
  }

  document.getElementById("runsPageInfo").textContent = `Page ${data.page} of ${data.pages} (${data.total} runs)`;
  document.getElementById("runsPrevBtn").disabled = data.page <= 1;
  document.getElementById("runsNextBtn").disabled = data.page >= data.pages;
}

async function loadSources() {
  const resp = await apiFetch("/api/v1/sources");
  const sources = await resp.json();
  const tbody = document.getElementById("sourcesTableBody");
  tbody.innerHTML = "";

  const itemFilter = document.getElementById("itemSourceFilter");
  const changeFilter = document.getElementById("changeSourceFilter");
  const prevItemVal = itemFilter.value;
  const prevChangeVal = changeFilter.value;
  itemFilter.innerHTML = '<option value="">All sources</option>';
  changeFilter.innerHTML = '<option value="">All sources</option>';

  for (const s of sources) {
    itemFilter.insertAdjacentHTML("beforeend", `<option value="${s.id}">${s.name}</option>`);
    changeFilter.insertAdjacentHTML("beforeend", `<option value="${s.id}">${s.name}</option>`);

    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${s.id}</td>
      <td><strong>${s.name}</strong><br><span class="muted">${s.base_url}</span></td>
      <td><span class="badge ${s.engine === "playwright" ? "badge-info" : "badge-ok"}">${s.engine}</span></td>
      <td>${s.schedule_minutes > 0 ? s.schedule_minutes + "m" : "Manual"}</td>
      <td>${s.respect_robots_txt ? "Yes" : "No"}</td>
      <td><code>${s.last_dom_fingerprint || "-"}</code></td>
      <td>
        <button class="btn btn-primary" onclick="triggerRun(${s.id}, this)">Run Now</button>
        <button class="btn btn-danger" onclick="deleteSource(${s.id})">Delete</button>
      </td>
    `;
    tbody.appendChild(tr);
  }
  itemFilter.value = prevItemVal;
  changeFilter.value = prevChangeVal;
}

window.triggerRun = async function (sourceId, btn) {
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Running...";
  }
  try {
    const resp = await apiFetch(`/api/v1/sources/${sourceId}/run?inline=true`, { method: "POST" });
    const run = await resp.json();
    showToast(`Run #${run.id} ${run.status}: ${run.items_valid} valid items`);
    await loadAll();
  } catch (err) {
    showToast("Crawl execution failed", true);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Run Now";
    }
  }
};

window.deleteSource = async function (sourceId) {
  await apiFetch(`/api/v1/sources/${sourceId}`, { method: "DELETE" });
  showToast("Source deleted");
  await loadAll();
};

function buildItemQueryParams() {
  const params = new URLSearchParams();
  const sourceId = document.getElementById("itemSourceFilter").value;
  const search = document.getElementById("itemSearch").value.trim();
  const minP = document.getElementById("itemMinPrice").value;
  const maxP = document.getElementById("itemMaxPrice").value;
  const anom = document.getElementById("itemAnomalyOnly").checked;
  if (sourceId) params.set("source_id", sourceId);
  if (search) params.set("search", search);
  if (minP) params.set("min_price", minP);
  if (maxP) params.set("max_price", maxP);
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

async function downloadExport(format) {
  const params = buildItemQueryParams();
  params.set("format", format);
  const resp = await apiFetch(`/api/v1/exports/items?${params.toString()}`);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `dataharvest_items.${format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast(`Exported ${format.toUpperCase()} dataset`);
}

async function loadChanges() {
  const params = new URLSearchParams({
    page: String(state.changesPage),
    page_size: "25",
  });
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
      c.change_type === "new"
        ? "badge-ok"
        : c.change_type === "removed" || c.change_type === "layout_drift"
        ? "badge-bad"
        : "badge-warn";
    const deltaText =
      c.price_delta != null
        ? `${c.price_delta} (${c.price_pct_change}%)`
        : c.similarity_score != null
        ? `sim=${c.similarity_score}`
        : "-";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${new Date(c.detected_at).toLocaleString()}</td>
      <td><span class="badge ${badgeCls}">${c.change_type}</span></td>
      <td class="muted"><code>${c.item_key.slice(0, 12)}</code></td>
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

async function loadProxies() {
  const resp = await apiFetch("/api/v1/proxies");
  const proxies = await resp.json();
  const tbody = document.getElementById("proxiesTableBody");
  tbody.innerHTML = "";
  for (const p of proxies) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${p.label}</strong></td>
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
    loadProxies(),
    loadApiKeys(),
  ]);
  document.getElementById("lastUpdated").textContent = `Last synced: ${new Date().toLocaleTimeString()}`;
}

function applyPreset(kind) {
  if (kind === "books") {
    document.getElementById("srcName").value = "Books to Scrape (Static)";
    document.getElementById("srcBaseUrl").value = "https://books.toscrape.com/";
    document.getElementById("srcEngine").value = "static";
    document.getElementById("srcItemSelector").value = "article.product_pod";
    document.getElementById("srcPaginationSelector").value = "li.next a";
    document.getElementById("srcFieldSelectors").value = JSON.stringify({
      title: ["h3 a::attr(title)", "h3 a"],
      price: [".price_color"],
      url: ["h3 a::attr(href)"],
    });
  } else {
    document.getElementById("srcName").value = "Quotes JS (Playwright)";
    document.getElementById("srcBaseUrl").value = "https://quotes.toscrape.com/js/";
    document.getElementById("srcEngine").value = "playwright";
    document.getElementById("srcItemSelector").value = "div.quote";
    document.getElementById("srcPaginationSelector").value = "li.next a";
    document.getElementById("srcFieldSelectors").value = JSON.stringify({
      title: ["span.text"],
      description: ["small.author"],
    });
  }
}

async function seedAndRunSandbox(kind) {
  const payload =
    kind === "books"
      ? {
          name: "Books to Scrape (Static)",
          base_url: "https://books.toscrape.com/",
          engine: "static",
          item_selector: "article.product_pod",
          pagination_selector: "li.next a",
          max_pages: 2,
          schedule_minutes: 60,
          throttle_seconds: 1.0,
          respect_robots_txt: true,
          field_selectors: {
            title: ["h3 a::attr(title)", "h3 a"],
            price: [".price_color"],
            url: ["h3 a::attr(href)"],
          },
        }
      : {
          name: "Quotes JS (Playwright)",
          base_url: "https://quotes.toscrape.com/js/",
          engine: "playwright",
          item_selector: "div.quote",
          pagination_selector: "li.next a",
          max_pages: 1,
          schedule_minutes: 60,
          throttle_seconds: 1.0,
          respect_robots_txt: true,
          field_selectors: {
            title: ["span.text"],
            description: ["small.author"],
          },
        };

  const resp = await apiFetch("/api/v1/sources", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json();
    showToast(err.detail || "Could not create sandbox source", true);
    return;
  }
  const src = await resp.json();
  showToast(`Created "${src.name}", starting crawl...`);
  await window.triggerRun(src.id, null);
}

function stopAutoRefresh() {
  if (state.autoRefreshTimer) {
    clearInterval(state.autoRefreshTimer);
    state.autoRefreshTimer = null;
  }
}

document.getElementById("autoRefreshToggle").addEventListener("change", (e) => {
  stopAutoRefresh();
  if (e.target.checked) {
    state.autoRefreshTimer = setInterval(loadAll, 15000);
  }
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("loginError");
  errEl.classList.add("hidden");
  const resp = await fetch("/api/v1/auth/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: document.getElementById("loginUsername").value,
      password: document.getElementById("loginPassword").value,
    }),
  });
  if (!resp.ok) {
    errEl.textContent = "Invalid username or password.";
    errEl.classList.remove("hidden");
    return;
  }
  const data = await resp.json();
  localStorage.setItem(TOKEN_KEY, data.access_token);
  showDashboard();
});

document.getElementById("logoutBtn").addEventListener("click", () => {
  localStorage.removeItem(TOKEN_KEY);
  showLogin();
});

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
    btn.classList.add("active");
    document.getElementById("pageTitle").textContent = btn.textContent.trim();
    document.getElementById(`tab-${btn.dataset.tab}`).classList.remove("hidden");
  });
});

document.getElementById("sourceForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  let fieldSelectors;
  try {
    fieldSelectors = JSON.parse(document.getElementById("srcFieldSelectors").value);
  } catch {
    showToast("Field selectors must be valid JSON", true);
    return;
  }
  const payload = {
    name: document.getElementById("srcName").value.trim(),
    base_url: document.getElementById("srcBaseUrl").value.trim(),
    engine: document.getElementById("srcEngine").value,
    item_selector: document.getElementById("srcItemSelector").value.trim(),
    pagination_selector: document.getElementById("srcPaginationSelector").value.trim() || null,
    max_pages: Number(document.getElementById("srcMaxPages").value),
    schedule_minutes: Number(document.getElementById("srcSchedule").value),
    throttle_seconds: Number(document.getElementById("srcThrottle").value),
    respect_robots_txt: document.getElementById("srcRobots").checked,
    field_selectors: fieldSelectors,
  };
  const resp = await apiFetch("/api/v1/sources", { method: "POST", body: JSON.stringify(payload) });
  if (!resp.ok) {
    const err = await resp.json();
    showToast(err.detail || "Failed to create source", true);
    return;
  }
  showToast("Crawl source saved");
  e.target.reset();
  applyPreset("books");
  await loadAll();
});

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

document.getElementById("globalRefreshBtn").addEventListener("click", loadAll);
document.getElementById("togglePasswordBtn").addEventListener("click", () => {
  const input = document.getElementById("loginPassword");
  input.type = input.type === "password" ? "text" : "password";
});
document.getElementById("quickNewSourceBtn").addEventListener("click", () => {
  const sourcesTabBtn = document.querySelector('.nav-item[data-tab="sources"]');
  if (sourcesTabBtn) sourcesTabBtn.click();
});
document.getElementById("presetBooksBtn").addEventListener("click", () => applyPreset("books"));
document.getElementById("presetQuotesBtn").addEventListener("click", () => applyPreset("quotes"));
document.getElementById("seedBooksBtn").addEventListener("click", () => seedAndRunSandbox("books"));
document.getElementById("seedQuotesJsBtn").addEventListener("click", () => seedAndRunSandbox("quotes"));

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
  if (state.runsPage > 1) {
    state.runsPage -= 1;
    loadRuns();
  }
});
document.getElementById("runsNextBtn").addEventListener("click", () => {
  state.runsPage += 1;
  loadRuns();
});
document.getElementById("itemsPrevBtn").addEventListener("click", () => {
  if (state.itemsPage > 1) {
    state.itemsPage -= 1;
    loadItems();
  }
});
document.getElementById("itemsNextBtn").addEventListener("click", () => {
  state.itemsPage += 1;
  loadItems();
});
document.getElementById("changesPrevBtn").addEventListener("click", () => {
  if (state.changesPage > 1) {
    state.changesPage -= 1;
    loadChanges();
  }
});
document.getElementById("changesNextBtn").addEventListener("click", () => {
  state.changesPage += 1;
  loadChanges();
});
document.getElementById("exportCsvBtn").addEventListener("click", () => downloadExport("csv"));
document.getElementById("exportJsonBtn").addEventListener("click", () => downloadExport("json"));

if (getToken()) {
  showDashboard();
} else {
  showLogin();
}
