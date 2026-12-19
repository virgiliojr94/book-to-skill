const state = {
  lang: window.detectDefaultLang ? window.detectDefaultLang() : "pt-BR",
  books: [],
  selectedBookPath: "",
  inspection: null,
  activeJobId: null,
  activeJobSlug: null,
  eventSource: null,
  skills: [],
  skillFilter: "",
  activeSkillSlug: null,
  activeFilePath: null,
  editorMode: "preview", // "preview" | "edit"
  chatSkillSlug: null,
  chatOpen: false,
  chatHistoryBySkill: {},
  environment: null,
  oauthSessionId: null,
  oauthPollTimer: null,
};

const $ = (id) => document.getElementById(id);

// --- Access token -----------------------------------------------------------
// The server prints http://127.0.0.1:<port>/#token=... at startup. The fragment
// is read once, kept in localStorage and removed from the address bar.
const TOKEN_KEY = "b2s_token";

function bootstrapToken() {
  const match = window.location.hash.match(/token=([A-Za-z0-9_\-]+)/);
  if (match) {
    localStorage.setItem(TOKEN_KEY, match[1]);
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }
}

function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

function askForToken() {
  const value = window.prompt(t("promptToken"));
  if (value && value.trim()) {
    localStorage.setItem(TOKEN_KEY, value.trim().replace(/^.*token=/, ""));
    return true;
  }
  return false;
}

function withToken(url) {
  // Only for GET requests the browser makes itself (EventSource, downloads).
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(getToken())}`;
}

function t(key, vars = {}) {
  const dict = (window.UI_TRANSLATIONS && window.UI_TRANSLATIONS[state.lang]) || window.UI_TRANSLATIONS["pt-BR"];
  let text = dict[key] || window.UI_TRANSLATIONS["pt-BR"][key] || key;
  for (const [k, v] of Object.entries(vars)) {
    text = text.replaceAll(`{${k}}`, String(v));
  }
  return text;
}

function applyLanguage(lang) {
  if (!window.UI_TRANSLATIONS[lang]) lang = "pt-BR";
  state.lang = lang;
  localStorage.setItem("b2s_ui_lang", lang);
  document.documentElement.lang = lang;

  // Sincroniza idioma padrão de saída da Skill com o idioma escolhido na UI
  if ($("languageInput")) {
    $("languageInput").value = lang;
  }

  document.querySelectorAll(".lang-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.lang === lang);
  });

  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    if (key) el.textContent = t(key);
  });

  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    const key = el.dataset.i18nPlaceholder;
    if (key) el.placeholder = t(key);
  });

  if ($("optGroupAgents")) $("optGroupAgents").label = t("optGroupAgents");

  // Re-renderiza blocos dinâmicos
  renderAccountsStatus();
  updateRunnerFields();
  renderBooksSelect(state.selectedBookPath);
  renderSkillsList();
  renderChatSkillSelect();
  renderSkillChat();
}

function showToast(msg, type = "info") {
  const el = $("toast");
  const prefix = type === "success" ? "✓ " : type === "error" ? "⚠ " : type === "warn" ? "ℹ " : "";
  el.textContent = prefix + msg;
  el.className = `toast toast-${type}`;
  clearTimeout(showToast._t);
  const duration = type === "error" ? 6000 : 3800;
  showToast._t = setTimeout(() => el.classList.add("hidden"), duration);
}

function showPipelineAlert(type, title, text, showAccountsBtn = false) {
  const banner = $("pipelineAlert");
  banner.className = `alert-banner alert-${type}`;
  $("pipelineAlertTitle").textContent = title;
  $("pipelineAlertText").textContent = text;
  $("btnAlertAccounts").classList.toggle("hidden", !showAccountsBtn);
}

function hidePipelineAlert() {
  $("pipelineAlert").classList.add("hidden");
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function renderSimpleMarkdown(md) {
  if (!md) return "";
  if (state.activeFilePath && state.activeFilePath.endsWith(".json")) {
    return `<pre><code>${escapeHtml(md)}</code></pre>`;
  }

  const formatInline = (text) =>
    text
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");

  // Protege blocos de código cercados por ```
  const codeBlocks = [];
  let src = escapeHtml(md).replace(/```[\w-]*\n([\s\S]*?)```/g, (_, code) => {
    const idx = codeBlocks.push(`<pre><code>${code}</code></pre>`) - 1;
    return `\n@@CODEBLOCK_${idx}@@\n`;
  });

  const lines = src.split(/\r?\n/);
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    if (/^@@CODEBLOCK_\d+@@$/.test(trimmed)) {
      const idx = Number(trimmed.replace(/\D/g, ""));
      out.push(codeBlocks[idx]);
      i++;
      continue;
    }

    // Linha horizontal
    if (/^[-*_]{3,}$/.test(trimmed)) {
      out.push("<hr>");
      i++;
      continue;
    }

    // Cabeçalhos H1..H4
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      const level = hMatch[1].length;
      out.push(`<h${level}>${formatInline(hMatch[2])}</h${level}>`);
      i++;
      continue;
    }

    // Tabela Markdown (header + linha separadora |---|)
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1].trim())
    ) {
      const parseRow = (rowStr) =>
        rowStr
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => formatInline(c.trim()));

      const headers = parseRow(trimmed);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        bodyRows.push(parseRow(lines[i]));
        i++;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${bodyRows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody>`;
      out.push(`<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`);
      continue;
    }

    // Blockquote
    if (trimmed.startsWith("&gt; ")) {
      const quoteLines = [];
      while (i < lines.length && lines[i].trim().startsWith("&gt; ")) {
        quoteLines.push(formatInline(lines[i].trim().slice(5)));
        i++;
      }
      out.push(`<blockquote>${quoteLines.join("<br>")}</blockquote>`);
      continue;
    }

    // Lista não ordenada (- ou *)
    if (/^[-*]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^[-*]\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Lista ordenada (1. ...)
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${formatInline(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Parágrafo normal
    const para = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+|&gt;\s|@@CODEBLOCK_|[-*_]{3,}$)/.test(lines[i].trim()) &&
      !(lines[i].trim().includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*\|/.test(lines[i + 1].trim()))
    ) {
      para.push(formatInline(lines[i].trim()));
      i++;
    }
    out.push(`<p>${para.join("<br>")}</p>`);
  }

  return out.join("\n");
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("b2s_theme", theme);
  $("iconSun").classList.toggle("hidden", theme === "light");
  $("iconMoon").classList.toggle("hidden", theme !== "light");
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
}

async function fetchJson(url, options = {}, retried = false) {
  const headers = { ...(options.headers || {}), "X-B2S-Token": getToken() };
  const resp = await fetch(url, { ...options, headers });
  if (resp.status === 401 && !retried && askForToken()) {
    return fetchJson(url, options, true);
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      detail = err.detail || detail;
    } catch {}
    throw new Error(detail);
  }
  return resp.json();
}

async function loadHealth() {
  try {
    const data = await fetchJson("/api/health");
    state.environment = data.environment || null;
    renderAccountsStatus();
    updateRunnerFields();
  } catch {
    showToast(t("toastServerErr"), "error");
  }
}

function renderAccountsStatus() {
  const env = state.environment;
  if (!env) return;

  const clis = env.clis || {};
  const apis = env.api_keys_configured || {};

  const oauthProviders = [
    {
      id: "claude",
      name: "Claude",
      subtitle: t("subClaude"),
      connected: Boolean(clis.cli_claude?.authenticated),
      available: Boolean(clis.cli_claude?.available),
    },
    {
      id: "codex",
      name: "ChatGPT / Codex",
      subtitle: t("subCodex"),
      connected: Boolean(clis.cli_codex?.authenticated),
      available: Boolean(clis.cli_codex?.available),
    },
  ];

  const connectedTotal =
    oauthProviders.filter((p) => p.connected).length +
    ["gemini", "groq", "anthropic", "openai"].filter((k) => apis[k]).length;

  $("accountsBadge").textContent = String(connectedTotal);
  $("accountsDot").classList.toggle("ok", connectedTotal > 0);

  const grid = $("oauthAccountsGrid");
  grid.innerHTML = "";
  for (const p of oauthProviders) {
    const card = document.createElement("div");
    card.className = "account-card";
    const statusLabel = p.connected
      ? t("statusConnected")
      : p.available
        ? t("statusDisconnected")
        : t("statusUnavailable");
    const statusCls = p.connected ? "connected" : p.available ? "warn" : "";
    const shortName = p.name.split(" ")[0];
    const actionBtn = p.connected
      ? `<button type="button" class="btn btn-ghost btn-sm" data-oauth-logout="${p.id}">${escapeHtml(t("btnDisconnect"))}</button>`
      : `<button type="button" class="btn btn-primary btn-sm" data-oauth-connect="${p.id}" ${p.available ? "" : "disabled"}>${escapeHtml(t("btnConnectWith", { name: shortName }))}</button>`;

    card.innerHTML = `
      <div class="account-card-top">
        <strong>${escapeHtml(p.name)}</strong>
        <span class="account-status ${statusCls}">${escapeHtml(statusLabel)}</span>
      </div>
      <span class="muted">${escapeHtml(p.subtitle)}</span>
      <div style="margin-top: 6px;">${actionBtn}</div>
    `;
    grid.appendChild(card);
  }

  grid.querySelectorAll("[data-oauth-connect]").forEach((btn) => {
    btn.addEventListener("click", () => startOAuthFlow(btn.dataset.oauthConnect));
  });
  grid.querySelectorAll("[data-oauth-logout]").forEach((btn) => {
    btn.addEventListener("click", () => logoutProvider(btn.dataset.oauthLogout));
  });

  const updateKeyBadge = (elId, configured) => {
    const el = $(elId);
    if (!el) return;
    el.textContent = configured ? t("statusKeyConnected") : t("statusKeyNotSet");
    el.className = `account-status ${configured ? "connected" : ""}`;
  };
  updateKeyBadge("statusKeyGemini", Boolean(apis.gemini));
  updateKeyBadge("statusKeyGroq", Boolean(apis.groq));
  updateKeyBadge("statusKeyAnthropic", Boolean(apis.anthropic));
  updateKeyBadge("statusKeyOpenai", Boolean(apis.openai));
}

async function startOAuthFlow(provider) {
  stopOAuthPolling();
  const box = $("oauthFlowBox");
  box.classList.remove("hidden");
  const nameMap = { claude: "Claude", codex: "ChatGPT", gemini: "Google Gemini" };
  $("oauthFlowTitle").textContent = t("connectingProvider", { name: nameMap[provider] || provider });
  $("oauthFlowMessage").textContent = t("generatingLoginLink");
  $("oauthDeviceCodeWrap").classList.add("hidden");
  $("oauthLinkWrap").classList.add("hidden");
  $("oauthCodeInputWrap").classList.add("hidden");
  $("oauthCodeInput").value = "";

  try {
    const session = await fetchJson("/api/auth/oauth/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, ui_language: state.lang }),
    });
    state.oauthSessionId = session.id;
    renderOAuthSession(session);
    state.oauthPollTimer = setInterval(pollOAuthSession, 1200);
  } catch (err) {
    $("oauthFlowMessage").textContent = err.message;
    showToast(err.message, "error");
  }
}

function stopOAuthPolling() {
  if (state.oauthPollTimer) {
    clearInterval(state.oauthPollTimer);
    state.oauthPollTimer = null;
  }
}

async function pollOAuthSession() {
  if (!state.oauthSessionId) return;
  try {
    const session = await fetchJson(`/api/auth/oauth/${state.oauthSessionId}`);
    renderOAuthSession(session);
    if (session.status === "completed") {
      stopOAuthPolling();
      showToast(t("toastOauthConnected"), "success");
      await loadHealth();
      setTimeout(() => $("oauthFlowBox").classList.add("hidden"), 1500);
    } else if (session.status === "failed") {
      stopOAuthPolling();
    }
  } catch {
    stopOAuthPolling();
  }
}

function renderOAuthSession(session) {
  $("oauthFlowMessage").textContent = session.message || "";

  if (session.auth_url) {
    const link = $("oauthAuthLink");
    link.href = session.auth_url;
    $("oauthLinkWrap").classList.remove("hidden");
  }

  if (session.device_code) {
    $("oauthDeviceCode").textContent = session.device_code;
    $("oauthDeviceCodeWrap").classList.remove("hidden");
  }

  if (session.needs_code_input && session.auth_url && session.status === "waiting_browser") {
    $("oauthCodeInputWrap").classList.remove("hidden");
  }
}

async function submitOAuthCode() {
  if (!state.oauthSessionId) return;
  const code = $("oauthCodeInput").value.trim();
  if (!code) {
    showToast(t("toastPasteCode"), "warn");
    return;
  }
  const btn = $("btnSubmitOAuthCode");
  btn.disabled = true;
  try {
    const session = await fetchJson(`/api/auth/oauth/${state.oauthSessionId}/code`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    });
    renderOAuthSession(session);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

async function logoutProvider(provider) {
  await fetchJson("/api/auth/logout", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, ui_language: state.lang }),
  });
  showToast(t("toastLoggedOut"), "info");
  await loadHealth();
}

async function saveApiKey(provider) {
  const inputMap = {
    gemini: "saveKeyGemini",
    groq: "saveKeyGroq",
    anthropic: "saveKeyAnthropic",
    openai: "saveKeyOpenai",
  };
  const input = $(inputMap[provider]);
  const value = input.value.trim();
  try {
    await fetchJson("/api/auth/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider, value, ui_language: state.lang }),
    });
    input.value = "";
    showToast(value ? t("toastKeySaved") : t("toastKeyRemoved"), "success");
    await loadHealth();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderBooksSelect(selectPath = null) {
  const select = $("bookSelect");
  if (!select) return;
  select.innerHTML = `<option value="">${escapeHtml(t("selectBookCount", { count: state.books.length }))}</option>`;

  for (const item of state.books) {
    const opt = document.createElement("option");
    opt.value = item.path;
    const kb = Math.max(1, Math.round(item.size_bytes / 1024));
    opt.textContent = `${item.name} (${kb} KB)`;
    select.appendChild(opt);
  }

  if (selectPath) {
    select.value = selectPath;
    onBookSelected(selectPath);
  }
}

async function loadBooks(selectPath = null) {
  const data = await fetchJson("/api/books");
  state.books = data.items || [];
  renderBooksSelect(selectPath);
}

function onBookSelected(path) {
  state.selectedBookPath = path || "";
  const hasBook = Boolean(state.selectedBookPath);
  $("btnInspect").disabled = !hasBook;
  $("btnGenerate").disabled = !hasBook;

  if (hasBook) {
    const item = state.books.find((b) => b.path === path);
    if (item && !$("slugInput").value) {
      $("slugInput").value = item.name
        .replace(/\.[^.]+$/, "")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "");
    }
  }
}

async function uploadFile(file) {
  const formData = new FormData();
  formData.append("file", file);
  showToast(t("toastUploading", { name: file.name }), "info");
  try {
    const uploaded = await fetchJson("/api/upload", {
      method: "POST",
      body: formData,
    });
    await loadBooks(uploaded.path);
    $("slugInput").value = uploaded.name
      .replace(/\.[^.]+$/, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-");
    showToast(t("toastUploaded", { name: uploaded.name }), "success");
    await inspectSelectedBook();
  } catch (err) {
    showToast(t("toastUploadErr", { error: err.message }), "error");
  }
}

async function inspectSelectedBook() {
  if (!state.selectedBookPath) return;
  const btn = $("btnInspect");
  btn.disabled = true;
  btn.querySelector("span").textContent = t("btnReading");

  try {
    const data = await fetchJson("/api/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_path: state.selectedBookPath,
        extraction_mode: $("extractionMode").value,
        ui_language: state.lang,
      }),
    });

    state.inspection = data;
    $("slugInput").value = data.suggested_slug;
    $("inspectTitle").textContent = data.source_name;
    $("inspectMeta").textContent = data.chapters.length
      ? t("chaptersFound", { count: data.chapters.length })
      : t("noChapterRanges");

    const list = $("chaptersList");
    list.innerHTML = "";
    for (const ch of data.chapters) {
      const row = document.createElement("label");
      row.className = "chapter-item";
      row.innerHTML = `
        <input type="checkbox" class="chapter-check" value="${ch.index}" checked />
        <span>${ch.index}. ${escapeHtml(ch.title)}</span>
        <span class="chapter-meta">${ch.start_page ? `p. ${ch.start_page}` : ""}</span>
      `;
      list.appendChild(row);
    }

    $("inspectionBox").classList.remove("hidden");
  } catch (err) {
    showToast(t("toastReadErr", { error: err.message }), "error");
  } finally {
    btn.disabled = false;
    btn.querySelector("span").textContent = t("btnViewChapters");
  }
}

function fillModelSelect(select, list, defaultLabel) {
  const previous = select.value;
  select.innerHTML = "";
  const def = document.createElement("option");
  def.value = "";
  def.textContent = defaultLabel;
  select.appendChild(def);
  for (const m of list.models || []) {
    const opt = document.createElement("option");
    opt.value = m.id;
    const name = m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id;
    const parts = [name];
    if (m.tier) parts.push(t(`tier_${m.tier}`));
    if (list.billing === "api_key" && m.cost_input != null && m.cost_output != null) {
      parts.push(t("modelPrice", { input: m.cost_input, output: m.cost_output }));
    }
    opt.textContent = parts.join(" · ");
    select.appendChild(opt);
  }
  if ([...select.options].some((o) => o.value === previous)) select.value = previous;
}

function describeModelSource(list) {
  let text = t(`modelSource_${list.source}`);
  if (list.error) text += ` ${t("modelSourceError", { error: list.error })}`;
  if (list.prices_from && list.billing === "api_key") text += ` ${t("modelPricesFrom")}`;
  return text;
}

async function renderModelOptions(refresh = false) {
  const select = $("modelSelect");
  if (!select) return;
  const mode = $("runnerMode").value;
  $("modelSource").textContent = t("modelLoading");
  try {
    const list = await fetchJson(`/api/models?agent=${encodeURIComponent(mode)}${refresh ? "&refresh=true" : ""}`);
    if ($("runnerMode").value !== mode) return;
    fillModelSelect(select, list, t("modelDefault"));
    $("modelSource").textContent = describeModelSource(list);
    $("modelHint").textContent = list.billing === "api_key" ? t("modelHintApi") : t("modelHintLogin");
  } catch (err) {
    $("modelSource").textContent = t("modelSourceError", { error: err.message });
  }
}

async function renderChatModelOptions() {
  const select = $("chatModelSelect");
  const provider = $("chatProviderSelect").value;
  select.classList.toggle("hidden", !provider);
  if (!provider) return;
  try {
    const list = await fetchJson(`/api/models?provider=${encodeURIComponent(provider)}`);
    fillModelSelect(select, list, list.error ? t("modelSourceError", { error: list.error }) : t("modelDefault"));
  } catch (err) {
    select.innerHTML = `<option value="">${escapeHtml(t("modelSourceError", { error: err.message }))}</option>`;
  }
}

function updateRunnerFields() {
  const mode = $("runnerMode").value;
  renderModelOptions();

  const hint = $("runnerStatusHint");
  const env = state.environment;
  if (!env) {
    hint.textContent = "";
    return;
  }

  const clis = env.clis || {};
  let ok = false;
  let text = "";

  if (mode === "cli_claude") {
    ok = Boolean(clis.cli_claude?.authenticated);
    text = ok ? t("hintClaudeOk") : t("hintClaudeWarn");
  } else if (mode === "cli_codex") {
    ok = Boolean(clis.cli_codex?.authenticated);
    text = ok ? t("hintCodexOk") : t("hintCodexWarn");
  } else if (mode === "cli_gemini") {
    ok = Boolean(clis.cli_gemini?.authenticated);
    text = ok ? t("hintGeminiOk") : t("hintGeminiWarn");
  }

  hint.textContent = text;
  hint.className = `field-hint ${ok ? "ok" : "warn"}`;
}

function updateStepper(stage, status) {
  const order = ["extract", "distill", "validate", "library"];
  const currentIndex = stage === "done" ? order.length : order.indexOf(stage);

  document.querySelectorAll("#stepper .step").forEach((el) => {
    const idx = order.indexOf(el.dataset.stage);
    el.classList.remove("active", "done");
    if (status === "completed" || idx < currentIndex) {
      el.classList.add("done");
    } else if (idx === currentIndex && status === "running") {
      el.classList.add("active");
    }
  });
}

function setProgress(pct) {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  $("progressBar").style.width = `${clamped}%`;
  $("progressLabel").textContent = `${clamped}%`;
}

function toggleJobButtons(status) {
  const running = status === "running" || status === "queued";
  $("btnCancelJob").classList.toggle("hidden", !running);
  $("btnOpenGeneratedSkill").classList.toggle("hidden", status !== "completed");
  const badge = $("jobBadge");
  badge.classList.toggle("hidden", !running);
  badge.textContent = running ? "1" : "0";
}

function connectJobStream(jobId) {
  if (state.eventSource) state.eventSource.close();
  const es = new EventSource(withToken(`/api/jobs/${jobId}/stream`));
  state.eventSource = es;

  es.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") {
      const job = msg.data;
      $("pipelineTitle").textContent = t("generatingTitle", { slug: job.slug });
      $("pipelineSubtitle").textContent = job.status === "running" ? t("processingBook") : job.status;
      setProgress(job.progress);
      $("logOutput").textContent = (job.logs || []).join("\n") || t("terminalWaiting");
      updateStepper(job.stage, job.status);
      toggleJobButtons(job.status);
    } else if (msg.type === "log") {
      const logEl = $("logOutput");
      logEl.textContent += (logEl.textContent ? "\n" : "") + msg.data.line;
      logEl.scrollTop = logEl.scrollHeight;
    } else if (msg.type === "status") {
      setProgress(msg.data.progress);
      updateStepper(msg.data.stage, msg.data.status);
      toggleJobButtons(msg.data.status);
    } else if (msg.type === "done") {
      const job = msg.data;
      state.activeJobSlug = job.slug;
      setProgress(job.progress);
      updateStepper(job.stage, job.status);
      toggleJobButtons(job.status);
      es.close();

      if (job.status === "completed") {
        $("pipelineSubtitle").textContent = t("doneRedirectSub");
        showPipelineAlert(
          "success",
          t("doneAlertTitle"),
          t("doneAlertText", { slug: job.slug }),
          false
        );
        showToast(t("toastSkillDone", { slug: job.slug }), "success");
        loadSkills().then(async () => {
          setTimeout(async () => {
            switchTab("skills");
            if (job.slug) await selectSkill(job.slug);
          }, 700);
        });
      } else if (job.status === "failed") {
        const errText = job.error || t("failDefault");
        if (job.quality) renderQuality(job.quality, $("qualityPanel"));
        const needsAccount = /conta|chave|account|key|clave|cuenta|autenticada|signed in|conectada/i.test(errText);
        $("pipelineSubtitle").textContent = t("failSub");
        showPipelineAlert("error", t("failAlertTitle"), errText, needsAccount);
        showToast(errText, "error");
      } else if (job.status === "cancelled") {
        $("pipelineSubtitle").textContent = t("cancelSub");
        showPipelineAlert("warn", t("cancelAlertTitle"), t("cancelAlertText"), false);
      }
    }
  };
}

async function startGeneration(ev) {
  ev.preventDefault();
  if (!state.selectedBookPath) {
    showToast(t("toastPickBookFirst"), "warn");
    return;
  }

  const mode = $("runnerMode").value;
  const env = state.environment;
  if (env) {
    const clis = env.clis || {};
    if (mode === "cli_claude" && !clis.cli_claude?.authenticated) {
      showToast(t("toastNeedClaude"), "warn");
      openAccountsModal();
      return;
    }
    if (mode === "cli_codex" && !clis.cli_codex?.authenticated) {
      showToast(t("toastNeedCodex"), "warn");
      openAccountsModal();
      return;
    }
    if (mode === "cli_gemini" && !clis.cli_gemini?.authenticated) {
      showToast(t("toastNeedGemini"), "warn");
      openAccountsModal();
      return;
    }
  }

  const btn = $("btnGenerate");
  btn.disabled = true;
  hidePipelineAlert();

  const selectedChapters = Array.from(document.querySelectorAll(".chapter-check:checked")).map(
    (el) => Number(el.value)
  );

  const payload = {
    source_path: state.selectedBookPath,
    slug: $("slugInput").value.trim(),
    runner_mode: mode,
    extraction_mode: $("extractionMode").value,
    language: $("languageInput").value,
    ui_language: state.lang,
    selected_chapters: selectedChapters.length ? selectedChapters : null,
    purpose: $("purposeInput").value.trim(),
    depth: $("depthInput").value,
    model: $("modelCustomInput").value.trim() || $("modelSelect").value,
  };

  try {
    const job = await fetchJson("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.activeJobId = job.id;
    state.activeJobSlug = job.slug;
    switchTab("pipeline");
    connectJobStream(job.id);
  } catch (err) {
    showToast(t("toastStartErr", { error: err.message }), "error");
  } finally {
    btn.disabled = !state.selectedBookPath;
  }
}

function renderSkillsList() {
  const list = $("skillsList");
  if (!list) return;
  list.innerHTML = "";
  const query = state.skillFilter.trim().toLowerCase();
  const filtered = state.skills.filter((s) => s.slug.toLowerCase().includes(query));

  if (!filtered.length) {
    list.innerHTML = `<p class="muted">${escapeHtml(state.skills.length ? t("noSkillsFound") : t("noSkillsYet"))}</p>`;
    if (!state.skills.length) $("fileTreeSection").classList.add("hidden");
    return;
  }

  for (const skill of filtered) {
    const btn = document.createElement("button");
    btn.className = `skill-item ${skill.slug === state.activeSkillSlug ? "active" : ""}`;
    const gate =
      skill.gates_passed === true
        ? `<span class="gate-badge ok">${escapeHtml(t("gatesOkBadge"))}</span>`
        : skill.gates_passed === false
          ? `<span class="gate-badge fail">${escapeHtml(t("gatesFailBadge"))}</span>`
          : `<span class="gate-badge">${escapeHtml(t("gatesUnknownBadge"))}</span>`;
    btn.innerHTML = `<strong>${escapeHtml(skill.slug)}</strong> ${gate}<br><span class="muted">${escapeHtml(t("skillMetaChapters", { chapters: skill.chapters_count, files: skill.file_count }))}</span>`;
    btn.onclick = () => selectSkill(skill.slug);
    list.appendChild(btn);
  }
}

async function loadSkills() {
  const data = await fetchJson("/api/skills");
  state.skills = data.skills || [];
  $("skillsCountBadge").textContent = String(state.skills.length);
  renderSkillsList();
  renderChatSkillSelect();
}

function renderChatSkillSelect() {
  const select = $("chatSkillSelect");
  if (!select) return;
  const preferred = state.chatSkillSlug || state.activeSkillSlug || (state.skills[0] && state.skills[0].slug) || "";
  select.innerHTML = `<option value="">${escapeHtml(t("chatSelectSkillNone"))}</option>`;
  for (const s of state.skills) {
    const opt = document.createElement("option");
    opt.value = s.slug;
    opt.textContent = s.slug;
    select.appendChild(opt);
  }
  if (preferred && state.skills.some((s) => s.slug === preferred)) {
    select.value = preferred;
    state.chatSkillSlug = preferred;
  } else {
    state.chatSkillSlug = "";
  }
}

function openFloatingChat() {
  state.chatOpen = true;
  if (state.activeSkillSlug) {
    state.chatSkillSlug = state.activeSkillSlug;
  }
  renderChatSkillSelect();
  $("floatingChatWidget").classList.remove("hidden");
  $("btnFloatingChat").classList.add("hidden");
  renderSkillChat();
  $("chatInput").focus();
}

function closeFloatingChat() {
  state.chatOpen = false;
  $("floatingChatWidget").classList.add("hidden");
  $("btnFloatingChat").classList.remove("hidden");
}

function setEditorMode(mode) {
  state.editorMode = mode;
  $("btnModePreview").classList.toggle("active", mode === "preview");
  $("btnModeEdit").classList.toggle("active", mode === "edit");
  $("btnSaveFile").classList.toggle("hidden", mode !== "edit");

  if (!state.activeFilePath) return;
  $("markdownPreview").classList.toggle("hidden", mode !== "preview");
  $("fileEditor").classList.toggle("hidden", mode !== "edit");

  if (mode === "preview") {
    $("markdownPreview").innerHTML = renderSimpleMarkdown($("fileEditor").value);
  }
}

function getActiveChatHistory() {
  const slug = state.chatSkillSlug;
  if (!slug) return [];
  if (!state.chatHistoryBySkill[slug]) {
    state.chatHistoryBySkill[slug] = [];
  }
  return state.chatHistoryBySkill[slug];
}

function renderSkillChat() {
  const container = $("chatMessages");
  if (!container) return;
  const history = getActiveChatHistory();
  container.innerHTML = "";

  if (!state.chatSkillSlug) {
    container.innerHTML = `<p class="muted" style="margin: auto; text-align: center; max-width: 340px;">${escapeHtml(t("chatPickSkillFirst"))}</p>`;
    return;
  }

  if (!history.length) {
    container.innerHTML = `<p class="muted" style="margin: auto; text-align: center; max-width: 360px;">${escapeHtml(t("chatWelcome"))}</p>`;
    return;
  }

  for (const msg of history) {
    const bubble = document.createElement("div");
    bubble.className = `chat-bubble ${msg.role}`;
    if (msg.role === "user") {
      bubble.textContent = msg.content;
    } else {
      bubble.innerHTML = renderSimpleMarkdown(msg.content);
      if (msg.sources && msg.sources.length) {
        const srcDiv = document.createElement("div");
        srcDiv.className = "chat-sources";
        srcDiv.innerHTML = `<span>${escapeHtml(t("chatSourcesLabel"))}</span>` +
          msg.sources.map((s) => `<span class="chat-source-pill">${escapeHtml(s)}</span>`).join("");
        bubble.appendChild(srcDiv);
      }
    }
    container.appendChild(bubble);
  }
  container.scrollTop = container.scrollHeight;
}

async function sendSkillChat(questionText) {
  const slug = state.chatSkillSlug || $("chatSkillSelect").value;
  if (!slug) {
    showToast(t("chatPickSkillFirst"), "warn");
    return;
  }
  state.chatSkillSlug = slug;
  const question = (questionText ?? $("chatInput").value).trim();
  if (!question) return;

  const history = getActiveChatHistory();
  history.push({ role: "user", content: question });
  $("chatInput").value = "";
  renderSkillChat();

  const btn = $("btnSendChat");
  btn.disabled = true;
  btn.textContent = t("chatSending");

  try {
    const data = await fetchJson(`/api/skills/${encodeURIComponent(slug)}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        history: history.slice(0, -1).map((m) => ({ role: m.role, content: m.content })),
        runner_mode: $("chatProviderSelect").value,
        model: $("chatProviderSelect").value ? $("chatModelSelect").value : "",
        ui_language: state.lang,
      }),
    });
    history.push({ role: "assistant", content: data.answer, sources: data.sources || [] });
    renderSkillChat();
  } catch (err) {
    history.pop();
    renderSkillChat();
    showToast(err.message, "error");
    if (/conta|chave|key|clave|configurada/i.test(err.message)) {
      openAccountsModal();
    }
  } finally {
    btn.disabled = false;
    btn.textContent = t("chatSend");
  }
}

async function selectSkill(slug) {
  state.activeSkillSlug = slug;
  state.chatSkillSlug = slug;
  const skill = state.skills.find((s) => s.slug === slug);
  if (!skill) return;

  renderSkillsList();
  renderChatSkillSelect();
  if (state.chatOpen) renderSkillChat();

  const tree = $("fileTree");
  tree.innerHTML = "";
  for (const relPath of skill.files) {
    const btn = document.createElement("button");
    btn.className = "file-item";
    btn.textContent = relPath;
    btn.onclick = () => openSkillFile(slug, relPath);
    tree.appendChild(btn);
  }
  $("fileTreeSection").classList.remove("hidden");
  $("editorEmptyState").classList.add("hidden");
  $("editorActions").style.display = "flex";
  $("editorSkillMeta").textContent = t("skillChaptersAvailable", { chapters: skill.chapters_count });

  await loadQuality(slug);
  await openSkillFile(slug, skill.files.includes("SKILL.md") ? "SKILL.md" : skill.files[0]);
}

// --- Quality (results of the official gates) --------------------------------
const GATE_LABELS = {
  validate_skill: "gateValidate",
  scan_generated_skill: "gateScan",
  ground_check: "gateGround",
  write_skill_provenance: "gateProvenance",
};

function renderQuality(report, panel) {
  if (!panel) return;
  if (!report) {
    panel.innerHTML = `<p class="muted">${escapeHtml(t("qualityNever"))}</p>
      <button type="button" class="btn btn-ghost btn-sm" data-recheck>${escapeHtml(t("btnRecheck"))}</button>`;
  } else {
    const rows = (report.gates || [])
      .map((g) => {
        const status = g.skipped ? "skip" : g.passed ? "ok" : "fail";
        const label = t(GATE_LABELS[g.name] || g.name);
        const detail = !g.passed && !g.skipped && g.output
          ? `<pre class="gate-output">${escapeHtml(g.output)}</pre>`
          : "";
        return `<li class="gate-row ${status}"><span>${escapeHtml(label)}</span><span>${escapeHtml(t(`gateStatus_${status}`))}</span>${detail}</li>`;
      })
      .join("");
    const when = new Date(report.checked_at).toLocaleString(state.lang);
    panel.innerHTML = `
      <div class="quality-head">
        <strong>${escapeHtml(report.passed ? t("qualityPassed") : t("qualityFailed"))}</strong>
        <span class="muted">${escapeHtml(t(`qualityKind_${report.kind}`))} · ${escapeHtml(when)}</span>
        <button type="button" class="btn btn-ghost btn-sm" data-recheck>${escapeHtml(t("btnRecheck"))}</button>
      </div>
      <ul class="gate-list">${rows}</ul>`;
  }
  panel.classList.remove("hidden");
  panel.classList.toggle("failed", Boolean(report && !report.passed));
  const btn = panel.querySelector("[data-recheck]");
  if (btn) btn.addEventListener("click", recheckActiveSkill);
}

async function loadQuality(slug) {
  try {
    const data = await fetchJson(`/api/skills/${encodeURIComponent(slug)}/quality`);
    renderQuality(data.quality, $("qualityPanel"));
  } catch {
    $("qualityPanel").classList.add("hidden");
  }
}

async function recheckActiveSkill() {
  if (!state.activeSkillSlug) return;
  const data = await fetchJson(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}/recheck`, {
    method: "POST",
  });
  renderQuality(data.quality, $("qualityPanel"));
  await loadSkills();
}

async function importSkillZip(file) {
  const formData = new FormData();
  formData.append("file", file);
  try {
    const resp = await fetch("/api/skills/import", {
      method: "POST",
      body: formData,
      headers: { "X-B2S-Token": getToken() },
    });
    const data = await resp.json();
    if (!resp.ok) {
      if (data.quality) {
        switchTab("skills");
        renderQuality(data.quality, $("qualityPanel"));
      }
      showToast(t("toastImportErr", { error: t(`importErr_${data.detail}`) }), "error");
      return;
    }
    await loadSkills();
    switchTab("skills");
    await selectSkill(data.slug);
    showToast(t("toastImported", { slug: data.slug }), "success");
  } catch (err) {
    showToast(t("toastImportErr", { error: err.message }), "error");
  }
}

async function openSkillFile(slug, relPath) {
  state.activeFilePath = relPath;
  document.querySelectorAll(".file-item").forEach((el) => {
    el.classList.toggle("active", el.textContent === relPath);
  });
  const data = await fetchJson(
    `/api/skills/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(relPath)}`
  );
  $("editorFileTitle").textContent = `${slug} / ${relPath}`;
  $("fileEditor").value = data.content;
  $("markdownPreview").innerHTML = renderSimpleMarkdown(data.content);
  setEditorMode(state.editorMode);
}

async function saveCurrentFile() {
  if (!state.activeSkillSlug || !state.activeFilePath) return;
  const btn = $("btnSaveFile");
  btn.disabled = true;
  try {
    const saved = await fetchJson(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}/file`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        path: state.activeFilePath,
        content: $("fileEditor").value,
      }),
    });
    $("markdownPreview").innerHTML = renderSimpleMarkdown($("fileEditor").value);
    renderQuality(saved.quality, $("qualityPanel"));
    if (saved.quality && saved.quality.passed) {
      showToast(t("toastSavedFile", { path: state.activeFilePath }), "success");
    } else {
      showToast(t("toastSavedButFailed", { path: state.activeFilePath }), "warn");
    }
    loadSkills();
  } finally {
    btn.disabled = false;
  }
}

async function deleteCurrentSkill() {
  if (!state.activeSkillSlug) return;
  if (!confirm(t("confirmDeleteSkill", { slug: state.activeSkillSlug }))) return;
  await fetchJson(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}`, {
    method: "DELETE",
  });
  state.activeSkillSlug = null;
  state.activeFilePath = null;
  $("fileEditor").value = "";
  $("fileEditor").classList.add("hidden");
  $("markdownPreview").classList.add("hidden");
  $("editorEmptyState").classList.remove("hidden");
  $("editorFileTitle").textContent = t("selectSkillTitle");
  $("editorActions").style.display = "none";
  $("qualityPanel").classList.add("hidden");
  await loadSkills();
  showToast(t("toastDeletedSkill"), "info");
}

function openAccountsModal() {
  loadHealth();
  $("accountsModal").classList.remove("hidden");
}

function closeAccountsModal() {
  stopOAuthPolling();
  $("accountsModal").classList.add("hidden");
}

function initEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll(".lang-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyLanguage(btn.dataset.lang));
  });

  $("btnThemeToggle").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(current === "dark" ? "light" : "dark");
  });

  const dropzone = $("dropzone");
  const fileInput = $("fileInput");
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", (e) => {
    if (e.target.files?.[0]) uploadFile(e.target.files[0]);
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files?.[0]) uploadFile(e.dataTransfer.files[0]);
  });

  $("bookSelect").addEventListener("change", (e) => onBookSelected(e.target.value));
  $("btnRefreshBooks").addEventListener("click", () => loadBooks(state.selectedBookPath));
  $("btnInspect").addEventListener("click", inspectSelectedBook);
  $("btnSelectAllCh").addEventListener("click", () => {
    document.querySelectorAll(".chapter-check").forEach((el) => (el.checked = true));
  });
  $("btnSelectNoneCh").addEventListener("click", () => {
    document.querySelectorAll(".chapter-check").forEach((el) => (el.checked = false));
  });

  $("runnerMode").addEventListener("change", updateRunnerFields);
  $("btnRefreshModels").addEventListener("click", () => renderModelOptions(true));
  $("chatProviderSelect").addEventListener("change", renderChatModelOptions);
  $("generateForm").addEventListener("submit", startGeneration);

  $("btnCopyLogs").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("logOutput").textContent || "");
    showToast(t("toastCopiedLogs"), "success");
  });

  $("btnCancelJob").addEventListener("click", async () => {
    if (!state.activeJobId) return;
    await fetchJson(`/api/jobs/${state.activeJobId}/cancel`, { method: "POST" });
    showToast(t("toastCancelled"), "warn");
  });

  $("btnOpenGeneratedSkill").addEventListener("click", async () => {
    await loadSkills();
    switchTab("skills");
    if (state.activeJobSlug) selectSkill(state.activeJobSlug);
  });

  $("btnRefreshSkills").addEventListener("click", loadSkills);
  $("btnImportSkill").addEventListener("click", () => $("importSkillInput").click());
  $("importSkillInput").addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    if (file) importSkillZip(file);
    e.target.value = "";
  });
  $("skillSearchInput").addEventListener("input", (e) => {
    state.skillFilter = e.target.value;
    renderSkillsList();
  });
  $("btnModePreview").addEventListener("click", () => setEditorMode("preview"));
  $("btnModeEdit").addEventListener("click", () => setEditorMode("edit"));
  $("btnFloatingChat").addEventListener("click", openFloatingChat);
  $("btnCloseFloatingChat").addEventListener("click", closeFloatingChat);
  $("chatSkillSelect").addEventListener("change", (e) => {
    state.chatSkillSlug = e.target.value;
    renderSkillChat();
  });
  $("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendSkillChat();
  });
  $("btnClearChat").addEventListener("click", () => {
    if (!state.chatSkillSlug) return;
    state.chatHistoryBySkill[state.chatSkillSlug] = [];
    renderSkillChat();
  });
  document.querySelectorAll("[data-chat-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => sendSkillChat(t(btn.dataset.chatPrompt)));
  });
  $("btnCopyFile").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("fileEditor").value || "");
    showToast(t("toastCopiedContent"), "success");
  });
  $("btnSaveFile").addEventListener("click", saveCurrentFile);
  $("btnDeleteSkill").addEventListener("click", deleteCurrentSkill);
  $("btnDownloadZip").addEventListener("click", () => {
    if (!state.activeSkillSlug) return;
    // Same default as the core's publishing step: skills from third-party works stay private.
    if (!confirm(t("confirmExportRights"))) return;
    window.location.href = withToken(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}/download`);
  });
  $("btnGoCreate").addEventListener("click", () => switchTab("create"));

  $("btnAccounts").addEventListener("click", openAccountsModal);
  $("btnQuickConnect").addEventListener("click", openAccountsModal);
  $("btnAlertAccounts").addEventListener("click", openAccountsModal);
  $("btnAlertRetry").addEventListener("click", () => switchTab("create"));
  $("btnCloseAccounts").addEventListener("click", closeAccountsModal);
  $("accountsModal").addEventListener("click", (e) => {
    if (e.target === $("accountsModal")) closeAccountsModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAccountsModal();
  });

  $("btnCopyDeviceCode").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("oauthDeviceCode").textContent || "");
    showToast(t("toastCopiedCode"), "success");
  });
  $("btnSubmitOAuthCode").addEventListener("click", submitOAuthCode);
  document.querySelectorAll("[data-save-key]").forEach((btn) => {
    btn.addEventListener("click", () => saveApiKey(btn.dataset.saveKey));
  });
}

(async function boot() {
  bootstrapToken();
  applyTheme(localStorage.getItem("b2s_theme") || "dark");
  initEvents();
  applyLanguage(state.lang);
  await Promise.all([loadHealth(), loadBooks(), loadSkills()]);
  updateRunnerFields();
})();
