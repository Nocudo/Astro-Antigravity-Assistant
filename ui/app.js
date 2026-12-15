/* Minimalist HUD + Instant Floating Icon Orb controller (zero cross-thread CLR contention) */
(() => {
  const state = {
    snapshot: null,
    config: {},
    wakeStatus: { state: "disabled", level: 0, message: "", wake_word: "Astro" },
    lastWakeMessage: "",
    audioDevices: [],
    startupEnabled: false,
    appVersion: "",
    orbMode: false,
    lastRevision: -1,
    filterMode: "recent",
    projectId: "all",
    searchQuery: "",
    targetMode: "__current__",
    expandedProjects: new Set(),
    expandedSteps: new Set(),
    expandedAgents: new Set(),
    userCollapsedSteps: new Set(),
    userCollapsedAgents: new Set(),
    recording: false,
    transcribing: false,
    recStartedAt: 0,
    levelTimer: null,
    pollTimeout: null,
    busy: false,
    planModalConvId: null,
    planModalPath: null,
    lastRenderedKey: "",
    toastTimer: null,
    started: false,
  };

  const $ = (id) => document.getElementById(id);
  const api = () => (window.pywebview && window.pywebview.api ? window.pywebview.api : null);

  function initWaveform() {
    const wf = $("waveform");
    wf.innerHTML = "";
    for (let i = 0; i < 12; i++) {
      const bar = document.createElement("div");
      bar.className = "wave-bar";
      wf.appendChild(bar);
    }
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatShortTime(ts, isRunning) {
    if (!ts) return "";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (isRunning) {
      const m = Math.floor(diff / 60);
      const s = diff % 60;
      return m > 0 ? `${m}m${String(s).padStart(2, "0")}` : `${s}s`;
    }
    if (diff < 50) return "ahora";
    if (diff < 3600) return `${Math.floor(diff / 60)}m`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
    return `${Math.floor(diff / 86400)}d`;
  }

  function showToast(text, tone = "ok") {
    const el = $("toastInline");
    el.textContent = text;
    el.className = `toast-inline ${tone}`;
    el.classList.remove("hidden");
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  function autoResizeTextarea() {
    const ta = $("promptInput");
    ta.style.height = "auto";
    ta.style.height = Math.min(74, Math.max(22, ta.scrollHeight)) + "px";
  }

  // ==================== INSTANT SAME-FRAME MODE SWITCH ====================
  function syncModeFromViewport() {
    const isOrbViewport = window.innerWidth <= 95 && window.innerHeight <= 95;
    state.orbMode = isOrbViewport;
    $("orbShell").classList.toggle("hidden", !isOrbViewport);
    $("fullShell").classList.toggle("hidden", isOrbViewport);
  }

  function applyConfigToUI() {
    const cfg = state.config || {};
    const onTop = cfg.always_on_top !== false;
    const autoBlur = cfg.auto_collapse_on_blur !== false;
    const sound = cfg.sound_enabled !== false;
    const autoSend = cfg.auto_send_prompt !== false;
    const wakeOn = cfg.wake_word_enabled !== false;
    const ttsOn = cfg.tts_enabled !== false;

    syncModeFromViewport();

    $("wakeBtn").classList.toggle("active", wakeOn);
    $("wakeBtn").classList.toggle(
      "listening",
      state.wakeStatus && (state.wakeStatus.state === "listening" || state.wakeStatus.state === "processing")
    );
    $("wakeBtn").title = wakeOn
      ? "Astro escuchando (di «Astro» para hablar) · Clic para pausar"
      : "Escucha por voz «Astro» desactivada · Clic para activar";

    $("lockOpenBtn").classList.toggle("active", !autoBlur);
    $("lockOpenBtn").title = autoBlur
      ? "Auto-minimiza a icono al desenfocar · Clic para fijar abierto"
      : "Fijado abierto (no se minimiza al desenfocar) · Clic para activar auto-icono";

    $("soundBtn").classList.toggle("active", sound);
    $("soundBtn").classList.toggle("muted", !sound);
    $("soundBtn").title = sound ? "Sonido activado" : "Sonido silenciado";

    $("autoSendBtn").classList.toggle("active", autoSend);
    $("autoSendBtn").title = autoSend ? "Auto-enviar (Enter automático)" : "Solo pegar (sin Enter)";

    $("setStartup").checked = Boolean(state.startupEnabled);
    $("setAutoUpdate").checked = cfg.auto_update_enabled !== false;
    const verLbl = $("appVersionLabel");
    if (verLbl && state.appVersion) {
      verLbl.textContent = `Versión actual (v${state.appVersion})`;
    }
    $("setAutoBlur").checked = autoBlur;
    $("setAlwaysOnTop").checked = onTop;
    $("setToast").checked = cfg.toast_enabled !== false;
    $("setSound").checked = sound;
    $("setWakeEnabled").checked = wakeOn;
    $("setWakeNewConv").checked = cfg.wake_new_conversation !== false;
    $("setWakeRequirePrefix").checked = Boolean(cfg.wake_require_prefix);
    $("setTtsEnabled").checked = ttsOn;
    $("setAutoVoiceSend").checked = Boolean(cfg.auto_send_after_voice);
    $("setVoiceLang").value = cfg.voice_language || "es-CO";
  }

  async function updateConfig(patch) {
    const a = api();
    if (!a) return;
    const res = await a.update_config(patch);
    if (res && res.config) {
      state.config = res.config;
      applyConfigToUI();
    }
  }

  // ==================== FAST SERIALIZED STATE POLLING (500ms) ====================
  async function refreshState(forceRender = false) {
    const a = api();
    if (!a || state.busy) return;
    state.busy = true;
    try {
      const res = await a.get_state();
      if (!res) return;
      const revChanged = res.revision !== state.lastRevision;
      state.lastRevision = res.revision;
      state.snapshot = res.snapshot;
      if (Array.isArray(res.audio_devices)) {
        state.audioDevices = res.audio_devices;
      }
      if (res.wake_status) {
        state.wakeStatus = res.wake_status;
      }
      if (res.config) {
        state.config = res.config;
        state.startupEnabled = Boolean(res.startup_enabled);
        if (res.app_version) state.appVersion = res.app_version;
        applyConfigToUI();
      }
      renderWakeBanner();
      renderOrbAndHeader();
      renderProjectSelect();
      renderTargetSelect();
      renderFeed(forceRender || revChanged);

      if (res.pending_ui_action && res.pending_ui_action.type === "open_plan") {
        await openPlanModal(res.pending_ui_action.conversation_id);
      }
    } catch (err) {
      console.error("refreshState error:", err);
    } finally {
      state.busy = false;
    }
  }

  function scheduleNextPoll() {
    if (state.pollTimeout) clearTimeout(state.pollTimeout);
    const wakeSt = state.wakeStatus && state.wakeStatus.state;
    const delayMs = wakeSt === "listening" || wakeSt === "processing" ? 100 : wakeSt === "ready" ? 220 : 520;
    state.pollTimeout = setTimeout(async () => {
      await refreshState(false);
      scheduleNextPoll();
    }, delayMs);
  }

  let orbFlashTimer = null;
  function flashOrbFeedback(tone) {
    const orb = $("orbShell");
    if (!orb) return;
    orb.classList.remove("orb-flash-ok", "orb-flash-warn");
    orb.classList.add(tone === "ok" ? "orb-flash-ok" : "orb-flash-warn");
    if (orbFlashTimer) clearTimeout(orbFlashTimer);
    orbFlashTimer = setTimeout(() => {
      orb.classList.remove("orb-flash-ok", "orb-flash-warn");
    }, 1300);
  }

  function renderWakeBanner() {
    const ws = state.wakeStatus || {};
    if (ws.message && ws.message !== state.lastWakeMessage) {
      state.lastWakeMessage = ws.message;
      const isWarn = ws.state === "error" || ws.message.startsWith("No ") || ws.message.startsWith("Cancel");
      const tone = isWarn ? "warn" : "ok";
      showToast(ws.message, tone);
      if (state.orbMode) flashOrbFeedback(tone);
    } else if (!ws.message) {
      state.lastWakeMessage = "";
    }

    // Do not hijack banner while manual push-to-talk mic is active
    if (state.recording || state.transcribing) return;

    const banner = $("voiceBanner");
    if (ws.state === "listening") {
      banner.classList.remove("hidden", "transcribing");
      banner.classList.add("wake-listening");
      $("recDot").classList.remove("hidden");
      $("stopVoiceBtn").classList.add("hidden");
      $("cancelVoiceBtn").classList.add("hidden");
      $("voiceStatusLabel").textContent = "Astro escuchando...";
      const lv = Number(ws.level || 0);
      document.querySelectorAll("#waveform .wave-bar").forEach((b, i) => {
        const j = 0.45 + 0.55 * Math.sin(Date.now() / 75 + i * 0.9);
        b.style.height = `${Math.max(3, Math.min(15, Math.round(3 + lv * 13 * j)))}px`;
      });
    } else if (ws.state === "processing") {
      banner.classList.remove("hidden", "wake-listening");
      banner.classList.add("transcribing");
      $("recDot").classList.add("hidden");
      $("stopVoiceBtn").classList.add("hidden");
      $("cancelVoiceBtn").classList.add("hidden");
      $("voiceStatusLabel").textContent = "Astro procesando...";
    } else {
      banner.classList.add("hidden");
      banner.classList.remove("wake-listening", "transcribing");
    }
  }

  // ==================== ORB & HEADER RENDERING ====================
  function renderOrbAndHeader() {
    const snap = state.snapshot;
    if (!snap) return;
    const sum = snap.summary || {};
    const running = sum.running_count || 0;
    const attention = sum.attention_count || 0;
    const activeAgents = sum.active_agents || 0;

    $("countActive").textContent = String(running + attention);

    const orb = $("orbShell");
    const orbBadge = $("orbBadge");
    const orbDelta = $("orbDeltaPath");
    const orbCore = $("orbCoreDot");

    const pill = $("globalPill");
    const dot = $("globalDot");
    const txt = $("globalText");

    orb.classList.remove("orb-running", "orb-done", "orb-attention", "orb-listening", "orb-processing");
    pill.className = "global-pill";
    dot.className = "status-dot";

    const firstRunning = (snap.conversations || []).find((c) => c.is_running);
    const wakeSt = state.wakeStatus && state.wakeStatus.state;

    if (wakeSt === "listening") {
      orb.classList.add("orb-listening");
      orbBadge.className = "orb-badge listening";
      orbBadge.textContent = "🎙";
      orbDelta.setAttribute("fill", "#22D3EE");
      orbCore.setAttribute("fill", "#A78BFA");
      orb.title = "Astro escuchando tu instrucción...";
    } else if (wakeSt === "processing") {
      orb.classList.add("orb-processing");
      orbBadge.className = "orb-badge processing";
      orbBadge.textContent = "…";
      orbDelta.setAttribute("fill", "#A78BFA");
      orbCore.setAttribute("fill", "#22D3EE");
      orb.title = "Astro procesando...";
    }

    if (running > 0) {
      if (wakeSt !== "listening" && wakeSt !== "processing") {
        orb.classList.add("orb-running");
        orbBadge.className = "orb-badge running";
        orbBadge.textContent = String(running);
        orbDelta.setAttribute("fill", "#38BDF8");
        orbCore.setAttribute("fill", "#38BDF8");
        orb.title = `${running} activa${running > 1 ? "s" : ""}${firstRunning ? " · " + firstRunning.title : ""} · Di «Astro» o clic para abrir`;
      }

      pill.classList.add("is-running");
      dot.classList.add("running");
      txt.textContent = activeAgents > 0 ? `${running} · ${activeAgents}ag` : `${running}`;
    } else if (attention > 0) {
      if (wakeSt !== "listening" && wakeSt !== "processing") {
        orb.classList.add("orb-attention");
        orbBadge.className = "orb-badge attention";
        orbBadge.textContent = "!";
        orbDelta.setAttribute("fill", "#FBBF24");
        orbCore.setAttribute("fill", "#FBBF24");
        orb.title = `${attention} requiere atención · Di «Astro» o clic para abrir`;
      }

      pill.classList.add("is-attention");
      dot.classList.add("attention");
      txt.textContent = `! ${attention}`;
    } else {
      if (wakeSt !== "listening" && wakeSt !== "processing") {
        orb.classList.add("orb-done");
        orbBadge.className = "orb-badge done";
        orbBadge.textContent = "✓";
        orbDelta.setAttribute("fill", "#34D399");
        orbCore.setAttribute("fill", "#6EE7B7");
        orb.title = "Todo terminado · Di «Astro» o clic para abrir";
      }

      pill.classList.add("is-done");
      dot.classList.add("done");
      txt.textContent = "✓";
    }
  }

  function renderProjectSelect() {
    const sel = $("projectSelect");
    const projects = (state.snapshot && state.snapshot.projects) || [];
    const current = state.projectId;
    const sig = projects.map((p) => `${p.id}:${p.running_count}:${p.attention_count}:${p.total_count}`).join("|");
    if (sel.dataset.sig === sig) return;
    sel.dataset.sig = sig;

    let html = `<option value="all">Proyectos (${projects.length})</option>`;
    for (const p of projects) {
      const m = p.running_count > 0 ? `● ` : p.attention_count > 0 ? `! ` : "";
      html += `<option value="${escapeHtml(p.id)}">${escapeHtml(m + p.name)}</option>`;
    }
    sel.innerHTML = html;
    sel.value = projects.some((p) => p.id === current) ? current : "all";
    state.projectId = sel.value;
  }

  function renderTargetSelect() {
    const sel = $("promptTargetSelect");
    const convs = ((state.snapshot && state.snapshot.conversations) || []).slice(0, 12);
    const sig = convs.map((c) => `${c.id}:${c.is_running}:${c.title}`).join("|");
    if (sel.dataset.sig === sig) return;
    sel.dataset.sig = sig;

    const prev = state.targetMode;
    let html = `
      <option value="__current__">Chat actual (Antigravity)</option>
      <option value="__new__">+ Nuevo chat</option>
    `;
    for (const c of convs) {
      const pref = c.is_running ? "● " : "";
      const label = `${pref}${c.project_name}: ${c.title}`.slice(0, 44);
      html += `<option value="conv:${escapeHtml(c.id)}">${escapeHtml(label)}</option>`;
    }
    sel.innerHTML = html;
    sel.value = Array.from(sel.options).some((o) => o.value === prev) ? prev : "__current__";
    state.targetMode = sel.value;
  }

  function getFilteredConversations() {
    const convs = (state.snapshot && state.snapshot.conversations) || [];
    const nowSec = Date.now() / 1000;
    const q = state.searchQuery.trim().toLowerCase();

    return convs.filter((c) => {
      if (state.projectId !== "all" && c.project_id !== state.projectId) return false;
      if (q) {
        const hay = `${c.title} ${c.project_name} ${c.activity} ${c.focus}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (state.filterMode === "active") return c.is_running || c.waiting_for_user;
      if (state.filterMode === "recent") {
        if (c.is_running || c.waiting_for_user) return true;
        return nowSec - (c.last_modified_ts || 0) <= 86400 * 3;
      }
      return true;
    });
  }

  function phaseIconSvg(phase) {
    switch (phase) {
      case "command":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/></svg>`;
      case "editing":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z"/></svg>`;
      case "reading":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>`;
      case "agent":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="10" r="1.2" fill="currentColor"/><circle cx="15" cy="10" r="1.2" fill="currentColor"/><path d="M9 15h6"/></svg>`;
      case "searching":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><line x1="21" x2="16.65" y1="21" y2="16.65"/></svg>`;
      case "waiting":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="9"/><line x1="12" x2="12" y1="8" y2="12"/><circle cx="12" cy="16" r="1" fill="currentColor"/></svg>`;
      case "done":
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><polyline points="20 6 9 17 4 12"/></svg>`;
      default:
        // thinking / task
        return `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15.5 14"/></svg>`;
    }
  }

  function renderFeed(force = false) {
    const feed = $("feed");
    const filtered = getFilteredConversations();

    const sigParts = [
      state.filterMode,
      state.projectId,
      state.searchQuery,
      state.targetMode,
      Array.from(state.expandedProjects).sort().join(","),
      Array.from(state.expandedSteps).sort().join(","),
      Array.from(state.expandedAgents).sort().join(","),
      Array.from(state.userCollapsedSteps).sort().join(","),
      Array.from(state.userCollapsedAgents).sort().join(","),
    ];

    for (const c of filtered) {
      const stepsSig = (c.steps || []).map((s) => `${s.status}:${s.title}`).join("~");
      const agentsSig = (c.agents || []).map((a) => `${a.id}:${a.is_running}:${a.step_count}:${a.activity}`).join("~");
      const elapsedTick = c.is_running ? Math.floor(Date.now() / 1000) : Math.floor((c.last_modified_ts || 0) / 30);
      sigParts.push(
        `${c.id}|${c.state}|${c.model_phase}|${c.status_badge}|${c.step_count}|${c.activity}|${c.sub_activity}|${c.has_plan}|${c.plan_needs_review}|${stepsSig}|${agentsSig}|${elapsedTick}`
      );
    }

    const renderKey = sigParts.join("||");
    if (!force && renderKey === state.lastRenderedKey) return;
    state.lastRenderedKey = renderKey;

    if (filtered.length === 0) {
      feed.innerHTML = `<div class="empty-state">${
        state.filterMode === "active" ? "Sin tareas activas" : "Sin resultados"
      }</div>`;
      return;
    }

    const groupMap = new Map();
    for (const c of filtered) {
      if (!groupMap.has(c.project_id)) {
        groupMap.set(c.project_id, { id: c.project_id, name: c.project_name, running: 0, items: [] });
      }
      const g = groupMap.get(c.project_id);
      if (c.is_running) g.running += 1;
      g.items.push(c);
    }

    const scrollTop = feed.scrollTop;
    const nowSec = Date.now() / 1000;
    const searching = state.searchQuery.trim().length > 0;
    let html = "";

    for (const group of groupMap.values()) {
      const isExpanded = searching || state.expandedProjects.has(group.id);
      const hiddenCount = Math.max(0, group.items.length - 1);
      const visibleItems = isExpanded ? group.items : group.items.slice(0, 1);

      html += `
        <section class="project-group">
          <div class="project-header">
            <span class="project-name" title="${escapeHtml(group.name)}">${escapeHtml(group.name)}</span>
            <div class="project-right">
              ${group.running > 0 ? `<span class="project-badge running">● ${group.running}</span>` : ""}
              ${
                hiddenCount > 0
                  ? `<button class="proj-expand-btn ${isExpanded ? "expanded" : ""}" data-action="toggle-project" data-pid="${escapeHtml(group.id)}" title="${isExpanded ? "Mostrar solo la última conversación" : `Desplegar ${hiddenCount} conversación(es) más`}">
                      ${isExpanded ? `▴` : `▾ +${hiddenCount}`}
                    </button>`
                  : ""
              }
            </div>
          </div>
      `;

      for (const c of visibleItems) {
        const isTargeted = state.targetMode === `conv:${c.id}`;
        const timeStr = formatShortTime(c.is_running ? c.started_at : c.last_modified_ts, c.is_running);
        const justFinished = !c.is_running && !c.waiting_for_user && c.last_modified_ts > 0 && nowSec - c.last_modified_ts < 90;

        const stepsOpen =
          c.steps_total > 0 &&
          (state.expandedSteps.has(c.id) || (c.is_running && !state.userCollapsedSteps.has(c.id)));
        const agentsOpen =
          c.agents_total > 0 &&
          (state.expandedAgents.has(c.id) || (c.agents_active > 0 && !state.userCollapsedAgents.has(c.id)));

        const phaseTone = c.is_running ? "phase-active" : c.waiting_for_user ? "phase-waiting" : "phase-done";
        const badgeText = c.status_badge || (c.is_running ? "Pensando..." : c.waiting_for_user ? "Atención" : "Terminó");

        let primaryActionHtml = "";
        if (c.has_plan) {
          const planCls = c.plan_needs_review ? "plan-warn" : "plan-has";
          const planTitle = c.plan_needs_review ? "Revisar Plan pendiente" : "Abrir Plan / Artefactos";
          primaryActionHtml = `
            <button class="micro-btn ${planCls}" data-action="plan" data-cid="${escapeHtml(c.id)}" title="${planTitle}" aria-label="${planTitle}">
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
              ${c.plan_needs_review ? "! Plan" : "Plan"}
            </button>
          `;
        } else {
          // No plan file -> show exact live model phase status pill (Pensando, Comando, Editando, Tarea, Terminó...)
          primaryActionHtml = `
            <button class="micro-btn phase-pill ${phaseTone}" data-action="plan" data-cid="${escapeHtml(c.id)}" title="${escapeHtml(badgeText)} · Clic para ver detalle">
              ${phaseIconSvg(c.model_phase)}
              <span>${escapeHtml(badgeText)}</span>
            </button>
          `;
        }

        html += `
          <article class="conv-card state-${c.state} ${justFinished ? "just-finished" : ""} ${isTargeted ? "is-targeted" : ""}">
            <div class="conv-head">
              <span class="status-dot ${c.state === "running" ? "running" : c.state === "attention" ? "attention" : "done"}"></span>
              <span class="conv-title" title="${escapeHtml(c.title)}">${escapeHtml(c.title)}</span>
              ${!c.is_running && !c.waiting_for_user && c.has_plan ? `<span class="card-done-pill">✓</span>` : ""}
              <span class="conv-time">${escapeHtml(timeStr)}</span>
            </div>

            ${c.is_running ? `<div class="run-bar"><div class="run-bar-fill"></div></div>` : ""}

            <div class="conv-activity" title="${escapeHtml(c.activity)}">${escapeHtml(c.activity)}</div>
            ${c.sub_activity ? `<div class="conv-sub-activity" title="${escapeHtml(c.sub_activity)}">▸ ${escapeHtml(c.sub_activity)}</div>` : ""}

            <div class="conv-actions">
              ${primaryActionHtml}

              ${
                c.steps_total > 0
                  ? `<button class="micro-btn ${stepsOpen ? "active" : ""}" data-action="toggle-steps" data-cid="${escapeHtml(c.id)}" title="Tareas (${c.steps_done}/${c.steps_total})">
                      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>
                      ${c.steps_done}/${c.steps_total}
                    </button>`
                  : ""
              }

              ${
                c.agents_total > 0
                  ? `<button class="micro-btn ${agentsOpen ? "active" : ""}" data-action="toggle-agents" data-cid="${escapeHtml(c.id)}" title="Agentes (${c.agents_active} activos / ${c.agents_total})">
                      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="9" cy="10" r="1.3" fill="currentColor"/><circle cx="15" cy="10" r="1.3" fill="currentColor"/><path d="M9 15h6"/></svg>
                      ${c.agents_active > 0 ? `${c.agents_active}/` : ""}${c.agents_total}
                    </button>`
                  : ""
              }

              <button class="micro-btn icon-only push-right ${isTargeted ? "active" : ""}" data-action="target" data-cid="${escapeHtml(c.id)}" title="Fijar como destino del prompt">
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.5"/></svg>
              </button>
              <button class="micro-btn icon-only" data-action="open-agy" data-cid="${escapeHtml(c.id)}" title="Abrir en Antigravity Desktop">
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" x2="21" y1="14" y2="3"/></svg>
              </button>
            </div>

            ${stepsOpen ? renderStepsBlock(c) : ""}
            ${agentsOpen ? renderAgentsBlock(c) : ""}
          </article>
        `;
      }
      html += `</section>`;
    }

    feed.innerHTML = html;
    feed.scrollTop = scrollTop;
  }

  function renderStepsBlock(c) {
    const pct = c.steps_total > 0 ? Math.round((c.steps_done / c.steps_total) * 100) : 0;
    const glyph = (st) => (st === "done" ? "✓" : st === "in_progress" ? "●" : st === "failed" ? "✕" : st === "skipped" ? "–" : "○");
    const items = (c.steps || [])
      .map(
        (s) => `
        <li class="step-item ${escapeHtml(s.status)}">
          <span class="step-glyph">${glyph(s.status)}</span>
          <span>${escapeHtml(s.title)}</span>
        </li>
      `
      )
      .join("");
    return `
      <div class="sub-panel">
        <div class="steps-track"><div class="steps-fill" style="width:${pct}%"></div></div>
        <ul class="steps-list">${items}</ul>
      </div>
    `;
  }

  function renderAgentsBlock(c) {
    const rows = (c.agents || [])
      .map(
        (a) => `
        <div class="agent-row ${a.is_running ? "running" : ""}">
          <span class="status-dot ${a.is_running ? "running" : "done"}"></span>
          <span class="agent-role" title="${escapeHtml(a.role)}">${escapeHtml(a.role)}</span>
          <span class="agent-act" title="${escapeHtml(a.activity)}">${escapeHtml(a.activity)}</span>
        </div>
      `
      )
      .join("");
    return `<div class="sub-panel"><div class="agents-list">${rows}</div></div>`;
  }

  // ==================== ORB CLICK vs DRAG ====================
  function bindOrbDragAndClick() {
    const orb = $("orbShell");
    let dragging = false;
    let moved = false;
    let startScreenX = 0;
    let startScreenY = 0;
    let startWinX = 0;
    let startWinY = 0;

    orb.addEventListener("pointerdown", async (e) => {
      if (e.button !== 0) return;
      dragging = true;
      moved = false;
      startScreenX = e.screenX;
      startScreenY = e.screenY;
      orb.setPointerCapture(e.pointerId);
      const a = api();
      if (a) {
        const pos = await a.get_window_pos();
        startWinX = pos.x || 0;
        startWinY = pos.y || 0;
      }
    });

    orb.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = Math.round((e.screenX - startScreenX) * (window.devicePixelRatio || 1));
      const dy = Math.round((e.screenY - startScreenY) * (window.devicePixelRatio || 1));
      if (!moved && Math.hypot(dx, dy) > 6) moved = true;
      if (moved && api()) {
        api().move_window(startWinX + dx, startWinY + dy);
      }
    });

    const endDrag = async (e) => {
      if (!dragging) return;
      dragging = false;
      try { orb.releasePointerCapture(e.pointerId); } catch (_) {}
      if (!moved && api()) {
        await api().set_orb_mode(false);
        await refreshState(true);
      }
    };

    orb.addEventListener("pointerup", endDrag);
    orb.addEventListener("pointercancel", () => { dragging = false; });
  }

  // ==================== PLAN & SETTINGS MODALS (0ms INSTANT) ====================
  function findConvById(cid) {
    return ((state.snapshot && state.snapshot.conversations) || []).find((c) => c.id === cid) || null;
  }

  async function openPlanModal(cid) {
    const conv = findConvById(cid);
    if (!conv) return;
    state.planModalConvId = cid;
    $("planModalTitle").textContent = conv.title;
    $("planOverlay").classList.remove("hidden");
    const a = api();
    if (a) await a.set_modal_open(true);

    const tabs = $("planArtifactTabs");
    const artifacts = conv.artifacts || [];

    if (artifacts.length === 0) {
      state.planModalPath = null;
      tabs.classList.add("hidden");
      $("planSummaryBox").classList.add("hidden");
      $("planOpenFileBtn").classList.add("hidden");
      $("planOpenFolderBtn").classList.toggle("hidden", !conv.workspace_path);

      let fallback = `<h2>Estado</h2><p>${escapeHtml(conv.activity)}</p>`;
      if (conv.steps && conv.steps.length) {
        fallback += `<h2>Tareas (${conv.steps_done}/${conv.steps_total})</h2><ul>`;
        for (const s of conv.steps) {
          const mark = s.status === "done" ? "✓" : s.status === "in_progress" ? "◐" : "○";
          fallback += `<li class="md-check ${escapeHtml(s.status)}"><span class="chk">${mark}</span> ${escapeHtml(s.title)}</li>`;
        }
        fallback += `</ul>`;
      } else {
        fallback += `<p style="color:#94a3b8;">Sin archivo de plan generado aún.</p>`;
      }
      $("planHtmlContent").innerHTML = fallback;
      return;
    }

    $("planOpenFileBtn").classList.remove("hidden");
    $("planOpenFolderBtn").classList.remove("hidden");

    if (artifacts.length > 1) {
      tabs.classList.remove("hidden");
      tabs.innerHTML = artifacts
        .map((art, i) => `<button class="artifact-tab ${i === 0 ? "active" : ""}" data-art-path="${escapeHtml(art.path)}">${art.request_feedback ? "★ " : ""}${escapeHtml(art.name)}</button>`)
        .join("");
    } else {
      tabs.classList.add("hidden");
    }
    await loadArtifact(artifacts[0].path);
  }

  async function loadArtifact(path) {
    state.planModalPath = path;
    $("planHtmlContent").innerHTML = `<p style="color:#94a3b8;">Cargando...</p>`;
    document.querySelectorAll("#planArtifactTabs .artifact-tab").forEach((b) => b.classList.toggle("active", b.dataset.artPath === path));
    const a = api();
    if (!a) return;
    const res = await a.read_artifact(path);
    if (!res || !res.ok) {
      $("planHtmlContent").innerHTML = `<p style="color:#f87171;">${escapeHtml((res && res.error) || "Error")}</p>`;
      return;
    }
    const sumBox = $("planSummaryBox");
    if (res.summary) {
      sumBox.textContent = (res.request_feedback ? "★ " : "") + res.summary;
      sumBox.classList.remove("hidden");
    } else {
      sumBox.classList.add("hidden");
    }
    $("planHtmlContent").innerHTML = res.html;
    $("planModalBody").scrollTop = 0;
  }

  function closePlanModal() {
    $("planOverlay").classList.add("hidden");
    state.planModalConvId = null;
    state.planModalPath = null;
    if (api()) api().set_modal_open(false);
  }

  function openSettingsModal() {
    // 0ms pure-DOM render using pre-cached state.audioDevices (no PortAudio/COM calls!)
    const sel = $("setMicDevice");
    let html = `<option value="">Predeterminado</option>`;
    for (const d of state.audioDevices || []) {
      html += `<option value="${d.index}">${escapeHtml(d.name)}</option>`;
    }
    sel.innerHTML = html;
    const saved = state.config.audio_device_index;
    sel.value = saved === null || saved === undefined ? "" : String(saved);

    $("settingsOverlay").classList.remove("hidden");
    if (api()) api().set_modal_open(true);
  }

  function closeSettingsModal() {
    $("settingsOverlay").classList.add("hidden");
    if (api()) api().set_modal_open(false);
  }

  // ==================== QUICK PROMPT & VOICE ====================
  async function sendQuickPrompt() {
    const ta = $("promptInput");
    const text = ta.value.trim();
    if (!text) {
      ta.focus();
      return;
    }
    const a = api();
    if (!a) return;

    let targetTitle = "";
    let targetId = "";
    let newConvo = false;
    if (state.targetMode === "__new__") newConvo = true;
    else if (state.targetMode.startsWith("conv:")) {
      targetId = state.targetMode.slice(5);
      const conv = findConvById(targetId);
      if (conv) targetTitle = conv.title;
    }

    const autoSend = state.config.auto_send_prompt !== false;
    $("sendPromptBtn").disabled = true;
    showToast("Enviando...", "ok");
    try {
      const res = await a.send_prompt(text, targetTitle, newConvo, autoSend, targetId);
      if (res && res.ok) {
        ta.value = "";
        autoResizeTextarea();
        showToast(res.message || "Enviado", res.fallback_clipboard ? "warn" : "ok");
      } else {
        showToast((res && res.error) || "Error al enviar", res && res.fallback_clipboard ? "warn" : "err");
      }
    } finally {
      $("sendPromptBtn").disabled = false;
    }
  }

  async function toggleVoice() {
    if (state.transcribing) return;
    if (state.recording) await stopVoice();
    else await startVoice();
  }

  async function startVoice() {
    const a = api();
    if (!a) return;
    const res = await a.start_voice();
    if (!res || !res.ok) {
      showToast((res && res.error) || "Error de micrófono", "err");
      return;
    }
    state.recording = true;
    state.recStartedAt = Date.now();
    $("micBtn").classList.add("recording");
    $("voiceBanner").classList.remove("hidden", "transcribing");
    $("recDot").classList.remove("hidden");
    $("stopVoiceBtn").classList.remove("hidden");
    $("cancelVoiceBtn").classList.remove("hidden");

    if (state.levelTimer) clearInterval(state.levelTimer);
    state.levelTimer = setInterval(async () => {
      if (!state.recording || !api()) return;
      const secs = Math.floor((Date.now() - state.recStartedAt) / 1000);
      $("voiceStatusLabel").textContent = `${String(Math.floor(secs / 60)).padStart(2, "0")}:${String(secs % 60).padStart(2, "0")}`;
      try {
        const level = Number((await api().get_voice_level()) || 0);
        document.querySelectorAll("#waveform .wave-bar").forEach((b, i) => {
          const j = 0.5 + 0.5 * Math.sin(Date.now() / 80 + i * 0.9);
          b.style.height = `${Math.max(3, Math.min(15, Math.round(3 + level * 13 * j)))}px`;
        });
      } catch (_) {}
    }, 80);
  }

  async function cancelVoice() {
    if (state.levelTimer) clearInterval(state.levelTimer);
    state.recording = false;
    state.transcribing = false;
    $("micBtn").classList.remove("recording");
    $("voiceBanner").classList.add("hidden");
    if (api()) await api().cancel_voice();
  }

  async function stopVoice() {
    if (!state.recording || !api()) return;
    if (state.levelTimer) clearInterval(state.levelTimer);
    state.recording = false;
    state.transcribing = true;
    $("micBtn").classList.remove("recording");
    $("voiceBanner").classList.add("transcribing");
    $("recDot").classList.add("hidden");
    $("stopVoiceBtn").classList.add("hidden");
    $("cancelVoiceBtn").classList.add("hidden");
    $("voiceStatusLabel").textContent = "Transcribiendo...";

    try {
      const res = await api().stop_voice();
      $("voiceBanner").classList.add("hidden");
      state.transcribing = false;
      if (res && res.ok && res.text) {
        const ta = $("promptInput");
        ta.value = ta.value.trim() ? `${ta.value.trim()} ${res.text}` : res.text;
        autoResizeTextarea();
        ta.focus();
        showToast("Audio transcrito", "ok");
        if (state.config.auto_send_after_voice) await sendQuickPrompt();
      } else {
        showToast((res && res.error) || "Sin texto", "warn");
      }
    } catch (_) {
      $("voiceBanner").classList.add("hidden");
      state.transcribing = false;
      showToast("Error de audio", "err");
    }
  }

  // ==================== EVENTS ====================
  function bindEvents() {
    bindOrbDragAndClick();

    // Instant same-frame Orb <-> Panel switch whenever Win32 SetWindowPos resizes the viewport!
    window.addEventListener("resize", () => {
      const wasOrb = state.orbMode;
      syncModeFromViewport();
      if (wasOrb && !state.orbMode) {
        renderProjectSelect();
        renderTargetSelect();
        renderFeed(true);
      }
    });

    document.querySelectorAll("select").forEach((sel) => {
      sel.addEventListener("mousedown", () => api() && api().suppress_blur(3.0));
      sel.addEventListener("change", () => api() && api().suppress_blur(0.5));
    });

    $("wakeBtn").addEventListener("click", () => {
      updateConfig({ wake_word_enabled: !(state.config.wake_word_enabled !== false) });
    });
    $("lockOpenBtn").addEventListener("click", () => {
      updateConfig({ auto_collapse_on_blur: !(state.config.auto_collapse_on_blur !== false) });
    });
    $("soundBtn").addEventListener("click", () => {
      updateConfig({ sound_enabled: !(state.config.sound_enabled !== false) });
    });
    $("autoSendBtn").addEventListener("click", () => {
      updateConfig({ auto_send_prompt: !(state.config.auto_send_prompt !== false) });
    });
    $("toOrbBtn").addEventListener("click", () => api() && api().set_orb_mode(true));
    $("focusAgyBtn").addEventListener("click", () => api() && api().open_conversation(""));
    $("settingsBtn").addEventListener("click", openSettingsModal);
    $("closeSettingsBtn").addEventListener("click", closeSettingsModal);
    $("settingsDoneBtn").addEventListener("click", closeSettingsModal);
    $("closePlanBtn").addEventListener("click", closePlanModal);
    $("settingsQuitBtn").addEventListener("click", () => api() && api().quit_app());

    $("searchToggleBtn").addEventListener("click", () => {
      const inp = $("searchInput");
      inp.classList.toggle("hidden");
      if (!inp.classList.contains("hidden")) inp.focus();
      else {
        inp.value = "";
        state.searchQuery = "";
        renderFeed(true);
      }
    });

    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        state.filterMode = btn.dataset.filter;
        renderFeed(true);
      });
    });

    $("projectSelect").addEventListener("change", (e) => {
      state.projectId = e.target.value;
      renderFeed(true);
    });
    $("searchInput").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderFeed(true);
    });
    $("promptTargetSelect").addEventListener("change", (e) => {
      state.targetMode = e.target.value;
      renderFeed(true);
    });

    $("feed").addEventListener("click", async (e) => {
      const btn = e.target.closest("button[data-action]");
      if (!btn) return;
      const action = btn.dataset.action;

      if (action === "toggle-project") {
        const pid = btn.dataset.pid;
        if (state.expandedProjects.has(pid)) state.expandedProjects.delete(pid);
        else state.expandedProjects.add(pid);
        renderFeed(true);
        return;
      }

      const cid = btn.dataset.cid;
      const conv = findConvById(cid);
      if (!conv) return;

      if (action === "plan") {
        await openPlanModal(cid);
      } else if (action === "toggle-steps") {
        const open = state.expandedSteps.has(cid) || (conv.is_running && !state.userCollapsedSteps.has(cid));
        if (open) { state.expandedSteps.delete(cid); state.userCollapsedSteps.add(cid); }
        else { state.expandedSteps.add(cid); state.userCollapsedSteps.delete(cid); }
        renderFeed(true);
      } else if (action === "toggle-agents") {
        const open = state.expandedAgents.has(cid) || (conv.agents_active > 0 && !state.userCollapsedAgents.has(cid));
        if (open) { state.expandedAgents.delete(cid); state.userCollapsedAgents.add(cid); }
        else { state.expandedAgents.add(cid); state.userCollapsedAgents.delete(cid); }
        renderFeed(true);
      } else if (action === "target") {
        const val = `conv:${cid}`;
        state.targetMode = state.targetMode === val ? "__current__" : val;
        const sel = $("promptTargetSelect");
        if (!Array.from(sel.options).some((o) => o.value === val)) {
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = `${conv.project_name}: ${conv.title}`.slice(0, 44);
          sel.appendChild(opt);
        }
        sel.value = state.targetMode;
        renderFeed(true);
        $("promptInput").focus();
      } else if (action === "open-agy") {
        if (api()) api().open_conversation(conv.title);
      }
    });

    $("planArtifactTabs").addEventListener("click", (e) => {
      const tab = e.target.closest(".artifact-tab");
      if (tab && tab.dataset.artPath) loadArtifact(tab.dataset.artPath);
    });
    $("planOpenFileBtn").addEventListener("click", () => api() && state.planModalPath && api().open_path(state.planModalPath, false));
    $("planOpenFolderBtn").addEventListener("click", () => {
      if (!api()) return;
      if (state.planModalPath) api().open_path(state.planModalPath, true);
      else {
        const c = findConvById(state.planModalConvId);
        if (c && c.workspace_path) api().open_path(c.workspace_path, false);
      }
    });
    $("planOpenAgyBtn").addEventListener("click", () => {
      const c = findConvById(state.planModalConvId);
      if (api()) api().open_conversation(c ? c.title : "");
    });

    $("promptInput").addEventListener("input", autoResizeTextarea);
    $("promptInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendQuickPrompt();
      }
    });
    $("sendPromptBtn").addEventListener("click", sendQuickPrompt);
    $("micBtn").addEventListener("click", toggleVoice);
    $("stopVoiceBtn").addEventListener("click", stopVoice);
    $("cancelVoiceBtn").addEventListener("click", cancelVoice);

    $("setStartup").addEventListener("change", async (e) => {
      if (!api()) return;
      const res = await api().set_startup(e.target.checked);
      state.startupEnabled = Boolean(res && res.enabled);
      $("setStartup").checked = state.startupEnabled;
      showToast((res && res.message) || "Actualizado", res && res.ok ? "ok" : "err");
    });
    $("setAutoBlur").addEventListener("change", (e) => updateConfig({ auto_collapse_on_blur: e.target.checked }));
    $("setAutoUpdate").addEventListener("change", (e) => updateConfig({ auto_update_enabled: e.target.checked }));
    $("checkUpdateBtn").addEventListener("click", async () => {
      if (!api()) return;
      showToast("Buscando actualizaciones en GitHub...", "ok");
      const res = await api().check_updates();
      if (res && res.ok) {
        showToast(res.message || "Buscando actualizaciones...", "ok");
      }
    });
    $("setAlwaysOnTop").addEventListener("change", (e) => updateConfig({ always_on_top: e.target.checked }));
    $("setToast").addEventListener("change", (e) => updateConfig({ toast_enabled: e.target.checked }));
    $("setSound").addEventListener("change", (e) => updateConfig({ sound_enabled: e.target.checked }));
    $("setWakeEnabled").addEventListener("change", (e) => updateConfig({ wake_word_enabled: e.target.checked }));
    $("setWakeNewConv").addEventListener("change", (e) => updateConfig({ wake_new_conversation: e.target.checked }));
    $("setWakeRequirePrefix").addEventListener("change", (e) => updateConfig({ wake_require_prefix: e.target.checked }));
    $("setTtsEnabled").addEventListener("change", (e) => updateConfig({ tts_enabled: e.target.checked }));
    $("setAutoVoiceSend").addEventListener("change", (e) => updateConfig({ auto_send_after_voice: e.target.checked }));
    $("setVoiceLang").addEventListener("change", (e) => updateConfig({ voice_language: e.target.value }));
    $("setMicDevice").addEventListener("change", (e) => {
      updateConfig({ audio_device_index: e.target.value === "" ? null : Number(e.target.value) });
    });
    $("testAlertBtn").addEventListener("click", () => api() && api().test_alert());

    window.addEventListener("focus", () => refreshState(true));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!$("planOverlay").classList.contains("hidden")) closePlanModal();
        else if (!$("settingsOverlay").classList.contains("hidden")) closeSettingsModal();
        else if (state.recording) cancelVoice();
        else if (api()) api().set_orb_mode(true);
      } else if (e.altKey && e.key.toLowerCase() === "m") {
        e.preventDefault();
        toggleVoice();
      }
    });
  }

  function boot() {
    if (state.started) return;
    state.started = true;
    initWaveform();
    bindEvents();
    syncModeFromViewport();
    refreshState(true).then(scheduleNextPoll);
  }

  if (api()) {
    boot();
  } else {
    window.addEventListener("pywebviewready", boot, { once: true });
    const waitApi = setInterval(() => {
      if (api()) {
        clearInterval(waitApi);
        boot();
      }
    }, 80);
  }
})();
