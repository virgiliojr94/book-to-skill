const state = {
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
  editorMode: "preview",
  environment: null,
  oauthSessionId: null,
  oauthPollTimer: null,
};

const $ = (id) => document.getElementById(id);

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

  let html = escapeHtml(md);
  html = html.replace(/```[\w-]*\n([\s\S]*?)```/g, (_, code) => `<pre><code>${code}</code></pre>`);
  html = html.replace(/^### (.+)$/gm, "<h3>$1</h3>");
  html = html.replace(/^## (.+)$/gm, "<h2>$1</h2>");
  html = html.replace(/^# (.+)$/gm, "<h1>$1</h1>");
  html = html.replace(/^&gt; (.+)$/gm, "<blockquote>$1</blockquote>");
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/^- (.+)$/gm, "<li>$1</li>");
  html = html.replace(/(<li>.*<\/li>\n?)+/g, (m) => `<ul>${m}</ul>`);
  html = html
    .split(/\n{2,}/)
    .map((block) => {
      const trimmed = block.trim();
      if (!trimmed || /^<(h[1-3]|ul|pre|blockquote)/.test(trimmed)) return trimmed;
      return `<p>${trimmed.replace(/\n/g, "<br>")}</p>`;
    })
    .join("\n");
  return html;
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

async function fetchJson(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let detail = `Erro HTTP ${resp.status}`;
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
    showToast("Não foi possível conectar ao servidor.");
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
      subtitle: "Assinatura Pro ou Max",
      connected: Boolean(clis.cli_claude?.authenticated),
      available: Boolean(clis.cli_claude?.available),
    },
    {
      id: "codex",
      name: "ChatGPT / Codex",
      subtitle: "Assinatura Plus ou Pro",
      connected: Boolean(clis.cli_codex?.authenticated),
      available: Boolean(clis.cli_codex?.available),
    },
    {
      id: "gemini",
      name: "Google Gemini",
      subtitle: "Conta Google (Gratuito / Pro)",
      connected: Boolean(clis.cli_gemini?.authenticated),
      available: Boolean(clis.cli_gemini?.available),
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
    const statusLabel = p.connected ? "Conectado" : p.available ? "Desconectado" : "Indisponível";
    const statusCls = p.connected ? "connected" : p.available ? "warn" : "";
    const actionBtn = p.connected
      ? `<button type="button" class="btn btn-ghost btn-sm" data-oauth-logout="${p.id}">Desconectar</button>`
      : `<button type="button" class="btn btn-primary btn-sm" data-oauth-connect="${p.id}" ${p.available ? "" : "disabled"}>Conectar com ${escapeHtml(p.name.split(" ")[0])}</button>`;

    card.innerHTML = `
      <div class="account-card-top">
        <strong>${escapeHtml(p.name)}</strong>
        <span class="account-status ${statusCls}">${statusLabel}</span>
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
    el.textContent = configured ? "Conectada" : "Não configurada";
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
  const titleMap = {
    claude: "Conectando sua conta Claude...",
    codex: "Conectando sua conta ChatGPT...",
    gemini: "Conectando sua conta Google Gemini...",
  };
  $("oauthFlowTitle").textContent = titleMap[provider] || "Conectando...";
  $("oauthFlowMessage").textContent = "Gerando link seguro de login...";
  $("oauthDeviceCodeWrap").classList.add("hidden");
  $("oauthLinkWrap").classList.add("hidden");
  $("oauthCodeInputWrap").classList.add("hidden");
  $("oauthCodeInput").value = "";

  try {
    const session = await fetchJson("/api/auth/oauth/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider }),
    });
    state.oauthSessionId = session.id;
    renderOAuthSession(session);
    state.oauthPollTimer = setInterval(pollOAuthSession, 1200);
  } catch (err) {
    $("oauthFlowMessage").textContent = err.message;
    showToast(err.message);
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
      showToast("Conta conectada com sucesso!");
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
    showToast("Cole o código exibido no navegador.");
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
    showToast(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function logoutProvider(provider) {
  await fetchJson("/api/auth/logout", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider }),
  });
  showToast("Conta desconectada.");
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
      body: JSON.stringify({ provider, value }),
    });
    input.value = "";
    showToast(value ? "Chave salva com sucesso!" : "Chave removida.");
    await loadHealth();
  } catch (err) {
    showToast(err.message);
  }
}

async function loadBooks(selectPath = null) {
  const data = await fetchJson("/api/books");
  state.books = data.items || [];

  const select = $("bookSelect");
  select.innerHTML = `<option value="">Escolha um livro (${state.books.length} disponíveis)</option>`;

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
  showToast(`Enviando ${file.name}...`);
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
    showToast(`Livro '${uploaded.name}' enviado!`);
    await inspectSelectedBook();
  } catch (err) {
    showToast(`Erro no envio: ${err.message}`);
  }
}

async function inspectSelectedBook() {
  if (!state.selectedBookPath) return;
  const btn = $("btnInspect");
  btn.disabled = true;
  btn.querySelector("span").textContent = "Lendo...";

  try {
    const data = await fetchJson("/api/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_path: state.selectedBookPath,
        extraction_mode: $("extractionMode").value,
      }),
    });

    state.inspection = data;
    $("slugInput").value = data.suggested_slug;
    $("inspectTitle").textContent = data.source_name;
    $("inspectMeta").textContent = `${data.chapters.length} capítulos encontrados`;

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
    showToast(`Erro ao ler livro: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.querySelector("span").textContent = "Ver capítulos";
  }
}

function updateRunnerFields() {
  const mode = $("runnerMode").value;
  $("ollamaGroup").classList.toggle("hidden", mode !== "ollama");
  $("apiKeyGroup").classList.toggle(
    "hidden",
    mode === "ollama" || mode === "local_only" || mode.startsWith("cli_")
  );

  const hint = $("runnerStatusHint");
  const env = state.environment;
  if (!env) {
    hint.textContent = "";
    return;
  }

  const clis = env.clis || {};
  const apis = env.api_keys_configured || {};
  let ok = false;
  let text = "";

  if (mode === "cli_claude") {
    ok = Boolean(clis.cli_claude?.authenticated);
    text = ok ? "✓ Conta Claude conectada e pronta." : "Clique em 'Conectar conta' para entrar na sua conta Claude.";
  } else if (mode === "cli_codex") {
    ok = Boolean(clis.cli_codex?.authenticated);
    text = ok ? "✓ Conta ChatGPT / Codex conectada e pronta." : "Clique em 'Conectar conta' para entrar na sua conta ChatGPT.";
  } else if (mode === "cli_gemini") {
    ok = Boolean(clis.cli_gemini?.authenticated);
    text = ok ? "✓ Conta Google Gemini conectada e pronta." : "Clique em 'Conectar conta' para entrar com sua conta Google.";
  } else if (mode === "gemini" || mode === "groq" || mode === "openai" || mode === "anthropic") {
    ok = Boolean(apis[mode]);
    text = ok ? "✓ Chave salva e pronta para uso." : "Salve sua chave em 'Conectar conta' ou em Opções avançadas.";
  } else if (mode === "local_only") {
    ok = true;
    text = "Separa os capítulos e cria a estrutura base sem precisar de conta.";
  } else {
    ok = true;
    text = "Usa o Ollama rodando no seu computador.";
  }

  hint.textContent = text;
  hint.className = `field-hint ${ok ? "ok" : "warn"}`;
}

function updateStepper(stage, status) {
  const order = ["extract", "chapters", "distill", "validate"];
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
  const es = new EventSource(`/api/jobs/${jobId}/stream`);
  state.eventSource = es;

  es.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "snapshot") {
      const job = msg.data;
      $("pipelineTitle").textContent = `Gerando: ${job.slug}`;
      $("pipelineSubtitle").textContent = job.status === "running" ? "Processando seu livro..." : `Status: ${job.status}`;
      setProgress(job.progress);
      $("logOutput").textContent = (job.logs || []).join("\n") || "Iniciando...";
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
        $("pipelineSubtitle").textContent = "Skill concluída com sucesso! Abrindo em Minhas Skills...";
        showPipelineAlert(
          "success",
          "Skill criada com sucesso!",
          `Redirecionando você para '${job.slug}' em Minhas Skills...`,
          false
        );
        showToast(`Skill '${job.slug}' pronta! Abrindo...`, "success");
        loadSkills().then(async () => {
          setTimeout(async () => {
            switchTab("skills");
            if (job.slug) await selectSkill(job.slug);
          }, 700);
        });
      } else if (job.status === "failed") {
        const errText = job.error || "Não foi possível concluir a geração.";
        const needsAccount = /conta|chave|api key|autenticada|permissão|não configurada/i.test(errText);
        $("pipelineSubtitle").textContent = "Ocorreu um problema durante a geração.";
        showPipelineAlert("error", "Não foi possível gerar a Skill", errText, needsAccount);
        showToast(errText, "error");
      } else if (job.status === "cancelled") {
        $("pipelineSubtitle").textContent = "Geração cancelada.";
        showPipelineAlert("warn", "Geração cancelada", "Você pode ajustar as opções e iniciar novamente quando quiser.", false);
      }
    }
  };
}

async function startGeneration(ev) {
  ev.preventDefault();
  if (!state.selectedBookPath) {
    showToast("Escolha ou envie um livro antes de gerar a Skill.", "warn");
    return;
  }

  const mode = $("runnerMode").value;
  const overrideKey = $("apiKeyInput").value.trim();
  const env = state.environment;
  if (env) {
    const clis = env.clis || {};
    const apis = env.api_keys_configured || {};
    if (mode === "cli_claude" && !clis.cli_claude?.authenticated) {
      showToast("Conecte sua conta Claude primeiro para usar essa opção.", "warn");
      openAccountsModal();
      return;
    }
    if (mode === "cli_codex" && !clis.cli_codex?.authenticated) {
      showToast("Conecte sua conta ChatGPT primeiro para usar essa opção.", "warn");
      openAccountsModal();
      return;
    }
    if (mode === "cli_gemini" && !clis.cli_gemini?.authenticated) {
      showToast("Conecte sua conta Google primeiro para usar essa opção.", "warn");
      openAccountsModal();
      return;
    }
    if (["gemini", "groq", "openai", "anthropic"].includes(mode) && !apis[mode] && !overrideKey) {
      showToast("Salve a chave de API dessa IA antes de gerar a Skill.", "warn");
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
    include_page_evidence: $("pageEvidenceCheck").checked,
    selected_chapters: selectedChapters.length ? selectedChapters : null,
    model: $("modelInput").value.trim(),
    api_key: overrideKey,
    ollama_url: $("ollamaUrlInput").value.trim(),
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
    showToast(`Erro ao iniciar: ${err.message}`, "error");
  } finally {
    btn.disabled = !state.selectedBookPath;
  }
}

function renderSkillsList() {
  const list = $("skillsList");
  list.innerHTML = "";
  const query = state.skillFilter.trim().toLowerCase();
  const filtered = state.skills.filter((s) => s.slug.toLowerCase().includes(query));

  if (!filtered.length) {
    list.innerHTML = `<p class="muted">${state.skills.length ? "Nenhuma skill encontrada." : "Nenhuma skill criada ainda."}</p>`;
    if (!state.skills.length) $("fileTreeSection").classList.add("hidden");
    return;
  }

  for (const skill of filtered) {
    const btn = document.createElement("button");
    btn.className = `skill-item ${skill.slug === state.activeSkillSlug ? "active" : ""}`;
    btn.innerHTML = `<strong>${escapeHtml(skill.slug)}</strong><br><span class="muted">${skill.chapters_count} capítulos · ${skill.file_count} arquivos</span>`;
    btn.onclick = () => selectSkill(skill.slug);
    list.appendChild(btn);
  }
}

async function loadSkills() {
  const data = await fetchJson("/api/skills");
  state.skills = data.skills || [];
  $("skillsCountBadge").textContent = String(state.skills.length);
  renderSkillsList();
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

async function selectSkill(slug) {
  state.activeSkillSlug = slug;
  const skill = state.skills.find((s) => s.slug === slug);
  if (!skill) return;

  renderSkillsList();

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
  $("editorSkillMeta").textContent = `${skill.chapters_count} capítulos disponíveis`;

  await openSkillFile(slug, skill.files.includes("SKILL.md") ? "SKILL.md" : skill.files[0]);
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
    await fetchJson(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}/file`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        path: state.activeFilePath,
        content: $("fileEditor").value,
      }),
    });
    $("markdownPreview").innerHTML = renderSimpleMarkdown($("fileEditor").value);
    showToast(`Salvo: ${state.activeFilePath}`);
  } finally {
    btn.disabled = false;
  }
}

async function deleteCurrentSkill() {
  if (!state.activeSkillSlug) return;
  if (!confirm(`Excluir a skill '${state.activeSkillSlug}'?`)) return;
  await fetchJson(`/api/skills/${encodeURIComponent(state.activeSkillSlug)}`, {
    method: "DELETE",
  });
  state.activeSkillSlug = null;
  state.activeFilePath = null;
  $("fileEditor").value = "";
  $("fileEditor").classList.add("hidden");
  $("markdownPreview").classList.add("hidden");
  $("editorEmptyState").classList.remove("hidden");
  $("editorFileTitle").textContent = "Selecione uma skill";
  $("editorActions").style.display = "none";
  await loadSkills();
  showToast("Skill excluída.");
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
  $("generateForm").addEventListener("submit", startGeneration);

  $("btnCopyLogs").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("logOutput").textContent || "");
    showToast("Detalhes copiados!");
  });

  $("btnCancelJob").addEventListener("click", async () => {
    if (!state.activeJobId) return;
    await fetchJson(`/api/jobs/${state.activeJobId}/cancel`, { method: "POST" });
    showToast("Cancelado.");
  });

  $("btnOpenGeneratedSkill").addEventListener("click", async () => {
    await loadSkills();
    switchTab("skills");
    if (state.activeJobSlug) selectSkill(state.activeJobSlug);
  });

  $("btnRefreshSkills").addEventListener("click", loadSkills);
  $("skillSearchInput").addEventListener("input", (e) => {
    state.skillFilter = e.target.value;
    renderSkillsList();
  });
  $("btnModePreview").addEventListener("click", () => setEditorMode("preview"));
  $("btnModeEdit").addEventListener("click", () => setEditorMode("edit"));
  $("btnCopyFile").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("fileEditor").value || "");
    showToast("Conteúdo copiado!");
  });
  $("btnSaveFile").addEventListener("click", saveCurrentFile);
  $("btnDeleteSkill").addEventListener("click", deleteCurrentSkill);
  $("btnDownloadZip").addEventListener("click", () => {
    if (!state.activeSkillSlug) return;
    window.location.href = `/api/skills/${encodeURIComponent(state.activeSkillSlug)}/download`;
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
    showToast("Código copiado!");
  });
  $("btnSubmitOAuthCode").addEventListener("click", submitOAuthCode);
  document.querySelectorAll("[data-save-key]").forEach((btn) => {
    btn.addEventListener("click", () => saveApiKey(btn.dataset.saveKey));
  });
}

(async function boot() {
  applyTheme(localStorage.getItem("b2s_theme") || "dark");
  initEvents();
  await Promise.all([loadHealth(), loadBooks(), loadSkills()]);
  updateRunnerFields();
})();
