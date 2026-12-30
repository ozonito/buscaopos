const REPO_URL = "https://github.com/ozonito/buscaopos";

const ADMIN_LEVELS = {
  0: { label: "Agencia Tributaria Canaria (ATC)", icon: "🏦" },
  1: { label: "1. Gobierno de Canarias", icon: "🏛️" },
  2: { label: "2. Cabildo de Gran Canaria", icon: "🏝️" },
  3: { label: "3. ULPGC", icon: "🎓" },
  4: { label: "4. Ayuntamientos y Otros", icon: "🏢" },
};

const GROUP_SECTIONS = {
  A1: { label: "Grupo A1", icon: "🎓" },
  A2: { label: "Grupo A2", icon: "📘" },
  C1: { label: "Grupo C1", icon: "📋" },
  C2: { label: "Grupo C2", icon: "📝" },
};

let dashboardData = null;
let showBajas = false;
let pendingBajaId = null;
let editingTramiteId = null;
let editingOffId = null;

const DEFAULT_BAJA_CAUSA = "Suspenso · A la espera de lista de reserva";
const SUGGESTED_BAJA_CAUSAS = [
  "Falta de pago de la tasa",
  "Exclusión definitiva / no admitido",
  "No presentado/a al examen",
  "Renuncia voluntaria",
  "Plazo de instancia vencido",
  "Proceso finalizado sin plaza",
];
const BAJA_CAUSAS_STORAGE_KEY = "buscaopos_baja_causas";
const BAJA_MOTIVOS_STORAGE_KEY = "buscaopos_baja_motivos";
const TRAMITE_OVERRIDES_STORAGE_KEY = "buscaopos_tramite_overrides";
const EXAM_OVERRIDES_STORAGE_KEY = "buscaopos_exam_overrides";

const DEFAULT_OFF_MOTIVO = "Pendiente de pagar la tasa";
const SUGGESTED_OFF_MOTIVOS = [
  "Pendiente de presentar instancia",
  "Pendiente de subir documentación",
  "Pendiente de decidir si me presento",
  "En pausa temporal",
];
const OFF_STATE_STORAGE_KEY = "buscaopos_off_state";
const OFF_MOTIVOS_STORAGE_KEY = "buscaopos_off_motivos";
const OFF_MEMORIZED_STORAGE_KEY = "buscaopos_off_motivos_memorizados";

function getOffStateMap() {
  try {
    return JSON.parse(localStorage.getItem(OFF_STATE_STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function setOffState(id, isOff) {
  const map = getOffStateMap();
  map[id] = Boolean(isOff);
  localStorage.setItem(OFF_STATE_STORAGE_KEY, JSON.stringify(map));
}

function getOffMotivosMap() {
  try {
    return JSON.parse(localStorage.getItem(OFF_MOTIVOS_STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function setOffMotivo(id, motivo) {
  const map = getOffMotivosMap();
  map[id] = String(motivo || "").trim() || DEFAULT_OFF_MOTIVO;
  localStorage.setItem(OFF_MOTIVOS_STORAGE_KEY, JSON.stringify(map));
}

function getMemorizedOffMotivos() {
  let saved = [];
  try {
    const raw = JSON.parse(localStorage.getItem(OFF_MEMORIZED_STORAGE_KEY) || "[]");
    if (Array.isArray(raw)) saved = raw;
  } catch {
    saved = [];
  }
  const result = [DEFAULT_OFF_MOTIVO];
  const seen = new Set([DEFAULT_OFF_MOTIVO.toLowerCase()]);
  saved.forEach((m) => {
    const clean = String(m || "").trim();
    if (clean && !seen.has(clean.toLowerCase())) {
      seen.add(clean.toLowerCase());
      result.push(clean);
    }
  });
  return result;
}

function memorizeOffMotivo(motivo) {
  const clean = String(motivo || "").trim();
  if (!clean) return;
  const current = getMemorizedOffMotivos();
  if (current.some((m) => m.toLowerCase() === clean.toLowerCase())) return;
  const customOnly = current.slice(1);
  customOnly.push(clean);
  localStorage.setItem(OFF_MEMORIZED_STORAGE_KEY, JSON.stringify(customOnly));
}

function getEffectiveOffInfo(p) {
  const stateMap = getOffStateMap();
  const motivosMap = getOffMotivosMap();
  const hasLocalState = Object.prototype.hasOwnProperty.call(stateMap, p.id);
  const isOff = hasLocalState ? Boolean(stateMap[p.id]) : Boolean(p.off_pausa);
  const motivo = motivosMap[p.id] || p.motivo_off || DEFAULT_OFF_MOTIVO;
  return { isOff, motivo };
}

function getPrimaryGrupo(p) {
  const g = String(p.grupo || "").toUpperCase();
  if (g.includes("A1")) return "A1";
  if (g.includes("A2")) return "A2";
  if (g.includes("C1")) return "C1";
  if (g.includes("C2")) return "C2";
  return "C2";
}

function matchesOrganismoFilter(p, filterVal) {
  if (filterVal === "all") return true;
  const hay = `${p.organismo || ""} ${p.administracion || ""}`.toLowerCase();
  if (filterVal === "aeat") return hay.includes("agencia estatal") || hay.includes("aeat");
  if (filterVal === "atc") return hay.includes("agencia tributaria canaria") || hay.includes("(atc)");
  if (filterVal === "gobcan") return hay.includes("gobierno de canarias") && !hay.includes("agencia tributaria");
  if (filterVal === "cabildo") return hay.includes("cabildo") || hay.includes("consejo insular") || hay.includes("autgc") || hay.includes("transporte");
  if (filterVal === "ulpgc") return hay.includes("ulpgc") || hay.includes("universidad de las palmas");
  if (filterVal === "otros") {
    return (
      !matchesOrganismoFilter(p, "aeat") &&
      !matchesOrganismoFilter(p, "atc") &&
      !matchesOrganismoFilter(p, "gobcan") &&
      !matchesOrganismoFilter(p, "cabildo") &&
      !matchesOrganismoFilter(p, "ulpgc")
    );
  }
  return true;
}

const COMMON_TRAMITE_STAGES = [
  {
    label: "Bases / Convocatoria",
    tramite: "Publicadas bases específicas y convocatoria oficial",
    siguiente: "Esperar cierre de instancias y lista provisional de admitidos y excluidos",
  },
  {
    label: "Lista provisional",
    tramite: "Publicada lista provisional de admitidos y excluidos",
    siguiente: "Esperar lista definitiva de admitidos y excluidos",
  },
  {
    label: "Lista definitiva",
    tramite: "Publicada lista definitiva de admitidos y excluidos",
    siguiente: "Esperar designación de Tribunal y fecha del primer ejercicio",
  },
  {
    label: "Tribunal y fecha examen",
    tramite: "Publicada lista definitiva, Tribunal y fecha de examen",
    siguiente: "Celebración del primer ejercicio en la fecha convocada",
  },
  {
    label: "Plantilla de respuestas",
    tramite: "Publicada plantilla de respuestas del ejercicio",
    siguiente: "Esperar calificaciones provisionales del ejercicio",
  },
  {
    label: "Calificaciones provisionales",
    tramite: "Publicadas calificaciones provisionales del ejercicio",
    siguiente: "Esperar plazo de alegaciones y calificaciones definitivas",
  },
  {
    label: "Calificaciones definitivas",
    tramite: "Publicadas calificaciones definitivas",
    siguiente: "Esperar siguiente ejercicio o fase de concurso / propuesta de nombramiento",
  },
  {
    label: "Lista de reserva",
    tramite: "Publicada la lista de reserva",
    siguiente: "Seguimiento de posibles llamamientos de la lista de reserva",
  },
];

function getTramiteOverrides() {
  try {
    return JSON.parse(localStorage.getItem(TRAMITE_OVERRIDES_STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function setTramiteOverride(id, ultimoTramite, siguientePaso) {
  const map = getTramiteOverrides();
  map[id] = {
    ultimo_tramite: String(ultimoTramite || "").trim(),
    siguiente_paso: String(siguientePaso || "").trim(),
  };
  localStorage.setItem(TRAMITE_OVERRIDES_STORAGE_KEY, JSON.stringify(map));
}

function clearTramiteOverride(id) {
  const map = getTramiteOverrides();
  if (id in map) {
    delete map[id];
    localStorage.setItem(TRAMITE_OVERRIDES_STORAGE_KEY, JSON.stringify(map));
  }
}

function inferTramiteFallback(p) {
  const txt = `${p.estado || ""} ${p.situacion_actual || ""} ${p.ultimo_documento_titulo || ""}`.toLowerCase();
  if (txt.includes("lista de reserva") && txt.includes("publicad")) {
    return {
      ultimo_tramite: "Publicada la lista de reserva",
      siguiente_paso: "Seguimiento de posibles llamamientos de la lista de reserva",
    };
  }
  if (txt.includes("calificaciones definitivas")) {
    return {
      ultimo_tramite: "Publicadas calificaciones definitivas",
      siguiente_paso: "Esperar propuesta de nombramiento y lista de reserva",
    };
  }
  if (txt.includes("calificaciones provisionales")) {
    return {
      ultimo_tramite: "Publicadas calificaciones provisionales",
      siguiente_paso: "Esperar fin de alegaciones y calificaciones definitivas",
    };
  }
  if (txt.includes("plantilla") || txt.includes("respuestas correctas")) {
    return {
      ultimo_tramite: "Publicada plantilla de respuestas del ejercicio",
      siguiente_paso: "Esperar calificaciones provisionales del ejercicio",
    };
  }
  if (txt.includes("lista definitiva") || txt.includes("listado definitivo")) {
    return {
      ultimo_tramite: "Publicada lista definitiva de admitidos y excluidos",
      siguiente_paso: txt.includes("fecha de examen") || txt.includes("fecha del ejercicio")
        ? "Celebración del ejercicio en la fecha convocada"
        : "Esperar convocatoria y fecha del primer ejercicio",
    };
  }
  if (txt.includes("lista provisional") || txt.includes("listado provisional")) {
    return {
      ultimo_tramite: "Publicada lista provisional de admitidos y excluidos",
      siguiente_paso: "Esperar lista definitiva de admitidos y excluidos",
    };
  }
  if (txt.includes("bases") || txt.includes("solicitud")) {
    return {
      ultimo_tramite: "Publicadas bases / convocatoria oficial",
      siguiente_paso: "Esperar cierre de instancias y lista provisional de admitidos y excluidos",
    };
  }
  return {
    ultimo_tramite: p.estado || "Sin trámite específico detectado aún",
    siguiente_paso: "Esperar próxima publicación oficial en el portal o boletín",
  };
}

function getEffectiveTramiteInfo(p) {
  const overrides = getTramiteOverrides();
  const ov = overrides[p.id];
  const fallback = inferTramiteFallback(p);
  const baseTramite = (p.ultimo_tramite || "").trim() || fallback.ultimo_tramite;
  const baseSiguiente = (p.siguiente_paso || "").trim() || fallback.siguiente_paso;
  if (ov && (ov.ultimo_tramite || ov.siguiente_paso)) {
    return {
      ultimo_tramite: ov.ultimo_tramite || baseTramite,
      siguiente_paso: ov.siguiente_paso || baseSiguiente,
      isOverridden: true,
    };
  }
  return {
    ultimo_tramite: baseTramite,
    siguiente_paso: baseSiguiente,
    isOverridden: false,
  };
}

function parseIsoDate(dateStr) {
  if (!dateStr || typeof dateStr !== "string") return null;
  const m = dateStr.trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (Number.isNaN(dt.getTime())) return null;
  return dt;
}

function formatDateEs(dateStr) {
  const m = String(dateStr || "").match(/^(\d{4})-(\d{2})-(\d{2})$/);
  return m ? `${m[3]}/${m[2]}/${m[1]}` : dateStr || "—";
}

function getExamOverrides() {
  try {
    return JSON.parse(localStorage.getItem(EXAM_OVERRIDES_STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function setExamOverride(id, fecha, hora, nota) {
  const map = getExamOverrides();
  map[id] = {
    fecha: String(fecha || "").trim(),
    hora: String(hora || "").trim(),
    nota: String(nota || "").trim(),
  };
  localStorage.setItem(EXAM_OVERRIDES_STORAGE_KEY, JSON.stringify(map));
}

function clearExamOverride(id) {
  const map = getExamOverrides();
  if (id in map) {
    delete map[id];
    localStorage.setItem(EXAM_OVERRIDES_STORAGE_KEY, JSON.stringify(map));
  }
}

function getEffectiveExamInfo(p) {
  const overrides = getExamOverrides();
  const localOv = overrides[p.id];
  const autoFecha = String(
    p.fecha_examen_auto || (!p.fecha_examen_manual ? p.fecha_examen : "") || ""
  ).trim();
  const serverFecha = String(p.fecha_examen || "").trim();
  const serverHora = String(p.hora_llamamiento || "").trim();
  const serverNota = String(p.fecha_examen_nota || "").trim();

  if (localOv && localOv.fecha) {
    return {
      fecha: localOv.fecha,
      hora: localOv.hora || "",
      nota: localOv.nota || "",
      isManual: true,
      hasLocalOverride: true,
      autoFecha,
    };
  }
  return {
    fecha: serverFecha,
    hora: serverHora,
    nota: serverNota,
    isManual: Boolean(p.fecha_examen_manual && serverFecha),
    hasLocalOverride: false,
    autoFecha,
  };
}

function getDaysUntilExam(dateStr) {
  const dt = parseIsoDate(dateStr);
  if (!dt) return null;
  const now = new Date();
  const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diffMs = dt.getTime() - todayMidnight.getTime();
  return Math.round(diffMs / 86400000);
}

function getLastUpdateDateStr(p) {
  // 1. Priorizar SIEMPRE la fecha real de publicación del último documento oficial
  if (parseIsoDate(p.ultimo_documento_fecha)) {
    return p.ultimo_documento_fecha.trim();
  }

  // 2. Solo si no hay ultimo_documento_fecha, buscar en el historial (evitando altas genéricas si hay otros hitos)
  const hist = Array.isArray(p.historial) ? p.historial : [];
  const realHist = hist.filter(
    (item) => !/alta solicitada desde el dashboard|ficha incorporada/i.test(String(item || ""))
  );
  const pool = realHist.length ? realHist : hist;
  const candidates = [];
  pool.forEach((item) => {
    const str = String(item || "");
    const esMatch = str.match(/\b(\d{2})\/(\d{2})\/(\d{4})\b/);
    if (esMatch) {
      const iso = `${esMatch[3]}-${esMatch[2]}-${esMatch[1]}`;
      if (parseIsoDate(iso)) candidates.push(iso);
    }
    const isoMatch = str.match(/\b(\d{4}-\d{2}-\d{2})\b/);
    if (isoMatch && parseIsoDate(isoMatch[1])) {
      candidates.push(isoMatch[1]);
    }
  });
  if (candidates.length > 0) {
    candidates.sort();
    return candidates[candidates.length - 1];
  }

  // 3. Último recurso: fecha de última revisión
  if (parseIsoDate(p.ultima_revision)) {
    return p.ultima_revision.trim();
  }
  return "";
}

function getDaysSinceUpdate(dateStr) {
  const dt = parseIsoDate(dateStr);
  if (!dt) return null;
  const now = new Date();
  const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diffMs = todayMidnight.getTime() - dt.getTime();
  return Math.max(0, Math.floor(diffMs / 86400000));
}

function getUpdateAgeInfo(p) {
  const hasRealPubDate = Boolean(parseIsoDate(p.ultimo_documento_fecha));
  const dateStr = getLastUpdateDateStr(p);
  const days = getDaysSinceUpdate(dateStr);
  if (days === null) {
    return {
      dateStr: "",
      days: null,
      isRecent: false,
      badgeHtml: `<span class="badge badge-stale-days" title="Sin fecha de publicación registrada">⏱️ Sin fecha</span>`,
    };
  }
  const isRecent = days < 15;
  let label;
  if (days === 0) {
    label = "⚡ Hoy (0 días)";
  } else if (days === 1) {
    label = "⚡ Hace 1 día";
  } else if (isRecent) {
    label = `⚡ Hace ${days} días`;
  } else if (days >= 60) {
    const months = Math.floor(days / 30);
    label = `⏱️ Hace ${days} días (~${months} meses)`;
  } else {
    label = `⏱️ Hace ${days} días`;
  }
  const cls = isRecent ? "badge badge-recent-yellow" : "badge badge-stale-days";
  const prefix = hasRealPubDate ? "Última publicación oficial" : "Última fecha registrada";
  const tooltip = `${prefix}: ${formatDateEs(dateStr)}`;
  return {
    dateStr,
    days,
    isRecent,
    badgeHtml: `<span class="${cls}" title="${escapeHtml(tooltip)}">${escapeHtml(label)}</span>`,
  };
}

function hasListaReservaPublicada(p) {
  if (p.lista_reserva_publicada) return true;
  const txt = `${p.estado || ""} ${p.situacion_actual || ""} ${p.ultimo_documento_titulo || ""}`.toLowerCase();
  if (txt.includes("a la espera") && !txt.includes("publicada la lista de reserva") && !txt.includes("publicación de la lista de reserva realizada")) {
    return false;
  }
  return /publicad[ao]\s+(la\s+)?lista de reserva|lista de reserva\s+publicad[ao]/i.test(txt);
}

function initTheme() {
  document.documentElement.setAttribute("data-theme", "dark");
  localStorage.setItem("buscaopos_theme", "dark");
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildReportIssueUrl(proceso) {
  const tramiteInfo = getEffectiveTramiteInfo(proceso);
  const title = encodeURIComponent(`[Entrenamiento] Ajuste en: ${proceso.titulo}`);
  const body = encodeURIComponent(
    `### Proceso afectado\n` +
    `- **ID**: \`${proceso.id}\`\n` +
    `- **Organismo**: ${proceso.organismo}\n` +
    `- **Grupo**: ${proceso.grupo || "—"}\n` +
    `- **URL**: ${proceso.url_portal || "—"}\n` +
    `- **Último trámite actual**: ${tramiteInfo.ultimo_tramite}\n` +
    `- **Siguiente paso actual**: ${tramiteInfo.siguiente_paso}\n\n` +
    `### Fallo detectado o cambio a aplicar\n` +
    `*(Indica qué ha fallado o el nuevo estado/siguiente paso que quieres fijar)*:\n` +
    `- **Último trámite vigente**: \n` +
    `- **Siguiente paso previsto**: \n`
  );
  return `${REPO_URL}/issues/new?labels=training-feedback&title=${title}&body=${body}`;
}

function renderStats(data) {
  document.getElementById("last-updated").textContent =
    `Actualizado: ${data.fecha_legible || "—"}`;
  document.getElementById("stat-procesos").textContent = data.resumen.total_procesos;
  document.getElementById("stat-fuentes").textContent =
    `${data.resumen.fuentes_ok}/${data.resumen.total_fuentes} OK`;
  document.getElementById("stat-novedades").textContent = data.resumen.novedades_recientes;
  document.getElementById("stat-ia").textContent = data.ia_activa ? "Activa" : "Modo reglas";
}

function renderProcesos() {
  const container = document.getElementById("procesos-container");
  const search = document.getElementById("search-input").value.trim().toLowerCase();
  const adminFilter = document.getElementById("filter-admin").value;
  const grupoFilter = document.getElementById("filter-grupo").value;
  const map = getIncursoMap();
  const allProcesos = dashboardData.procesos || [];

  const filtered = allProcesos.filter((p) => {
    const isIncurso = map[p.id] !== false;
    const hasReserva = hasListaReservaPublicada(p);
    if (!isIncurso && !hasReserva && !showBajas) return false;
    if (!matchesOrganismoFilter(p, adminFilter)) return false;
    if (grupoFilter !== "all" && getPrimaryGrupo(p) !== grupoFilter) return false;
    if (search) {
      const hay = `${p.titulo} ${p.organismo} ${p.cuerpo} ${p.grupo} ${p.estado} ${p.situacion_actual}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  const activeCount = allProcesos.filter((p) => map[p.id] !== false || hasListaReservaPublicada(p)).length;
  document.getElementById("stat-procesos").textContent = activeCount;
  updateSyncBajasBtn(allProcesos);

  if (filtered.length === 0) {
    container.innerHTML = `<div class="panel"><p class="muted">No hay procesos activos que coincidan con los filtros actuales.</p></div>`;
    return;
  }

  // Ordenar estrictamente por cuerpo/grupo: A1 -> A2 -> C1 -> C2
  const grouped = { A1: [], A2: [], C1: [], C2: [] };
  filtered.forEach((p) => {
    const grp = getPrimaryGrupo(p);
    grouped[grp].push(p);
  });

  let html = "";
  ["A1", "A2", "C1", "C2"].forEach((grp) => {
    const items = grouped[grp];
    if (!items.length) return;
    items.sort((a, b) => {
      const orgCmp = String(a.organismo || "").localeCompare(String(b.organismo || ""), "es");
      if (orgCmp !== 0) return orgCmp;
      return String(a.titulo || "").localeCompare(String(b.titulo || ""), "es");
    });
    const meta = GROUP_SECTIONS[grp];
    const grpClass = `group-${grp.toLowerCase()}`;
    html += `
      <section class="admin-section group-section ${grpClass}">
        <div class="admin-group-header">
          <h2>${meta.icon} ${meta.label}</h2>
          <span class="group-count-badge">${items.length} proceso(s)</span>
        </div>
        <div class="cards-grid">
          ${items.map((p) => renderCard(p, map[p.id] !== false)).join("")}
        </div>
      </section>
    `;
  });

  container.innerHTML = html;

  container.querySelectorAll("[data-open-modal]").forEach((btn) => {
    btn.addEventListener("click", () => openModal(btn.getAttribute("data-open-modal")));
  });

  container.querySelectorAll("[data-edit-tramite]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openTramiteEditModal(btn.getAttribute("data-edit-tramite"));
    });
  });

  container.querySelectorAll("[data-edit-exam]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openExamEditModal(btn.getAttribute("data-edit-exam"));
    });
  });

  container.querySelectorAll("[data-incurso-toggle]").forEach((input) => {
    input.addEventListener("change", () => {
      const id = input.getAttribute("data-incurso-toggle");
      if (!input.checked) {
        // Revertir visualmente hasta completar la doble confirmación de seguridad
        input.checked = true;
        openBajaConfirmModal(id);
        return;
      }
      setIncursoState(id, true);
      clearBajaMotivo(id);
      renderProcesos();
    });
  });

  container.querySelectorAll("[data-off-toggle]").forEach((input) => {
    input.addEventListener("change", () => {
      const id = input.getAttribute("data-off-toggle");
      setOffState(id, input.checked);
      renderProcesos();
    });
  });

  container.querySelectorAll("[data-edit-off-reason]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openOffReasonModal(btn.getAttribute("data-edit-off-reason"));
    });
  });
}

function getErrorSourcesMap() {
  const map = new Map();
  const saludErr = dashboardData?.salud?.fuentes_error;
  const list = Array.isArray(saludErr)
    ? saludErr
    : (dashboardData?.fuentes || []).filter((f) => f.estado_rastreo !== "ok");
  list.forEach((f) => {
    if (f.url) map.set(String(f.url).replace(/\/+$/, ""), f);
  });
  return map;
}

function renderHealthBanner(data) {
  const el = document.getElementById("health-banner");
  const badgesEl = document.getElementById("monitoring-summary-badges");
  const salud = data.salud || {};
  const iaError = salud.ia_estado === "error";
  const allFuentes = data.fuentes || [];
  const errSources = Array.isArray(salud.fuentes_error)
    ? salud.fuentes_error
    : allFuentes.filter((f) => f.estado_rastreo !== "ok");
  const okCount = allFuentes.length - errSources.length;

  if (badgesEl) {
    const parts = [
      `<span class="badge badge-ok">${okCount}/${allFuentes.length} OK</span>`,
    ];
    if (iaError) {
      parts.push(`<span class="badge badge-err">❌ Error IA</span>`);
    }
    if (errSources.length) {
      parts.push(`<span class="badge badge-err">⚠️ ${errSources.length} con aviso</span>`);
    }
    badgesEl.innerHTML = parts.join("");
  }

  if (!el) return;
  if (!iaError && !errSources.length) {
    el.style.display = "none";
    el.innerHTML = "";
    return;
  }

  let html = `<h3>🚨 Alerta de salud del rastreo automático</h3>`;
  if (iaError) {
    html += `<p><strong>❌ Fallo en el análisis con IA (Gemini):</strong> se han conservado los estados previos para reintentar automáticamente en la próxima pasada. Revisa manualmente tus procesos prioritarios.</p>`;
  }
  if (errSources.length) {
    const items = errSources
      .map(
        (f) =>
          `<li><strong>${escapeHtml(f.nombre)}</strong> (HTTP ${escapeHtml(f.http_status || "timeout")}) — <a href="${escapeHtml(f.url)}" target="_blank" rel="noopener">Abrir web manualmente →</a></li>`
      )
      .join("");
    html += `<p>⚠️ <strong>${errSources.length} portal(es) no accesibles automáticamente</strong> (respaldados en paralelo vía BOP/BOC; puedes revisarlos en 1 clic):</p><ul>${items}</ul>`;
  }
  el.innerHTML = html;
  el.style.display = "block";
}

function renderCard(p, isIncurso = true) {
  const docLink = p.ultimo_documento_url
    ? `<a class="btn btn-outline" href="${escapeHtml(p.ultimo_documento_url)}" target="_blank" rel="noopener" title="${escapeHtml(p.ultimo_documento_titulo || "Último documento publicado")}">📎 Último doc</a>`
    : `<span class="btn btn-outline btn-disabled" title="Sin documento publicado aún">📎 Sin doc</span>`;
  const examInfo = getEffectiveExamInfo(p);
  const examBadge = examInfo.fecha
    ? `<button type="button" class="badge badge-ok exam-badge-btn" data-edit-exam="${escapeHtml(p.id)}" title="${escapeHtml(examInfo.isManual ? "Fecha manual (clic para editar)" : "Fecha detectada automáticamente (clic para editar)")}">📅 Examen: ${escapeHtml(formatDateEs(examInfo.fecha))}${examInfo.hora ? " · " + escapeHtml(examInfo.hora) : ""}${examInfo.isManual ? " ✏️" : ""}</button>`
    : "";
  const reservaBadge = !isIncurso && hasListaReservaPublicada(p)
    ? `<span class="badge badge-ok">📋 Lista de reserva publicada</span>`
    : "";
  const ageInfo = getUpdateAgeInfo(p);
  const offInfo = getEffectiveOffInfo(p);
  const errMap = getErrorSourcesMap();
  const portalErr = p.url_portal ? errMap.get(String(p.url_portal).replace(/\/+$/, "")) : null;
  const portalErrBadge = portalErr
    ? `<span class="badge badge-err" title="El portal devolvió HTTP ${escapeHtml(portalErr.http_status || "error")}; revisa manualmente el enlace Web">⚠️ Portal HTTP ${escapeHtml(portalErr.http_status || "err")} · Revisar</span>`
    : "";
  const tramiteInfo = getEffectiveTramiteInfo(p);
  const editedPill = tramiteInfo.isOverridden
    ? `<span class="tramite-edited-pill" title="Corregido manualmente">Corregido</span>`
    : "";
  const motivosMap = getBajaMotivosMap();
  const motivoBaja = !isIncurso ? (motivosMap[p.id] || p.motivo_baja || DEFAULT_BAJA_CAUSA) : "";
  const bajaMotivoBadge = motivoBaja
    ? `<span class="badge badge-baja-motivo" title="Causa de baja registrada">🛑 ${escapeHtml(motivoBaja)}</span>`
    : "";
  const cardClasses = [
    "process-card",
    isIncurso ? "" : "is-baja",
    isIncurso && offInfo.isOff ? "is-off" : "",
    isIncurso && !offInfo.isOff && ageInfo.isRecent ? "is-recent-update" : "",
  ]
    .filter(Boolean)
    .join(" ");

  const offReasonBar = offInfo.isOff
    ? `<button type="button" class="off-reason-bar" data-edit-off-reason="${escapeHtml(p.id)}" title="Haz clic para cambiar o añadir otro motivo de pausa">` +
        `<span class="off-reason-text">⏸️ ${escapeHtml(offInfo.motivo)}</span>` +
        `<span class="off-reason-edit">✏️</span>` +
      `</button>`
    : "";

  return `
    <article class="${cardClasses}">
      <div>
        <div class="card-meta">
          <span class="badge">${escapeHtml(p.grupo)} · ${escapeHtml(p.sistema || "Proceso")}</span>
          ${ageInfo.badgeHtml}
          ${portalErrBadge}
          ${bajaMotivoBadge}
          ${reservaBadge}
          ${examBadge}
        </div>
        <h3 class="card-title">${escapeHtml(p.titulo)}</h3>
        <p class="card-org">${escapeHtml(p.organismo)}</p>
        <p class="card-cuerpo">${escapeHtml(p.cuerpo)}</p>
      </div>

      <div class="situacion-box">
        <div class="tramite-header">
          <h4>📌 Último trámite vigente ${editedPill}</h4>
        </div>
        <div class="tramite-main-row">
          <p class="tramite-headline">${escapeHtml(tramiteInfo.ultimo_tramite)}</p>
          <button
            class="btn-tramite-edit"
            type="button"
            data-edit-tramite="${escapeHtml(p.id)}"
            title="Corregir último trámite o siguiente paso"
            aria-label="Corregir último trámite"
          >✏️</button>
        </div>
        <div class="tramite-sub-block">
          <p class="siguiente-paso-line">
            <span class="siguiente-paso-label">↪ Siguiente paso:</span>
            ${escapeHtml(tramiteInfo.siguiente_paso)}
          </p>
          <p class="situacion-detail">${escapeHtml(p.situacion_actual || "Sin datos adicionales registrados todavía.")}</p>
        </div>
      </div>

      <div class="card-actions">
        <button class="btn btn-outline" type="button" data-open-modal="${escapeHtml(p.id)}">📄 Ficha</button>
        ${docLink}
        <a class="btn btn-outline" href="${escapeHtml(p.url_portal)}" target="_blank" rel="noopener">🔗 Web</a>
        <button class="btn btn-outline" type="button" data-edit-exam="${escapeHtml(p.id)}" title="Añadir o cambiar fecha de examen">📅</button>
        <label class="btn btn-outline incurso-btn" title="Activar o desactivar si estás incurso en este proceso">
          <span class="switch">
            <input type="checkbox" data-incurso-toggle="${escapeHtml(p.id)}" ${isIncurso ? "checked" : ""} />
            <span class="slider"></span>
          </span>
          <span>${isIncurso ? "Incurso" : "Baja"}</span>
        </label>
        <label class="btn btn-outline off-btn" title="Poner en pausa (Off) en gris sin ocultar la ficha">
          <span class="switch">
            <input type="checkbox" data-off-toggle="${escapeHtml(p.id)}" ${offInfo.isOff ? "checked" : ""} />
            <span class="slider slider-off"></span>
          </span>
          <span>Off</span>
        </label>
        ${offReasonBar}
        <a
          class="btn btn-outline card-report-btn"
          href="${escapeHtml(buildReportIssueUrl(p))}"
          target="_blank"
          rel="noopener"
          title="Reportar fallo o entrenar este proceso con sus datos ya rellenos"
        >🛠️ Reportar fallo / entrenar</a>
      </div>
    </article>
  `;
}

function openModal(id) {
  const p = (dashboardData.procesos || []).find((x) => x.id === id);
  if (!p) return;

  const modal = document.getElementById("process-modal");
  document.getElementById("modal-admin-badge").textContent =
    `${ADMIN_LEVELS[p.nivel_prioridad]?.label || p.administracion} · ${p.grupo}`;
  document.getElementById("modal-title").textContent = p.titulo;
  document.getElementById("modal-subtitle").textContent = `${p.organismo} — ${p.cuerpo}`;
  document.getElementById("modal-portal-link").href = p.url_portal || "#";
  document.getElementById("modal-report-link").href = buildReportIssueUrl(p);

  const modalDocLink = document.getElementById("modal-doc-link");
  if (p.ultimo_documento_url) {
    modalDocLink.href = p.ultimo_documento_url;
    modalDocLink.textContent = "📎 Último documento";
    modalDocLink.title = p.ultimo_documento_titulo || "Último documento publicado";
    modalDocLink.style.display = "inline-flex";
  } else {
    modalDocLink.style.display = "none";
  }

  const histHtml = (p.historial || []).length
    ? `<ul>${p.historial.map((h) => `<li>${escapeHtml(h)}</li>`).join("")}</ul>`
    : `<p class="muted">Sin hitos registrados todavía.</p>`;

  const examInfo = getEffectiveExamInfo(p);
  const examHtml = examInfo.fecha
    ? `<div><h4>Fecha de examen (${examInfo.isManual ? "Manual" : "Automática"})</h4><p style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin:0.25rem 0 0;"><strong>${escapeHtml(formatDateEs(examInfo.fecha))}</strong>${examInfo.hora ? ` · Llamamiento: <strong>${escapeHtml(examInfo.hora)}</strong>` : ""}${examInfo.nota ? ` · ${escapeHtml(examInfo.nota)}` : ""}<button type="button" class="btn-tramite-edit" data-modal-edit-exam="${escapeHtml(p.id)}">✏️ Editar fecha</button></p></div>`
    : `<div><h4>Fecha de examen</h4><p style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin:0.25rem 0 0;"><span class="muted">Sin fecha detectada todavía.</span><button type="button" class="btn-tramite-edit" data-modal-edit-exam="${escapeHtml(p.id)}">📅 Añadir manualmente</button></p></div>`;

  const ageInfo = getUpdateAgeInfo(p);
  const tramiteInfo = getEffectiveTramiteInfo(p);
  const editedPill = tramiteInfo.isOverridden
    ? `<span class="tramite-edited-pill">Corregido</span>`
    : "";
  const updateAgeHtml = `
    <div>
      <h4>Última actualización registrada</h4>
      <p style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin:0.25rem 0 0;">
        <strong>${escapeHtml(ageInfo.dateStr ? formatDateEs(ageInfo.dateStr) : "Sin fecha registrada")}</strong>
        ${ageInfo.badgeHtml}
      </p>
    </div>
  `;

  // El último apartado debe ser siempre la situación actual del proceso selectivo
  const modalBody = document.getElementById("modal-body");
  modalBody.innerHTML = `
    <div>
      <h4>Descripción</h4>
      <p>${escapeHtml(p.descripcion || "—")}</p>
    </div>
    ${updateAgeHtml}
    ${examHtml}
    <div>
      <h4>Historial de hitos y publicaciones (ordenado por fecha)</h4>
      ${histHtml}
    </div>
    <div class="situacion-box">
      <div class="tramite-header">
        <h4>📌 Último trámite vigente ${editedPill}</h4>
      </div>
      <div class="tramite-main-row">
        <p class="tramite-headline">${escapeHtml(tramiteInfo.ultimo_tramite)}</p>
        <button
          class="btn-tramite-edit"
          type="button"
          data-edit-tramite="${escapeHtml(p.id)}"
          title="Corregir último trámite o siguiente paso"
        >✏️ Corregir</button>
      </div>
      <div class="tramite-sub-block">
        <p class="siguiente-paso-line">
          <span class="siguiente-paso-label">↪ Siguiente paso:</span>
          ${escapeHtml(tramiteInfo.siguiente_paso)}
        </p>
        <p class="situacion-detail">${escapeHtml(p.situacion_actual || "Pendiente de actualización.")}</p>
      </div>
    </div>
  `;

  modalBody.querySelectorAll("[data-edit-tramite]").forEach((btn) => {
    btn.addEventListener("click", () => {
      modal.close();
      openTramiteEditModal(btn.getAttribute("data-edit-tramite"));
    });
  });

  modalBody.querySelectorAll("[data-modal-edit-exam]").forEach((btn) => {
    btn.addEventListener("click", () => {
      modal.close();
      openExamEditModal(btn.getAttribute("data-modal-edit-exam"));
    });
  });

  modal.showModal();
}

let calendarMonthOffset = 0;

const MONTH_NAMES_ES = [
  "enero", "febrero", "marzo", "abril", "mayo", "junio",
  "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
];
const WEEKDAYS_ES = ["L", "M", "X", "J", "V", "S", "D"];

function toIsoDate(year, monthIdx, day) {
  const mm = String(monthIdx + 1).padStart(2, "0");
  const dd = String(day).padStart(2, "0");
  return `${year}-${mm}-${dd}`;
}

function renderExamsCalendar(items) {
  const calEl = document.getElementById("exams-calendar");
  if (!calEl) return;

  const examsByDate = new Map();
  (items || []).forEach((it) => {
    const key = it.info.fecha;
    if (!examsByDate.has(key)) examsByDate.set(key, []);
    examsByDate.get(key).push(it);
  });

  const now = new Date();
  const todayIso = toIsoDate(now.getFullYear(), now.getMonth(), now.getDate());
  const baseYear = now.getFullYear();
  const baseMonth = now.getMonth() + calendarMonthOffset;

  const monthsHtml = [0, 1, 2]
    .map((offset) => {
      const ref = new Date(baseYear, baseMonth + offset, 1);
      const y = ref.getFullYear();
      const m = ref.getMonth();
      const isActualCurrentMonth = y === now.getFullYear() && m === now.getMonth();
      const isLeftCard = offset === 0;
      const daysInMonth = new Date(y, m + 1, 0).getDate();
      // Monday-first weekday index (0 = Mon .. 6 = Sun)
      const firstWeekday = (ref.getDay() + 6) % 7;

      const cells = [];
      for (let i = 0; i < firstWeekday; i++) {
        cells.push(`<span class="cal-day is-empty" aria-hidden="true"></span>`);
      }

      const monthExams = [];
      for (let d = 1; d <= daysInMonth; d++) {
        const iso = toIsoDate(y, m, d);
        const dow = (firstWeekday + d - 1) % 7;
        const dayExams = examsByDate.get(iso) || [];
        const classes = ["cal-day"];
        if (dow >= 5) classes.push("is-weekend");
        if (iso === todayIso) classes.push("is-today");

        if (dayExams.length) {
          dayExams.forEach((ex) => monthExams.push({ day: d, ...ex }));
          classes.push("has-exam");
          const minDays = Math.min(...dayExams.map((x) => x.daysUntil));
          if (minDays < 0) {
            classes.push("is-exam-past");
          } else if (minDays <= 15) {
            classes.push("is-exam-soon");
          } else {
            classes.push("is-exam-future");
          }
          const tooltip = dayExams
            .map(
              (x) =>
                `${x.proceso.titulo}${x.info.hora ? " (" + x.info.hora + ")" : ""} · ${x.proceso.organismo}`
            )
            .join(" | ");
          const primaryId = dayExams[0].proceso.id;
          cells.push(
            `<button type="button" class="${classes.join(" ")}" data-cal-open="${escapeHtml(primaryId)}" title="${escapeHtml(tooltip)}">` +
              `<span>${d}</span><span class="cal-exam-dot"></span>` +
            `</button>`
          );
        } else {
          cells.push(`<span class="${classes.join(" ")}">${d}</span>`);
        }
      }

      const monthBadge = isActualCurrentMonth
        ? `<span class="badge">Mes actual</span>`
        : monthExams.length
          ? `<span class="badge badge-ok">${monthExams.length} examen(es)</span>`
          : "";

      const legendHtml = monthExams.length
        ? `<div class="cal-month-exams">${monthExams
            .map((ex) => {
              const cls =
                ex.daysUntil < 0
                  ? "cal-month-exam-item is-past"
                  : ex.daysUntil <= 15
                    ? "cal-month-exam-item is-soon"
                    : "cal-month-exam-item";
              return (
                `<button type="button" class="${cls}" data-cal-open="${escapeHtml(ex.proceso.id)}">` +
                  `<span class="cal-month-exam-day">${ex.day} ${MONTH_NAMES_ES[m].slice(0, 3)}</span>` +
                  `<span>${escapeHtml(ex.proceso.titulo)}${ex.info.hora ? " (" + escapeHtml(ex.info.hora) + ")" : ""}</span>` +
                `</button>`
              );
            })
            .join("")}</div>`
        : `<p class="cal-month-no-exams">Sin exámenes anunciados este mes</p>`;

      return `
        <div class="cal-month-card ${isLeftCard ? "is-current-month" : ""}">
          <div class="cal-month-header">
            <h3 class="cal-month-title">${MONTH_NAMES_ES[m]} ${y}</h3>
            ${monthBadge}
          </div>
          <div class="cal-weekdays">
            ${WEEKDAYS_ES.map((w) => `<span>${w}</span>`).join("")}
          </div>
          <div class="cal-days-grid">
            ${cells.join("")}
          </div>
          ${legendHtml}
        </div>
      `;
    })
    .join("");

  calEl.innerHTML = monthsHtml;
  calEl.querySelectorAll("[data-cal-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      openModal(btn.getAttribute("data-cal-open"));
    });
  });

  // Reseña en pequeño debajo del calendario para exámenes posteriores a los 3 meses mostrados
  const beyondEl = document.getElementById("exams-beyond-note");
  if (beyondEl) {
    const windowEnd = new Date(baseYear, baseMonth + 3, 0);
    const windowEndIso = toIsoDate(
      windowEnd.getFullYear(),
      windowEnd.getMonth(),
      windowEnd.getDate()
    );
    const lastMonthLabel = `${MONTH_NAMES_ES[windowEnd.getMonth()]} ${windowEnd.getFullYear()}`;
    const beyondItems = (items || [])
      .filter((it) => it.info.fecha > windowEndIso)
      .sort((a, b) => a.info.fecha.localeCompare(b.info.fecha));

    if (!beyondItems.length) {
      beyondEl.style.display = "none";
      beyondEl.innerHTML = "";
    } else {
      beyondEl.style.display = "flex";
      beyondEl.innerHTML =
        `<span class="exams-beyond-label">📌 Más allá de ${escapeHtml(lastMonthLabel)}:</span>` +
        beyondItems
          .map((it) => {
            const dt = parseIsoDate(it.info.fecha);
            const shortDate = dt
              ? `${dt.getDate()} ${MONTH_NAMES_ES[dt.getMonth()].slice(0, 3)} ${dt.getFullYear()}`
              : formatDateEs(it.info.fecha);
            return (
              `<button type="button" class="exams-beyond-item" data-beyond-open="${escapeHtml(it.proceso.id)}" title="${escapeHtml(it.proceso.organismo)}">` +
                `<span class="exams-beyond-date">${escapeHtml(shortDate)}</span>` +
                `<span>${escapeHtml(it.proceso.titulo)}${it.info.hora ? " (" + escapeHtml(it.info.hora) + ")" : ""}</span>` +
              `</button>`
            );
          })
          .join("");
      beyondEl.querySelectorAll("[data-beyond-open]").forEach((btn) => {
        btn.addEventListener("click", () => {
          openModal(btn.getAttribute("data-beyond-open"));
        });
      });
    }
  }
}

function renderExamsPanel() {
  const el = document.getElementById("exams-list");
  if (!el || !dashboardData) return;

  const map = getIncursoMap();
  const activeProcesos = (dashboardData.procesos || []).filter(
    (p) => map[p.id] !== false || hasListaReservaPublicada(p)
  );

  const items = activeProcesos
    .map((p) => {
      const info = getEffectiveExamInfo(p);
      if (!info.fecha || !parseIsoDate(info.fecha)) return null;
      const daysUntil = getDaysUntilExam(info.fecha);
      return { proceso: p, info, daysUntil };
    })
    .filter(Boolean);

  // Ordenar: próximos primero (más cercanos arriba), pasados al final (más recientes arriba)
  items.sort((a, b) => {
    const aPast = a.daysUntil < 0;
    const bPast = b.daysUntil < 0;
    if (aPast !== bPast) return aPast ? 1 : -1;
    if (!aPast) return a.daysUntil - b.daysUntil;
    return b.daysUntil - a.daysUntil;
  });

  renderExamsCalendar(items);

  if (!items.length) {
    el.innerHTML = `<p class="muted" style="margin:0;">Sin fechas de examen detectadas automáticamente todavía. Pulsa <strong>➕ Añadir / editar fecha</strong> para registrar una fecha manualmente.</p>`;
    return;
  }

  el.innerHTML = items
    .map(({ proceso: p, info, daysUntil }) => {
      let countdownText;
      let rowCls = "exam-row";
      let countdownBadgeCls = "badge";
      if (daysUntil === 0) {
        countdownText = "🔥 ¡HOY!";
        rowCls += " is-soon";
        countdownBadgeCls = "badge badge-recent-yellow";
      } else if (daysUntil === 1) {
        countdownText = "⏰ Mañana (1 día)";
        rowCls += " is-soon";
        countdownBadgeCls = "badge badge-recent-yellow";
      } else if (daysUntil > 1 && daysUntil <= 15) {
        countdownText = `⏳ En ${daysUntil} días`;
        rowCls += " is-soon";
        countdownBadgeCls = "badge badge-recent-yellow";
      } else if (daysUntil > 15) {
        countdownText = `📅 En ${daysUntil} días`;
        countdownBadgeCls = "badge badge-ok";
      } else {
        countdownText = `✓ Hace ${Math.abs(daysUntil)} día(s)`;
        rowCls += " is-past";
        countdownBadgeCls = "badge badge-muted";
      }

      const sourcePill = info.isManual
        ? `<span class="exam-source-pill is-manual" title="Fecha establecida manualmente">✏️ Manual</span>`
        : `<span class="exam-source-pill" title="Fecha detectada automáticamente por Buscaopos">🤖 Auto</span>`;

      const autoDiffHtml =
        info.isManual && info.autoFecha && info.autoFecha !== info.fecha
          ? `<span class="badge badge-muted" title="Fecha detectada automáticamente en la web">Auto: ${escapeHtml(formatDateEs(info.autoFecha))}</span>`
          : "";

      return `
        <div class="${rowCls}">
          <div class="exam-row-main">
            <div class="exam-date-box">
              <span class="exam-date-day">${escapeHtml(formatDateEs(info.fecha))}</span>
              ${info.hora ? `<span class="exam-date-time">🕒 ${escapeHtml(info.hora)}</span>` : ""}
            </div>
            <div class="exam-row-info">
              <span class="exam-row-title">${escapeHtml(p.titulo)}</span>
              <span class="exam-row-sub">${escapeHtml(p.organismo)} · ${escapeHtml(p.grupo)}</span>
              ${info.nota ? `<span class="exam-row-note">📍 ${escapeHtml(info.nota)}</span>` : ""}
            </div>
          </div>
          <div class="exam-row-actions">
            <span class="${countdownBadgeCls}">${escapeHtml(countdownText)}</span>
            ${sourcePill}
            ${autoDiffHtml}
            <button type="button" class="btn btn-outline" data-exam-panel-edit="${escapeHtml(p.id)}" style="font-size:0.78rem;padding:0.3rem 0.65rem;">✏️ Editar</button>
          </div>
        </div>
      `;
    })
    .join("");

  el.querySelectorAll("[data-exam-panel-edit]").forEach((btn) => {
    btn.addEventListener("click", () => {
      openExamEditModal(btn.getAttribute("data-exam-panel-edit"));
    });
  });
}

function populateExamModalFields(processId) {
  const p = (dashboardData?.procesos || []).find((x) => x.id === processId);
  const fechaInput = document.getElementById("ee-fecha");
  const horaInput = document.getElementById("ee-hora");
  const notaInput = document.getElementById("ee-nota");
  const hintEl = document.getElementById("ee-auto-hint");
  const resetBtn = document.getElementById("ee-reset-btn");
  if (!p) return;

  const info = getEffectiveExamInfo(p);
  if (fechaInput) fechaInput.value = info.fecha || "";
  if (horaInput) horaInput.value = info.hora || "";
  if (notaInput) notaInput.value = info.nota || "";

  if (hintEl) {
    if (info.autoFecha) {
      hintEl.innerHTML = `🤖 Fecha detectada automáticamente en la web oficial: <strong>${escapeHtml(formatDateEs(info.autoFecha))}</strong>`;
      hintEl.style.display = "block";
    } else {
      hintEl.innerHTML = `ℹ️ No se ha detectado automáticamente ninguna fecha de examen para este proceso. Puedes introducirla manualmente aquí.`;
      hintEl.style.display = "block";
    }
  }
  if (resetBtn) {
    resetBtn.style.display = info.isManual || info.hasLocalOverride ? "inline-flex" : "none";
  }
}

function openExamEditModal(processId = "") {
  const modal = document.getElementById("exam-edit-modal");
  const select = document.getElementById("ee-process-select");
  if (!modal || !select || !dashboardData) return;

  const map = getIncursoMap();
  const activeProcesos = (dashboardData.procesos || []).filter(
    (p) => map[p.id] !== false || hasListaReservaPublicada(p)
  );
  if (!activeProcesos.length) return;

  select.innerHTML = activeProcesos
    .map((p) => {
      const info = getEffectiveExamInfo(p);
      const tag = info.fecha ? ` [${formatDateEs(info.fecha)}]` : "";
      return `<option value="${escapeHtml(p.id)}">${escapeHtml(p.titulo)} (${escapeHtml(p.grupo)})${escapeHtml(tag)}</option>`;
    })
    .join("");

  const targetId =
    processId && activeProcesos.some((p) => p.id === processId)
      ? processId
      : activeProcesos[0].id;
  select.value = targetId;
  populateExamModalFields(targetId);

  modal.showModal();
  document.getElementById("ee-fecha")?.focus();
}

function initExamEditModal() {
  const modal = document.getElementById("exam-edit-modal");
  const openBtn = document.getElementById("open-exam-modal-btn");
  const closeBtn = document.getElementById("ee-modal-close");
  const cancelBtn = document.getElementById("ee-cancel-btn");
  const resetBtn = document.getElementById("ee-reset-btn");
  const syncBtn = document.getElementById("ee-save-sync-btn");
  const select = document.getElementById("ee-process-select");
  const form = document.getElementById("exam-edit-form");
  const fechaInput = document.getElementById("ee-fecha");
  const horaInput = document.getElementById("ee-hora");
  const notaInput = document.getElementById("ee-nota");
  if (!modal || !form || !select) return;

  openBtn?.addEventListener("click", () => openExamEditModal());
  closeBtn?.addEventListener("click", () => modal.close());
  cancelBtn?.addEventListener("click", () => modal.close());

  select.addEventListener("change", () => {
    populateExamModalFields(select.value);
  });

  resetBtn?.addEventListener("click", () => {
    const pid = select.value;
    if (!pid) return;
    const p = (dashboardData?.procesos || []).find((x) => x.id === pid);
    clearExamOverride(pid);
    if (p && p.fecha_examen_manual) {
      const issueTitle = encodeURIComponent(`[Fecha examen] Restaurar automática: ${p.titulo}`);
      const issueBody = encodeURIComponent(
        `### Restaurar fecha de examen a modo automático\n` +
        `- **ID**: \`${p.id}\`\n` +
        `- **Modo**: restaurar\n`
      );
      window.open(
        `${REPO_URL}/issues/new?labels=training-feedback&title=${issueTitle}&body=${issueBody}`,
        "_blank",
        "noopener"
      );
    }
    modal.close();
    renderExamsPanel();
    renderProcesos();
  });

  const saveExam = (syncToGitHub) => {
    const pid = select.value;
    const fecha = (fechaInput?.value || "").trim();
    const hora = (horaInput?.value || "").trim();
    const nota = (notaInput?.value || "").trim();
    if (!pid || !fecha) {
      fechaInput?.focus();
      return;
    }

    const p = (dashboardData?.procesos || []).find((x) => x.id === pid);
    setExamOverride(pid, fecha, hora, nota);

    if (syncToGitHub && p) {
      const issueTitle = encodeURIComponent(`[Fecha examen] ${p.titulo} (${fecha})`);
      const issueBody = encodeURIComponent(
        `### Actualización manual de fecha de examen\n` +
        `- **ID**: \`${p.id}\`\n` +
        `- **Organismo**: ${p.organismo}\n` +
        `- **Modo**: manual\n` +
        `- **Fecha de examen**: ${fecha}\n` +
        `- **Hora de llamamiento**: ${hora || "—"}\n` +
        `- **Nota / Ejercicio**: ${nota || "—"}\n`
      );
      window.open(
        `${REPO_URL}/issues/new?labels=training-feedback&title=${issueTitle}&body=${issueBody}`,
        "_blank",
        "noopener"
      );
    }

    modal.close();
    renderExamsPanel();
    renderProcesos();
  };

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    saveExam(false);
  });

  syncBtn?.addEventListener("click", () => saveExam(true));
}

let activeRadarCategory = "all";

const RADAR_CATEGORIES = {
  convocatoria: { label: "🏛️ Nueva convocatoria / Bases" },
  bolsa: { label: "📋 Bolsa / Lista de reserva" },
  boletin: { label: "📰 Boletín (BOP / BOC)" },
  otro: { label: "📌 Otros anuncios" },
};

function normalizeRadarUrl(url) {
  return String(url || "")
    .trim()
    .replace(/[?&]t=\d+/g, "")
    .replace(/\/+$/, "")
    .toLowerCase();
}

function isGenericRootUrl(url) {
  const norm = normalizeRadarUrl(url);
  if (!norm) return true;
  return (
    norm === "https://www.gobiernodecanarias.org" ||
    norm === "https://www.gobiernodecanarias.org/boc" ||
    norm === "https://www.boplaspalmas.net/nbop2/index.php" ||
    norm === "https://www.boplaspalmas.net"
  );
}

function classifyRadarNovedad(n) {
  if (n.categoria && RADAR_CATEGORIES[n.categoria]) return n.categoria;
  const txt = `${n.titulo || ""} ${n.resumen || ""} ${n.fuente || ""}`.toLowerCase();
  if (/bolsa|lista\s+de\s+reserva/i.test(txt)) return "bolsa";
  if (/convocatoria|bases\s+espec|plazas|oep|ope|oposici[oó]n|proceso\s+selectivo/i.test(txt)) return "convocatoria";
  if (/bop|boc|bolet[ií]n/i.test(txt)) return "boletin";
  return "otro";
}

function getCleanRadarNovedades(novedades) {
  const procesos = dashboardData?.procesos || [];
  const trackedIds = new Set(procesos.map((p) => p.id));
  const trackedUrls = new Set();
  procesos.forEach((p) => {
    if (p.url_portal) trackedUrls.add(normalizeRadarUrl(p.url_portal));
    if (p.ultimo_documento_url) trackedUrls.add(normalizeRadarUrl(p.ultimo_documento_url));
  });

  const seenUrls = new Set();
  const seenTitles = new Set();
  const clean = [];

  (novedades || []).forEach((n) => {
    // 1. Excluir novedades que ya pertenecen a una ficha existente en el panel superior
    if (n.ficha_id && trackedIds.has(n.ficha_id)) return;
    const normUrl = normalizeRadarUrl(n.url);
    if (isGenericRootUrl(n.url)) return;
    if (trackedUrls.has(normUrl)) return;

    // 2. Deduplicar por URL normalizada y por (fuente + título normalizado)
    const titleKey = `${(n.fuente || "").toLowerCase().trim()}|${(n.titulo || "").toLowerCase().replace(/\s+/g, " ").trim()}`;
    if (seenUrls.has(normUrl) || seenTitles.has(titleKey)) return;
    seenUrls.add(normUrl);
    seenTitles.add(titleKey);

    clean.push({
      ...n,
      _cat: classifyRadarNovedad(n),
    });
  });

  return clean;
}

function openNewProcessFromRadar(n) {
  const modal = document.getElementById("new-process-modal");
  const tituloInput = document.getElementById("np-titulo");
  const webInput = document.getElementById("np-web");
  const orgSelect = document.getElementById("np-organismo");
  const orgOther = document.getElementById("np-organismo-otro");
  if (!modal) return;

  if (tituloInput) tituloInput.value = n.titulo || "";
  if (webInput && n.url) webInput.value = n.url;
  if (orgSelect && n.fuente) {
    const matched = Array.from(orgSelect.options).find(
      (opt) => opt.value !== "__otro__" && n.fuente.toLowerCase().includes(opt.value.split("·")[0].trim().toLowerCase())
    );
    if (matched) {
      orgSelect.value = matched.value;
      orgSelect.dispatchEvent(new Event("change"));
    } else if (orgOther) {
      orgSelect.value = "__otro__";
      orgSelect.dispatchEvent(new Event("change"));
      orgOther.value = n.fuente;
    }
  }
  modal.showModal();
}

function renderNovedades(novedades) {
  const el = document.getElementById("novedades-list");
  const filtersEl = document.getElementById("novedades-filters");
  const clean = getCleanRadarNovedades(novedades);

  const statNov = document.getElementById("stat-novedades");
  if (statNov) statNov.textContent = clean.length;

  if (!clean.length) {
    if (filtersEl) filtersEl.innerHTML = "";
    el.innerHTML = `<p class="muted">✅ Sin hallazgos nuevos fuera de tus fichas activas. Todas las actualizaciones de tus procesos vigilados aparecen ya arriba en sus respectivas tarjetas.</p>`;
    return;
  }

  // Contadores por categoría
  const counts = { all: clean.length };
  clean.forEach((n) => {
    counts[n._cat] = (counts[n._cat] || 0) + 1;
  });

  if (filtersEl) {
    const catKeys = ["all", ...Object.keys(RADAR_CATEGORIES).filter((k) => counts[k])];
    filtersEl.innerHTML = catKeys
      .map((k) => {
        const label = k === "all" ? `Todas (${counts.all})` : `${RADAR_CATEGORIES[k].label} (${counts[k]})`;
        return `<button type="button" class="radar-filter-btn ${activeRadarCategory === k ? "is-active" : ""}" data-radar-cat="${k}">${escapeHtml(label)}</button>`;
      })
      .join("");
    filtersEl.querySelectorAll("[data-radar-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeRadarCategory = btn.getAttribute("data-radar-cat") || "all";
        renderNovedades(novedades);
      });
    });
  }

  const visible = activeRadarCategory === "all"
    ? clean
    : clean.filter((n) => n._cat === activeRadarCategory);

  el.innerHTML = visible
    .slice(0, 20)
    .map(
      (n, idx) => `
      <div class="novedad-item">
        <div class="card-meta">
          <div style="display:flex;align-items:center;gap:0.45rem;flex-wrap:wrap;">
            <span class="badge">${escapeHtml(RADAR_CATEGORIES[n._cat]?.label || "📌 Otros")}</span>
            <strong>${escapeHtml(n.fuente)}</strong>
          </div>
          <span class="badge badge-muted">${escapeHtml(n.fecha)}</span>
        </div>
        <p style="margin:0.4rem 0 0.25rem;">
          <a href="${escapeHtml(n.url)}" target="_blank" rel="noopener">${escapeHtml(n.titulo)}</a>
        </p>
        <p class="muted" style="margin:0;">${escapeHtml(n.resumen)}</p>
        <div class="novedad-footer">
          <a class="btn btn-outline" href="${escapeHtml(n.url)}" target="_blank" rel="noopener" style="font-size:0.78rem;padding:0.3rem 0.65rem;">🔗 Ver publicación</a>
          <button type="button" class="btn btn-outline" data-radar-add="${idx}" style="font-size:0.78rem;padding:0.3rem 0.65rem;">➕ Incorporar a mis fichas</button>
        </div>
      </div>
    `
    )
    .join("");

  el.querySelectorAll("[data-radar-add]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = visible[Number(btn.getAttribute("data-radar-add"))];
      if (item) openNewProcessFromRadar(item);
    });
  });
}

function summarizeDescartadoTitle(txt, maxLen = 160) {
  let s = String(txt || "").replace(/\s+/g, " ").trim();
  s = s.replace(
    /^Secretar[ií]a General T[eé]cnica\.?-?\s*Resoluci[oó]n de\s+([^,]+),\s*por la que se\s*(?:dispone|ordena) la publicaci[oó]n del?\s+/i,
    "Resolución SGT ($1): "
  );
  s = s.replace(
    /^Direcci[oó]n General de ([^.\-]+?)\.?-?\s*Resoluci[oó]n de\s+([^,]+),\s*por la que se\s+/i,
    "DG $1 ($2): "
  );
  s = s.replace(
    /^RESOLUCI[OÓ]N de\s+([^,]+),\s*(?:de la Presidencia,\s*)?por la que se\s*(?:ordena|dispone) la publicaci[oó]n del?\s+/i,
    "Resolución ($1): "
  );
  s = s.replace(
    /^ANUNCIO de\s+([^,]+),\s*(?:por el que se|relativo a la)\s+/i,
    "Anuncio ($1): "
  );
  if (s.length > maxLen) {
    const cut = s.slice(0, maxLen);
    const lastSpace = cut.lastIndexOf(" ");
    s = (lastSpace > 80 ? cut.slice(0, lastSpace) : cut).replace(/[\s,;:-]+$/, "") + "…";
  }
  return s;
}

function renderDescartados(descartados) {
  const section = document.getElementById("descartados-section");
  const tbody = document.getElementById("descartados-tbody");
  const countEl = document.getElementById("descartados-count");
  if (!section || !tbody) return;

  const list = Array.isArray(descartados) ? descartados : [];
  if (!list.length) {
    section.style.display = "none";
    tbody.innerHTML = "";
    return;
  }

  section.style.display = "block";
  if (countEl) countEl.textContent = `${list.length} anuncio(s)`;

  tbody.innerHTML = list
    .map((item, idx) => {
      const org = item.organismo || item.fuente || "Boletín Oficial";
      const fullTitle = item.titulo_completo || item.titulo || "";
      const shortTitle = summarizeDescartadoTitle(item.titulo || fullTitle, 160);
      const url = item.url || "#";
      return `
        <tr>
          <td class="descartado-org">${escapeHtml(org)}</td>
          <td class="descartado-title-cell">
            <div class="descartado-row-content">
              <a class="descartado-link" href="${escapeHtml(url)}" target="_blank" rel="noopener" title="${escapeHtml(fullTitle)}">${escapeHtml(shortTitle)}</a>
              <button type="button" class="btn btn-outline descartado-add-btn" data-desc-add="${idx}" title="Incorporar a mis fichas">➕</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-desc-add]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-desc-add"));
      const item = list[idx];
      if (!item) return;
      openNewProcessFromRadar({
        fuente: item.organismo || item.fuente || "",
        titulo: item.titulo || item.titulo_completo || "",
        url: item.url || "",
      });
    });
  });
}

function renderFuentes(fuentes) {
  const tbody = document.getElementById("fuentes-tbody");
  tbody.innerHTML = (fuentes || [])
    .map((f) => {
      const ok = f.estado_rastreo === "ok";
      const badgeClass = ok ? "badge-ok" : "badge-err";
      const statusText = ok ? `OK (${f.http_status})` : `Error (${f.http_status || "timeout"})`;
      return `
        <tr>
          <td><strong>${escapeHtml(f.nombre)}</strong></td>
          <td>${escapeHtml(f.ambito)}</td>
          <td>${escapeHtml(f.frecuencia)}</td>
          <td><span class="badge ${badgeClass}">${statusText}</span></td>
          <td><a href="${escapeHtml(f.url)}" target="_blank" rel="noopener">Abrir</a></td>
        </tr>
      `;
    })
    .join("");
}

function getIncursoMap() {
  try {
    return JSON.parse(localStorage.getItem("buscaopos_incurso") || "{}");
  } catch {
    return {};
  }
}

function setIncursoState(id, isActive) {
  const map = getIncursoMap();
  map[id] = isActive;
  localStorage.setItem("buscaopos_incurso", JSON.stringify(map));
}

function getMemorizedBajaCausas() {
  let saved = [];
  try {
    const raw = JSON.parse(localStorage.getItem(BAJA_CAUSAS_STORAGE_KEY) || "[]");
    if (Array.isArray(raw)) saved = raw;
  } catch {
    saved = [];
  }
  const result = [DEFAULT_BAJA_CAUSA];
  const seen = new Set([DEFAULT_BAJA_CAUSA.toLowerCase()]);
  saved.forEach((c) => {
    const clean = String(c || "").trim();
    if (clean && !seen.has(clean.toLowerCase())) {
      seen.add(clean.toLowerCase());
      result.push(clean);
    }
  });
  return result;
}

function memorizeBajaCausa(causa) {
  const clean = String(causa || "").trim();
  if (!clean) return;
  const current = getMemorizedBajaCausas();
  if (current.some((c) => c.toLowerCase() === clean.toLowerCase())) return;
  const customOnly = current.slice(1);
  customOnly.push(clean);
  localStorage.setItem(BAJA_CAUSAS_STORAGE_KEY, JSON.stringify(customOnly));
}

function getBajaMotivosMap() {
  try {
    return JSON.parse(localStorage.getItem(BAJA_MOTIVOS_STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function setBajaMotivo(id, motivo) {
  const map = getBajaMotivosMap();
  map[id] = motivo;
  localStorage.setItem(BAJA_MOTIVOS_STORAGE_KEY, JSON.stringify(map));
}

function clearBajaMotivo(id) {
  const map = getBajaMotivosMap();
  if (id in map) {
    delete map[id];
    localStorage.setItem(BAJA_MOTIVOS_STORAGE_KEY, JSON.stringify(map));
  }
}

function renderBajaStep2Options() {
  const select = document.getElementById("baja-causa-select");
  const customWrap = document.getElementById("baja-custom-wrap");
  const customInput = document.getElementById("baja-causa-custom");
  const sugWrap = document.getElementById("baja-sugerencias-wrap");
  const sugContainer = document.getElementById("baja-sugerencias");
  if (!select) return;

  const memorized = getMemorizedBajaCausas();
  select.innerHTML = [
    ...memorized.map(
      (c, idx) =>
        `<option value="${escapeHtml(c)}"${idx === 0 ? " selected" : ""}>${escapeHtml(c)}${idx === 0 ? " (por defecto)" : ""}</option>`
    ),
    `<option value="__otra__">✏️ Otra causa (escribir y memorizar)...</option>`,
  ].join("");

  select.value = DEFAULT_BAJA_CAUSA;
  if (customWrap) customWrap.style.display = "none";
  if (customInput) {
    customInput.value = "";
    customInput.required = false;
  }

  const memorizedLower = new Set(memorized.map((c) => c.toLowerCase()));
  const pendingSuggestions = SUGGESTED_BAJA_CAUSAS.filter(
    (s) => !memorizedLower.has(s.toLowerCase())
  );

  if (sugWrap && sugContainer) {
    if (!pendingSuggestions.length) {
      sugWrap.style.display = "none";
    } else {
      sugWrap.style.display = "flex";
      sugContainer.innerHTML = pendingSuggestions
        .map(
          (s) =>
            `<button type="button" class="baja-chip" data-baja-suggestion="${escapeHtml(s)}">+ ${escapeHtml(s)}</button>`
        )
        .join("");
      sugContainer.querySelectorAll("[data-baja-suggestion]").forEach((chip) => {
        chip.addEventListener("click", () => {
          const val = chip.getAttribute("data-baja-suggestion") || "";
          select.value = "__otra__";
          if (customWrap) customWrap.style.display = "flex";
          if (customInput) {
            customInput.value = val;
            customInput.required = true;
            customInput.focus();
          }
        });
      });
    }
  }
}

function showBajaModalStep(step) {
  const step1 = document.getElementById("baja-step-1");
  const step2 = document.getElementById("baja-step-2");
  const badge = document.getElementById("baja-step-badge");
  const title = document.getElementById("baja-modal-title");
  const subtitle = document.getElementById("baja-modal-subtitle");
  if (!step1 || !step2) return;

  if (step === 1) {
    step1.style.display = "flex";
    step2.style.display = "none";
    if (badge) badge.textContent = "Seguridad · Paso 1 de 2";
    if (title) title.textContent = "⚠️ ¿Desactivar proceso selectivo?";
    if (subtitle) subtitle.textContent = "Confirma que deseas dar de baja este proceso de tu seguimiento activo.";
  } else {
    step1.style.display = "none";
    step2.style.display = "flex";
    if (badge) badge.textContent = "Seguridad · Paso 2 de 2";
    if (title) title.textContent = "🛑 Confirmación de refuerzo y causa";
    if (subtitle) subtitle.textContent = "Indica el motivo de la baja. Las nuevas causas se memorizan para próximas veces.";
    renderBajaStep2Options();
  }
}

function openBajaConfirmModal(id) {
  const modal = document.getElementById("baja-confirm-modal");
  const p = (dashboardData?.procesos || []).find((x) => x.id === id);
  if (!modal || !p) return;

  pendingBajaId = id;
  const nameEl = document.getElementById("baja-process-name");
  const orgEl = document.getElementById("baja-process-org");
  const step2NameEl = document.getElementById("baja-step2-process-name");
  if (nameEl) nameEl.textContent = p.titulo;
  if (orgEl) orgEl.textContent = `${p.organismo} · ${p.cuerpo}`;
  if (step2NameEl) step2NameEl.textContent = `«${p.titulo}»`;

  showBajaModalStep(1);
  modal.showModal();
}

function initBajaConfirmModal() {
  const modal = document.getElementById("baja-confirm-modal");
  const closeBtn = document.getElementById("baja-modal-close");
  const step1Cancel = document.getElementById("baja-step1-cancel");
  const step1Next = document.getElementById("baja-step1-next");
  const step2Form = document.getElementById("baja-step-2");
  const step2Back = document.getElementById("baja-step2-back");
  const step2Cancel = document.getElementById("baja-step2-cancel");
  const select = document.getElementById("baja-causa-select");
  const customWrap = document.getElementById("baja-custom-wrap");
  const customInput = document.getElementById("baja-causa-custom");
  if (!modal || !step2Form) return;

  const cancelFlow = () => {
    pendingBajaId = null;
    modal.close();
  };

  closeBtn?.addEventListener("click", cancelFlow);
  step1Cancel?.addEventListener("click", cancelFlow);
  step2Cancel?.addEventListener("click", cancelFlow);
  step1Next?.addEventListener("click", () => showBajaModalStep(2));
  step2Back?.addEventListener("click", () => showBajaModalStep(1));

  select?.addEventListener("change", () => {
    if (select.value === "__otra__") {
      if (customWrap) customWrap.style.display = "flex";
      if (customInput) {
        customInput.required = true;
        customInput.focus();
      }
    } else {
      if (customWrap) customWrap.style.display = "none";
      if (customInput) {
        customInput.required = false;
      }
    }
  });

  step2Form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!pendingBajaId) {
      modal.close();
      return;
    }
    const causa =
      select.value === "__otra__"
        ? (customInput?.value || "").trim()
        : select.value.trim();

    if (!causa) {
      customInput?.focus();
      return;
    }

    memorizeBajaCausa(causa);
    setIncursoState(pendingBajaId, false);
    setBajaMotivo(pendingBajaId, causa);
    pendingBajaId = null;
    modal.close();
    renderExamsPanel();
    renderProcesos();
  });
}

function updateSyncBajasBtn(procesos) {
  const btn = document.getElementById("sync-incurso-btn");
  const showBtn = document.getElementById("toggle-show-bajas");
  const map = getIncursoMap();
  const motivosMap = getBajaMotivosMap();
  const desactivados = (procesos || []).filter((p) => map[p.id] === false);

  if (showBtn) {
    if (!desactivados.length) {
      showBajas = false;
      showBtn.style.display = "none";
    } else {
      showBtn.style.display = "inline-flex";
      showBtn.textContent = showBajas
        ? `🙈 Ocultar bajas (${desactivados.length})`
        : `👁️ Ver bajas (${desactivados.length})`;
    }
  }

  if (!btn) return;
  if (!desactivados.length) {
    btn.style.display = "none";
    return;
  }
  const title = encodeURIComponent(`[Baja de procesos] Desactivar ${desactivados.length} proceso(s)`);
  const listTxt = desactivados
    .map((p) => {
      const causa = motivosMap[p.id] || DEFAULT_BAJA_CAUSA;
      return `- \`${p.id}\` — ${p.titulo} (${p.organismo}) · **Causa**: ${causa}`;
    })
    .join("\n");
  const body = encodeURIComponent(
    `### Procesos en los que ya no estoy incurso (\`activo: false\`)\n${listTxt}\n\n*(Mantener vigilancia mensual de lista de reserva en los casos de suspenso a espera de lista, y mantener las webs correspondientes activas en \`webs.md\` para futuras convocatorias).*`
  );
  btn.href = `${REPO_URL}/issues/new?labels=training-feedback&title=${title}&body=${body}`;
  btn.textContent = `📤 Sincronizar bajas (${desactivados.length})`;
  btn.style.display = "inline-flex";
}

function initNewProcessModal() {
  const modal = document.getElementById("new-process-modal");
  const openBtn = document.getElementById("open-new-process-btn");
  const closeBtn = document.getElementById("new-process-close");
  const cancelBtn = document.getElementById("new-process-cancel");
  const form = document.getElementById("new-process-form");
  const orgSelect = document.getElementById("np-organismo");
  const orgOther = document.getElementById("np-organismo-otro");
  if (!modal || !openBtn || !form) return;

  orgSelect?.addEventListener("change", () => {
    if (orgSelect.value === "__otro__") {
      orgOther.style.display = "block";
      orgOther.required = true;
    } else {
      orgOther.style.display = "none";
      orgOther.required = false;
    }
  });

  openBtn.addEventListener("click", () => modal.showModal());
  closeBtn?.addEventListener("click", () => modal.close());
  cancelBtn?.addEventListener("click", () => modal.close());

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const cuerpo = document.getElementById("np-cuerpo").value;
    const selectedOpt = orgSelect?.options[orgSelect.selectedIndex];
    const mappedAdmin = (orgSelect?.value === "__otro__" ? null : selectedOpt?.getAttribute("data-admin"))
      || "4|Ayuntamientos y Otros";
    const [nivel, admin] = mappedAdmin.split("|");
    const organismo = orgSelect.value === "__otro__"
      ? orgOther.value.trim()
      : orgSelect.value.trim();
    const titulo = document.getElementById("np-titulo").value.trim();
    const web = document.getElementById("np-web").value.trim();

    const issueTitle = encodeURIComponent(`[Nuevo proceso] [${cuerpo}] ${titulo} (${organismo})`);
    const issueBody = encodeURIComponent(
      `### Alta de nuevo proceso selectivo\n` +
      `- **Cuerpo / Grupo**: \`${cuerpo}\`\n` +
      `- **Administración**: ${admin} (Nivel ${nivel})\n` +
      `- **Organismo convocante**: ${organismo}\n` +
      `- **Proceso / Plaza**: ${titulo}\n` +
      `- **Web de la administración**: ${web}\n\n` +
      `Por favor, añade esta fuente a \`webs.md\` y crea su ficha en \`fichas/\`.`
    );
    window.open(
      `${REPO_URL}/issues/new?labels=training-feedback&title=${issueTitle}&body=${issueBody}`,
      "_blank",
      "noopener"
    );
    form.reset();
    if (orgOther) {
      orgOther.style.display = "none";
      orgOther.required = false;
    }
    modal.close();
  });
}

function openTramiteEditModal(id) {
  const modal = document.getElementById("tramite-edit-modal");
  const p = (dashboardData?.procesos || []).find((x) => x.id === id);
  if (!modal || !p) return;

  editingTramiteId = id;
  const info = getEffectiveTramiteInfo(p);

  const subEl = document.getElementById("te-process-subtitle");
  const tramiteInput = document.getElementById("te-ultimo-tramite");
  const siguienteInput = document.getElementById("te-siguiente-paso");
  const resetBtn = document.getElementById("te-reset-btn");

  if (subEl) subEl.textContent = `${p.titulo} — ${p.organismo}`;
  if (tramiteInput) tramiteInput.value = info.ultimo_tramite;
  if (siguienteInput) siguienteInput.value = info.siguiente_paso;
  if (resetBtn) resetBtn.style.display = info.isOverridden ? "inline-flex" : "none";

  modal.showModal();
  tramiteInput?.focus();
}

function initTramiteEditModal() {
  const modal = document.getElementById("tramite-edit-modal");
  const closeBtn = document.getElementById("te-modal-close");
  const cancelBtn = document.getElementById("te-cancel-btn");
  const resetBtn = document.getElementById("te-reset-btn");
  const syncBtn = document.getElementById("te-save-sync-btn");
  const form = document.getElementById("tramite-edit-form");
  const chipsContainer = document.getElementById("te-stage-chips");
  const tramiteInput = document.getElementById("te-ultimo-tramite");
  const siguienteInput = document.getElementById("te-siguiente-paso");
  if (!modal || !form) return;

  if (chipsContainer) {
    chipsContainer.innerHTML = COMMON_TRAMITE_STAGES.map(
      (st, idx) =>
        `<button type="button" class="baja-chip" data-stage-idx="${idx}">${escapeHtml(st.label)}</button>`
    ).join("");
    chipsContainer.querySelectorAll("[data-stage-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const st = COMMON_TRAMITE_STAGES[Number(btn.getAttribute("data-stage-idx"))];
        if (!st) return;
        if (tramiteInput) tramiteInput.value = st.tramite;
        if (siguienteInput) siguienteInput.value = st.siguiente;
      });
    });
  }

  const closeFlow = () => {
    editingTramiteId = null;
    modal.close();
  };

  closeBtn?.addEventListener("click", closeFlow);
  cancelBtn?.addEventListener("click", closeFlow);

  resetBtn?.addEventListener("click", () => {
    if (!editingTramiteId) return;
    clearTramiteOverride(editingTramiteId);
    closeFlow();
    renderProcesos();
  });

  const saveCorrection = (syncToGitHub) => {
    if (!editingTramiteId) return;
    const tramite = (tramiteInput?.value || "").trim();
    const siguiente = (siguienteInput?.value || "").trim();
    if (!tramite) {
      tramiteInput?.focus();
      return;
    }
    if (!siguiente) {
      siguienteInput?.focus();
      return;
    }

    const p = (dashboardData?.procesos || []).find((x) => x.id === editingTramiteId);
    setTramiteOverride(editingTramiteId, tramite, siguiente);

    if (syncToGitHub && p) {
      const issueTitle = encodeURIComponent(`[Corrección trámite] ${p.titulo}`);
      const issueBody = encodeURIComponent(
        `### Corrección de último trámite y siguiente paso\n` +
        `- **ID**: \`${p.id}\`\n` +
        `- **Organismo**: ${p.organismo}\n` +
        `- **Último trámite vigente**: ${tramite}\n` +
        `- **Siguiente paso previsto**: ${siguiente}\n`
      );
      window.open(
        `${REPO_URL}/issues/new?labels=training-feedback&title=${issueTitle}&body=${issueBody}`,
        "_blank",
        "noopener"
      );
    }

    closeFlow();
    renderProcesos();
  };

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    saveCorrection(false);
  });

  syncBtn?.addEventListener("click", () => saveCorrection(true));
}

function openOffReasonModal(id) {
  const modal = document.getElementById("off-reason-modal");
  const p = (dashboardData?.procesos || []).find((x) => x.id === id);
  if (!modal || !p) return;

  editingOffId = id;
  const offInfo = getEffectiveOffInfo(p);
  const currentMotivo = offInfo.motivo || DEFAULT_OFF_MOTIVO;

  const subEl = document.getElementById("off-modal-subtitle");
  const selectEl = document.getElementById("off-motivo-select");
  const customWrap = document.getElementById("off-custom-wrap");
  const customInput = document.getElementById("off-motivo-custom");
  const sugWrap = document.getElementById("off-sugerencias-wrap");
  const sugContainer = document.getElementById("off-sugerencias");

  if (subEl) subEl.textContent = `${p.titulo} — ${p.organismo}`;

  // Asegurar que el motivo actual esté memorizado si no es vacío
  if (currentMotivo) memorizeOffMotivo(currentMotivo);
  const memorized = getMemorizedOffMotivos();

  if (selectEl) {
    selectEl.innerHTML =
      memorized
        .map((m) => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`)
        .join("") +
      `<option value="__otro__">➕ Otro motivo (escribir y memorizar)...</option>`;
    selectEl.value = memorized.includes(currentMotivo) ? currentMotivo : memorized[0];
  }

  if (customWrap) customWrap.style.display = "none";
  if (customInput) {
    customInput.value = "";
    customInput.required = false;
  }

  const pendingSuggestions = SUGGESTED_OFF_MOTIVOS.filter(
    (s) => !memorized.some((m) => m.toLowerCase() === s.toLowerCase())
  );
  if (sugWrap && sugContainer) {
    if (pendingSuggestions.length) {
      sugWrap.style.display = "block";
      sugContainer.innerHTML = pendingSuggestions
        .map(
          (s) =>
            `<button type="button" class="baja-chip" data-off-sug="${escapeHtml(s)}">+ ${escapeHtml(s)}</button>`
        )
        .join("");
      sugContainer.querySelectorAll("[data-off-sug]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const val = btn.getAttribute("data-off-sug");
          if (!val) return;
          memorizeOffMotivo(val);
          setOffState(id, true);
          setOffMotivo(id, val);
          editingOffId = null;
          modal.close();
          renderProcesos();
        });
      });
    } else {
      sugWrap.style.display = "none";
    }
  }

  modal.showModal();
}

function initOffReasonModal() {
  const modal = document.getElementById("off-reason-modal");
  const closeBtn = document.getElementById("off-modal-close");
  const cancelBtn = document.getElementById("off-cancel-btn");
  const form = document.getElementById("off-reason-form");
  const selectEl = document.getElementById("off-motivo-select");
  const customWrap = document.getElementById("off-custom-wrap");
  const customInput = document.getElementById("off-motivo-custom");
  if (!modal || !form) return;

  const closeFlow = () => {
    editingOffId = null;
    modal.close();
  };

  closeBtn?.addEventListener("click", closeFlow);
  cancelBtn?.addEventListener("click", closeFlow);

  selectEl?.addEventListener("change", () => {
    const isCustom = selectEl.value === "__otro__";
    if (customWrap) customWrap.style.display = isCustom ? "flex" : "none";
    if (customInput) {
      customInput.required = isCustom;
      if (isCustom) customInput.focus();
    }
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!editingOffId) return;
    let motivo = selectEl?.value || DEFAULT_OFF_MOTIVO;
    if (motivo === "__otro__") {
      motivo = (customInput?.value || "").trim();
      if (!motivo) {
        customInput?.focus();
        return;
      }
      memorizeOffMotivo(motivo);
    }
    setOffState(editingOffId, true);
    setOffMotivo(editingOffId, motivo);
    closeFlow();
    renderProcesos();
  });
}

async function init() {
  initTheme();
  initNewProcessModal();
  initBajaConfirmModal();
  initTramiteEditModal();
  initExamEditModal();
  initOffReasonModal();
  document.getElementById("modal-close").addEventListener("click", () => {
    document.getElementById("process-modal").close();
  });

  document.getElementById("cal-prev-btn")?.addEventListener("click", () => {
    calendarMonthOffset -= 1;
    renderExamsPanel();
  });
  document.getElementById("cal-today-btn")?.addEventListener("click", () => {
    calendarMonthOffset = 0;
    renderExamsPanel();
  });
  document.getElementById("cal-next-btn")?.addEventListener("click", () => {
    calendarMonthOffset += 1;
    renderExamsPanel();
  });

  document.getElementById("toggle-show-bajas")?.addEventListener("click", () => {
    showBajas = !showBajas;
    renderProcesos();
  });

  ["search-input", "filter-admin", "filter-grupo"].forEach((id) => {
    document.getElementById(id).addEventListener("input", renderProcesos);
    document.getElementById(id).addEventListener("change", renderProcesos);
  });

  try {
    const resp = await fetch("data/dashboard.json", { cache: "no-store" });
    dashboardData = await resp.json();
    renderStats(dashboardData);
    renderExamsPanel();
    renderHealthBanner(dashboardData);
    renderProcesos();
    renderNovedades(dashboardData.novedades);
    renderDescartados(dashboardData.descartados_sospecha);
    renderFuentes(dashboardData.fuentes);
  } catch (err) {
    document.getElementById("procesos-container").innerHTML =
      `<div class="panel"><p class="muted">Error cargando data/dashboard.json: ${escapeHtml(err.message)}</p></div>`;
  }
}

init();
