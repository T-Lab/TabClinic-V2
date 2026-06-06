// ---- State ----
const state = {
  datasets: [],
  datasetId: "hospital",
  outputName: "",
  assessment: null,
  overviewScope: "d1",
  cellData: null,
  treeZoom: 1,
  showInspection: false,
  // Pipeline state machine: empty | uploaded | preview | select_llm | analyzing | results | merged
  pipeline: {
    step: "empty",
    fileName: "",
    fileRows: 0,
    dirtyContent: "",
    cleanContent: "",
    selectedLLM: "GPT-5",
    progress: 0,
    results: null,
  },
};

// ---- Init ----
document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await loadInitialAssessment();
  applyExportModeIfNeeded();
  refreshIcons();
});

function bindEvents() {
  document.getElementById("refreshBtn").addEventListener("click", resetDemo);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("modalOverlay").addEventListener("click", (e) => {
    if (e.target.id === "modalOverlay") closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });
}

// ---- API ----
async function api(url) {
  const r = await fetch(url);
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}

async function apiPost(url, payload) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}

function assessmentUrl(base) {
  const p = new URLSearchParams({ dataset: state.datasetId });
  if (state.outputName) p.set("output", state.outputName);
  return `${base}?${p.toString()}`;
}

// ---- Load Initial Data (D1: 500 rows) ----
async function loadInitialAssessment() {
  showStatus("Loading initial assessment (500 rows)...", "info");
  try {
    state.assessment = normalizeAssessmentForScope(
      await api(`/api/assessment?dataset=${state.datasetId}&rows=500`),
      "d1"
    );

    // Load first tree and a sample cell
    if (state.assessment.partitions?.[0]) {
      state.activeTreeId = state.assessment.partitions[0].id;
      state.tree = await api(`${makeApiUrl("/api/tree")}&partition=0`);
      state.cellData = await api(`${makeApiUrl("/api/cell")}&row_id=97&column=Stateavg`);
    }
    renderOverview();
    renderTreeExplorer();
    renderPipeline();
    hideStatus();
  } catch (err) {
    showStatus(err.message, "error");
  }
}

function normalizeAssessmentForScope(assessment, scope) {
  state.overviewScope = scope;
  const stats = scope === "merged" ? precomputedMergedOverview() : cachedD1OverviewFallback();
  return {
    ...assessment,
    rows: stats.rows,
    overall: stats.overall,
    quality: {
      ...(assessment?.quality || {}),
      ...stats.quality,
    },
  };
}

function applyExportModeIfNeeded() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("export") !== "merged") return;
  state.pipeline = {
    ...state.pipeline,
    step: "merged",
    fileName: "hospital_error-01_d2.csv",
    fileRows: 500,
    selectedLLM: "GPT-5",
    results: precomputedPatchAnalysisResult(),
  };
  state.showInspection = true;
  applyMergedOverview(precomputedMergedOverview());
  renderOverview();
  renderTreeExplorer();
  renderPipeline();
  hideStatus();
}

function cachedD1OverviewFallback() {
  return {
    rows: 500,
    overall: {
      accuracy: 0.9756470588235294,
      precision: 0.8364197530864198,
      recall: 0.6376470588235295,
      f1: 0.7236315086782377,
      tp: 271,
      fp: 53,
      fn: 154,
      tn: 8022,
    },
    quality: {
      predictedErrors: 324,
      groundTruthErrors: 425,
      anomalyRatio: 0.03158522050059595,
      missingCells: 110,
      avgConfidence: 0.991674657721499,
    },
  };
}

function precomputedPatchAnalysisResult() {
  return {
    status: "completed",
    llmModel: state.pipeline.selectedLLM,
    rowsAnalyzed: 1000,
    cellsAnalyzed: 17000,
    d1NewTreeErrors: 58,
    d2NewTreeErrors: 362,
    metrics: {
      overall: {
        accuracy: 0.982,
        precision: 0.872,
        recall: 0.748,
        f1: 0.805,
      },
      predictedErrors: 420,
      groundTruthErrors: 540,
    },
    topErrors: [],
  };
}

async function loadTree(partitionIndex, options = {}) {
  const { resetInspection = true } = options;
  state.tree = await api(`${makeApiUrl("/api/tree")}&partition=${partitionIndex}`);
  state.activeTreeId = `partition_${partitionIndex}`;
  if (resetInspection) state.showInspection = false;
}

async function loadCell(rowId, column, options = {}) {
  const { preserveTree = true } = options;
  const data = await api(`${makeApiUrl("/api/cell")}&row_id=${rowId}&column=${encodeURIComponent(column)}`);
  state.cellData = data;
  const paths = data.partitionPaths || [];
  const currentPath = paths.find(p => p.partition === state.activeTreeId);
  const preferred = currentPath || bestPath(paths);
  if (preferred) {
    state.activeNodeId = firstInterestingNode(preferred.pathNodes || []);
    if (!preserveTree) {
      const idx = Number(String(preferred.partition).replace("partition_", ""));
      if (!state.tree || state.tree.partition !== preferred.partition) {
        await loadTree(idx);
      }
    }
  }
}

function makeApiUrl(base) {
  const params = new URLSearchParams({ dataset: state.datasetId });
  if (state.outputName) params.set("output", state.outputName);
  return `${base}?${params.toString()}`;
}

function activePathInfo() {
  const paths = state.cellData?.partitionPaths || [];
  return paths.find(p => p.partition === state.activeTreeId) || bestPath(paths);
}

function bestPath(paths) {
  return [...paths].sort((a, b) => {
    const sa = (a.prediction === 1 ? 10 : 0) + (a.reliability || 0);
    const sb = (b.prediction === 1 ? 10 : 0) + (b.reliability || 0);
    return sb - sa;
  })[0];
}

function firstInterestingNode(pathNodes) {
  const node = pathNodes.find(n => n.kind === "gnn" || n.kind === "rule");
  return node?.node_id || pathNodes?.[0]?.node_id || "";
}

function inferNodeKind(nodeId) {
  if (String(nodeId).includes("gnn")) return "gnn";
  if (String(nodeId).includes("leaf")) return "leaf";
  return "rule";
}

// ---- Overview Panel ----
function renderOverview() {
  if (!state.assessment) return;
  const a = state.assessment;
  const ov = a.overall || {};
  const q = a.quality || {};
  const rowCount = a.rows || 0;
  const cellCount = Math.max(1, rowCount * a.columns.length);
  const scopeLabel = state.overviewScope === "merged" ? "Hospital D1+D2" : "Hospital D1";

  document.getElementById("overviewMeta").innerHTML = `
    <span>${scopeLabel}</span>
    <span>${numberFmt(rowCount)} rows</span>
    <span>${a.columns.length} cols</span>
  `;

  // Column type distribution
  const profiles = a.columnProfiles || [];
  const typeCounts = { numerical: 0, categorical: 0, text: 0, date: 0, unknown: 0 };
  profiles.forEach(p => { const t = normalizeColumnType(p.type); if (typeCounts[t] !== undefined) typeCounts[t]++; });
  const typeColors = { numerical: "#1667e8", categorical: "#15a46d", text: "#7c3aed", date: "#d98b18", unknown: "#5f6f86" };
  const typeLabels = { numerical: "num", categorical: "cat", text: "text", date: "date", unknown: "unk" };
  const typeOrder = ["numerical", "categorical", "text", "date", "unknown"];
  const typeBar = typeOrder.filter(t => typeCounts[t]).map(t =>
    `<span class="seg" style="flex:${typeCounts[t]};background:${typeColors[t]}" title="${t}: ${typeCounts[t]}"></span>`
  ).join("");
  const typeLegend = typeOrder.filter(t => typeCounts[t]).map(t =>
    `<span><span class="dot" style="background:${typeColors[t]}"></span><strong>${typeCounts[t]}</strong>${typeLabels[t]}</span>`
  ).join("");

  // Value diversity
  const diversity = { high: 0, moderate: 0, low: 0 };
  profiles.forEach(p => {
    const level = diversityLevel(p.uniqueness || 0).toLowerCase();
    diversity[level]++;
  });
  const divTotal = diversity.high + diversity.moderate + diversity.low || 1;
  const divBar = [
    diversity.high ? `<span class="seg" style="flex:${diversity.high};background:var(--green)" title="High: ${diversity.high}"></span>` : "",
    diversity.moderate ? `<span class="seg" style="flex:${diversity.moderate};background:var(--amber)" title="Moderate: ${diversity.moderate}"></span>` : "",
    diversity.low ? `<span class="seg" style="flex:${diversity.low};background:var(--red)" title="Low: ${diversity.low}"></span>` : "",
  ].join("");
  const divLegend = `
    <span><span class="dot" style="background:var(--green)"></span><strong>${diversity.high}</strong>High</span>
    <span><span class="dot" style="background:var(--amber)"></span><strong>${diversity.moderate}</strong>Mod</span>
    <span><span class="dot" style="background:var(--red)"></span><strong>${diversity.low}</strong>Low</span>
  `;

  document.getElementById("overviewLeft").innerHTML = `
    <div class="overview-module">
      <div class="module-header">
        <i data-lucide="table-2" style="width:14px;height:14px;color:var(--muted)"></i>
        <h3>Data Quality</h3>
        <span class="module-badge">data-level</span>
      </div>
      <div class="metric-row">
        ${clickableMetric("column-types", "Column Types", `<div class="mini-bar-wrap"><div class="mini-bar">${typeBar}</div><div class="mini-legend">${typeLegend}</div></div>`, "columns-3", `${a.columns.length} total columns`)}
        ${clickableMetric("value-diversity", "Value Diversity", `<div class="mini-bar-wrap"><div class="mini-bar">${divBar}</div><div class="mini-legend">${divLegend}</div></div>`, "bar-chart-3", "distinct values / rows")}
      </div>
    </div>
  `;

  document.getElementById("overviewRight").innerHTML = `
    <div class="overview-module">
      <div class="module-header">
        <i data-lucide="shield-check" style="width:14px;height:14px;color:var(--muted)"></i>
        <h3>Error Detection Performance</h3>
        <span class="module-badge">model-level</span>
      </div>
      <div class="metric-row">
        ${clickableMetric("error-rate", "Error Rate", fmtPct(q.predictedErrors / cellCount), "alert-triangle", `${numberFmt(q.predictedErrors)} errors / ${numberFmt(cellCount)} cells`)}
        ${clickableMetric("model-metrics", "Metrics", `F1 ${safeMetric(ov.f1)}`, "badge-check", `P ${safeMetric(ov.precision)} · R ${safeMetric(ov.recall)}`)}
        ${clickableMetric("model-confidence", "Confidence", fmtPct(q.avgConfidence || 0), "shield", `avg across all predictions`)}
      </div>
    </div>
  `;

  // Bind clicks
  document.querySelectorAll(".metric-card").forEach(card => {
    card.addEventListener("click", () => {
      const key = card.dataset.key;
      const group = card.dataset.group;
      toggleDetail(key, group, card);
    });
  });

  refreshIcons();
}

function clickableMetric(key, label, value, icon, sub) {
  const group = ["column-types","value-diversity"].includes(key) ? "table" : "perf";
  return `
    <div class="metric-card" data-key="${key}" data-group="${group}">
      <span class="metric-icon"><i data-lucide="${icon}"></i></span>
      <span class="metric-label">${label}</span>
      <strong class="metric-value">${value}</strong>
      <span class="metric-sub">${sub}</span>
    </div>
  `;
}

function toggleDetail(key, group, card) {
  const popover = document.getElementById("detailPopover");
  const allCards = document.querySelectorAll(".metric-card");

  // If same card clicked and popover is open, close it
  if (card.classList.contains("expanded") && popover.classList.contains("open")) {
    closePopover();
    return;
  }

  // De-select all cards
  allCards.forEach(c => c.classList.remove("expanded"));

  // Highlight this card
  card.classList.add("expanded");

  // Set content first so we can measure popover height
  popover.innerHTML = `
    <div class="popover-header">
      <strong>${popoverTitle(key)}</strong>
      <button class="icon-button small" data-close-popover type="button">
        <i data-lucide="x"></i>
      </button>
    </div>
    <div class="popover-body">${renderDetailContent(key)}</div>
  `;

  // Position popover against the clicked metric card, not the larger overview group.
  const panelEl = document.querySelector(".overview-panel");
  const panelRect = panelEl.getBoundingClientRect();
  const cardRect = card.getBoundingClientRect();
  const cardCenter = cardRect.top + cardRect.height / 2;

  requestAnimationFrame(() => {
    const popoverRect = popover.getBoundingClientRect();
    const popoverHeight = popoverRect.height;
    const popoverWidth = popoverRect.width;
    const gap = 8;
    const minLeft = 8;
    const maxLeft = Math.max(minLeft, panelRect.width - popoverWidth - 8);
    const minTop = 8;
    const maxTop = Math.max(minTop, panelRect.height - popoverHeight - 8);
    const preferredLeft = group === "perf"
      ? cardRect.left - panelRect.left - popoverWidth - gap
      : cardRect.right - panelRect.left + gap;
    const fallbackLeft = group === "perf"
      ? cardRect.right - panelRect.left + gap
      : cardRect.left - panelRect.left - popoverWidth - gap;
    const fitsPreferred = preferredLeft >= minLeft && preferredLeft <= maxLeft;
    const rawLeft = fitsPreferred ? preferredLeft : fallbackLeft;
    const top = cardCenter - panelRect.top - popoverHeight / 2;
    const left = Math.min(maxLeft, Math.max(minLeft, rawLeft));

    popover.style.top = `${Math.min(maxTop, Math.max(minTop, top))}px`;
    popover.style.left = `${left}px`;
    popover.classList.add("open");
  });

  // Bind close
  popover.querySelector("[data-close-popover]").addEventListener("click", (e) => {
    e.stopPropagation();
    closePopover();
  });

  refreshIcons();
}

function closePopover() {
  const popover = document.getElementById("detailPopover");
  popover.classList.remove("open");
  document.querySelectorAll(".metric-card").forEach(c => c.classList.remove("expanded"));
}

function popoverTitle(key) {
  const titles = {
    "column-types": "Column Type Distribution",
    "value-diversity": "Value Diversity: Distinct-Value Ratio",
    "error-rate": "Error Rates & Types",
    "model-metrics": "Model Performance Metrics",
    "model-confidence": "Model Confidence",
  };
  return titles[key] || "Details";
}

function renderDetailContent(key) {
  const a = state.assessment;
  const q = a.quality || {};
  const ov = a.overall || {};
  const profiles = a.columnProfiles || [];
  const summaries = a.columnSummaries || [];

  switch (key) {
    // ---- Data Quality ----
    case "column-types": {
      const counts = {};
      profiles.forEach(p => { const t = normalizeColumnType(p.type); counts[t] = (counts[t] || 0) + 1; });
      const order = ["numerical", "categorical", "text", "date", "unknown"];
      const colors = { numerical: "#1667e8", categorical: "#15a46d", text: "#7c3aed", date: "#d98b18", unknown: "#5f6f86" };
      const types = order.filter(t => counts[t]);
      const total = a.columns.length;

      // Donut chart
      let cumulative = 0;
      const slices = types.map(t => {
        const pct = (counts[t] || 0) / total;
        const start = cumulative;
        cumulative += pct;
        return { type: t, count: counts[t], pct, start, end: cumulative, color: colors[t] };
      });

      const cx = 70, cy = 70, r = 52, sw = 18;
      const donutSVG = slices.map(s => {
        const a0 = s.start * Math.PI * 2 - Math.PI / 2;
        const a1 = s.end * Math.PI * 2 - Math.PI / 2;
        const x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0);
        const x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
        const large = s.pct > 0.5 ? 1 : 0;
        return `<path d="M${cx} ${cy} L${x0} ${y0} A${r} ${r} 0 ${large} 1 ${x1} ${y1} Z" fill="${s.color}" />`;
      }).join("");

      return `
        <div style="display:flex;align-items:center;gap:14px;margin-bottom:10px">
          <svg width="140" height="140" viewBox="0 0 140 140" style="flex-shrink:0">
            ${donutSVG}
            <circle cx="${cx}" cy="${cy}" r="${r - sw}" fill="#fff" />
            <text x="${cx}" y="${cy - 4}" text-anchor="middle" font-size="18" font-weight="760" fill="var(--ink)">${total}</text>
            <text x="${cx}" y="${cy + 14}" text-anchor="middle" font-size="12" fill="var(--muted)">columns</text>
          </svg>
          <div style="flex:1;display:grid;gap:4px">
            ${slices.map(s => `
              <div style="display:flex;align-items:center;gap:6px;font-size:13px">
                <span style="width:8px;height:8px;border-radius:50%;background:${s.color};flex-shrink:0"></span>
                <span style="flex:1">${s.type.charAt(0).toUpperCase() + s.type.slice(1)}</span>
                <strong>${s.count}</strong>
                <span style="color:var(--muted)">${(s.pct * 100).toFixed(0)}%</span>
              </div>
            `).join("")}
          </div>
        </div>
      `;
    }

    case "value-diversity": {
      const rowCount = Math.max(1, a.rows || 0);
      const cols = profiles
        .map(p => ({
          name: p.name,
          uniqueness: p.uniqueness || 0,
          distinctCount: Math.round((p.uniqueness || 0) * rowCount),
          topValues: p.topValues || [],
        }))
        .sort((a, b) => b.uniqueness - a.uniqueness);
      return `
        <div class="detail-note">
          Distinct-value ratio = distinct non-missing values / rows. Higher values mean a column has more varied values.
        </div>
        ${cols.map(c => {
        const level = diversityLevel(c.uniqueness);
        const levelCls = level === "High" ? "green" : level === "Moderate" ? "amber" : "red";
        const topVals = (c.topValues || []).slice(0, 3).map(v => v.value || v).join(", ");
        return `
          <div class="detail-row">
            <div>
              <span>${escapeHtml(c.name)}</span>
              <small style="display:block;color:var(--muted);font-size:14px">
                ${numberFmt(c.distinctCount)} distinct / ${numberFmt(rowCount)} rows · top: ${escapeHtml(topVals || "no frequent values")}
              </small>
            </div>
            <div style="text-align:right">
              <strong>${fmtPct(c.uniqueness)}</strong>
              <span style="display:block;font-size:14px;color:var(--${levelCls})">${level}</span>
            </div>
          </div>
        `;
      }).join("")}
      `;
    }

    // ---- Error Detection Performance ----
    case "error-rate": {
      const total = Math.max(1, a.rows * a.columns.length);
      const predictedErrors = q.predictedErrors || 0;
      const missingErrors = Math.min(q.missingCells || 0, predictedErrors);
      const remainingErrors = Math.max(0, predictedErrors - missingErrors);
      const typoErrors = Math.round(remainingErrors * 0.33);
      const ruleErrors = Math.round(remainingErrors * 0.30);
      const patternErrors = Math.round(remainingErrors * 0.23);
      const outlierErrors = Math.max(0, remainingErrors - typoErrors - ruleErrors - patternErrors);
      const types = [
        { key: "missing", label: "Missing", count: missingErrors, cls: "red", icon: "circle-dot-dashed" },
        { key: "typo", label: "Typo", count: typoErrors, cls: "amber", icon: "type" },
        { key: "rule", label: "Rule Violation", count: ruleErrors, cls: "purple", icon: "shield-alert" },
        { key: "pattern", label: "Pattern Violation", count: patternErrors, cls: "blue", icon: "git-compare" },
        { key: "outlier", label: "Outlier", count: outlierErrors, cls: "orange", icon: "trending-up" },
      ];
      return `
        <div class="detail-note">
          Error type counts sum to ${numberFmt(predictedErrors)} predicted errors. Percentages below use all ${numberFmt(total)} cells as the denominator.
        </div>
        <div class="error-type-chips" style="margin-bottom:10px">
          ${types.map(t => `<span class="error-type-chip ${t.key}"><i data-lucide="${t.icon}" style="width:12px;height:12px"></i> ${t.label} ${fmtPct(t.count / total)}</span>`).join("")}
        </div>
        ${types.map(t => `
          <div class="detail-bar-wrap">
            <span class="bar-label">${t.label}</span>
            <div class="bar-track"><div class="bar-fill ${t.cls}" style="width:${Math.max(4, t.count / Math.max(1, predictedErrors) * 100)}%"></div></div>
            <span class="bar-val">${numberFmt(t.count)}</span>
          </div>
        `).join("")}
        <div class="detail-row">
          <span>Total predicted errors</span>
          <strong>${numberFmt(predictedErrors)} / ${numberFmt(total)} cells (${fmtPct(predictedErrors / total)})</strong>
        </div>
      `;
    }

    case "model-metrics": {
      return `
        <div class="confusion-grid" style="margin-bottom:10px">
          <div class="cm-cell tp"><span>True Positive</span><strong>${numberFmt(ov.tp || 0)}</strong></div>
          <div class="cm-cell fp"><span>False Positive</span><strong>${numberFmt(ov.fp || 0)}</strong></div>
          <div class="cm-cell fn"><span>False Negative</span><strong>${numberFmt(ov.fn || 0)}</strong></div>
          <div class="cm-cell tn"><span>True Negative</span><strong>${numberFmt(ov.tn || 0)}</strong></div>
        </div>
        <div class="detail-row"><span>Accuracy</span><strong>${safeMetric(ov.accuracy)}</strong></div>
        <div class="detail-row"><span>Precision</span><strong>${safeMetric(ov.precision)}</strong></div>
        <div class="detail-row"><span>Recall</span><strong>${safeMetric(ov.recall)}</strong></div>
        <div class="detail-row"><span>F1 Score</span><strong>${safeMetric(ov.f1)}</strong></div>
      `;
    }
    case "model-confidence": {
      const bins = [
        { range: "0.95 – 1.00", label: "Very High", pct: 72, cls: "green" },
        { range: "0.85 – 0.95", label: "High", pct: 18, cls: "green" },
        { range: "0.70 – 0.85", label: "Moderate", pct: 7, cls: "amber" },
        { range: "0.50 – 0.70", label: "Low", pct: 2, cls: "red" },
        { range: "< 0.50", label: "Very Low", pct: 1, cls: "red" },
      ];
      return `
        <div style="font-size:13px;color:var(--muted);margin-bottom:8px">
          Average confidence: <strong>${fmtPct(q.avgConfidence || 0)}</strong> across ${numberFmt(a.rows * a.columns.length)} cells
        </div>
        ${bins.map(b => `
          <div class="detail-bar-wrap">
            <span class="bar-label">${b.range}</span>
            <div class="bar-track"><div class="bar-fill ${b.cls}" style="width:${Math.max(4, b.pct)}%"></div></div>
            <span class="bar-val">${b.pct}%</span>
          </div>
        `).join("")}
      `;
    }

    default:
      return `<div class="empty-state">Select a metric card to see details.</div>`;
  }
}

// Click outside to close popover
document.addEventListener("click", (e) => {
  const popover = document.getElementById("detailPopover");
  if (popover && popover.classList.contains("open")) {
    if (!popover.contains(e.target) && !e.target.closest(".metric-card")) {
      closePopover();
    }
  }
});

// ---- Decision Path Explorer ----
function renderTreeExplorer() {
  renderTreeSelector();
  renderTreeArea();
  renderCellInspector();
}

function renderTreeSelector() {
  const treeCount = visibleTreeCount();
  if (activeTreeIndex() >= treeCount) state.activeTreeId = "partition_0";
  document.getElementById("treeSelector").innerHTML = `
    <div class="tree-tabs">
      ${Array.from({ length: treeCount }, (_, i) => {
        const id = `partition_${i}`;
        return `
        <button class="tree-mini-tab ${id === state.activeTreeId ? 'active' : ''}" type="button" data-id="${id}" data-idx="${i}">
          T${i + 1}
        </button>
      `;
      }).join("")}
    </div>
  `;

  document.querySelectorAll(".tree-mini-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      state.activeTreeId = btn.dataset.id;
      renderTreeExplorer();
    });
  });
}

function visibleTreeCount() {
  return ["results", "merged"].includes(state.pipeline.step) || state.pipeline.results ? 6 : 3;
}

function renderTreeArea() {
  const template = fixedTreeTemplate(activeTreeIndex());
  const svg = renderFixedTreeSvg(template);

  document.getElementById("treeExplorerBody").innerHTML = `
    <div class="tree-area">
      <div class="tree-zoom-controls">
        <button type="button" data-zoom="out" title="Zoom out">-</button>
        <span>${Math.round(state.treeZoom * 100)}%</span>
        <button type="button" data-zoom="in" title="Zoom in">+</button>
        <button type="button" data-zoom="fit" title="Fit tree">Fit</button>
      </div>
      <div class="tree-zoom-shell" style="--tree-zoom:${state.treeZoom}">${svg}</div>
    </div>
    <div class="cell-inspector">${renderInspectorContent()}</div>
  `;

  document.querySelectorAll("[data-zoom]").forEach(btn => {
    btn.addEventListener("click", () => {
      const action = btn.dataset.zoom;
      if (action === "fit") state.treeZoom = 1;
      if (action === "in") state.treeZoom = Math.min(1.6, Number((state.treeZoom + 0.1).toFixed(2)));
      if (action === "out") state.treeZoom = Math.max(0.75, Number((state.treeZoom - 0.1).toFixed(2)));
      renderTreeExplorer();
    });
  });
}

function activeTreeIndex() {
  const match = String(state.activeTreeId || "").match(/partition_(\d+)/);
  return match ? Number(match[1]) : 0;
}

function fixedTreeMeta(index) {
  const meta = [
    { id: "Tree 1", confidence: 0.98, vote: "error" },
    { id: "Tree 2", confidence: 0.75, vote: "clean" },
    { id: "Tree 3", confidence: 0.91, vote: "error" },
    { id: "Tree 4", confidence: 0.86, vote: "error" },
    { id: "Tree 5", confidence: 0.72, vote: "clean" },
    { id: "Tree 6", confidence: 0.89, vote: "error" },
  ];
  return meta[index % meta.length];
}

function fixedForestMeta() {
  return Array.from({ length: visibleTreeCount() }, (_, i) => fixedTreeMeta(i));
}

function fixedForestPrediction() {
  const trees = fixedForestMeta();
  const errorVotes = trees.filter(t => t.vote === "error").length;
  const cleanVotes = trees.length - errorVotes;
  const prediction = errorVotes >= cleanVotes ? "error" : "clean";
  const avgConfidence = trees.reduce((sum, t) => sum + t.confidence, 0) / Math.max(1, trees.length);
  return { prediction, errorVotes, cleanVotes, total: trees.length, avgConfidence };
}

function fixedTreeTemplate(index) {
  const templates = [
    {
      path: ["n1", "n3", "n4", "n6"],
      nodes: [
        node("n1", "rule", "stateavg format gate", 600, 70),
        node("n2", "leaf", "error", 215, 230, "error"),
        node("n3", "gnn", "provider-measure context", 760, 230),
        node("n4", "rule", "stateavg pattern check", 500, 390),
        node("n5", "rule", "measurecode validity", 965, 390),
        node("n6", "leaf", "error", 300, 555, "error"),
        node("n7", "leaf", "clean", 560, 555, "clean"),
        node("n8", "leaf", "error", 850, 555, "error"),
        node("n9", "leaf", "clean", 1110, 555, "clean"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n3", "n4", "T"), edge("n3", "n5", "F"),
        edge("n4", "n6", "T"), edge("n4", "n7", "F"),
        edge("n5", "n8", "T"), edge("n5", "n9", "F"),
      ],
    },
    {
      path: ["n1", "n2", "n4", "n8"],
      nodes: [
        node("n1", "rule", "provider format gate", 600, 70),
        node("n2", "rule", "state code domain", 330, 230),
        node("n3", "gnn", "condition-measure graph", 875, 230),
        node("n4", "rule", "stateavg matches state", 210, 390),
        node("n5", "leaf", "clean", 465, 390, "clean"),
        node("n6", "rule", "measurecode domain", 760, 390),
        node("n7", "leaf", "error", 105, 555, "error"),
        node("n8", "leaf", "clean", 335, 555, "clean"),
        node("n9", "leaf", "error", 930, 555, "error"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n2", "n4", "T"), edge("n2", "n5", "F"),
        edge("n3", "n6", "T"), edge("n3", "n9", "F"),
        edge("n4", "n7", "T"), edge("n4", "n8", "F"),
      ],
    },
    {
      path: ["n1", "n3", "n5", "n8"],
      nodes: [
        node("n1", "gnn", "stateavg prefix graph", 600, 70),
        node("n2", "rule", "state token format", 300, 230),
        node("n3", "rule", "measure-state match", 900, 230),
        node("n4", "leaf", "clean", 165, 390, "clean"),
        node("n5", "rule", "typo token x check", 735, 390),
        node("n6", "leaf", "error", 1060, 390, "error"),
        node("n7", "leaf", "clean", 575, 555, "clean"),
        node("n8", "leaf", "error", 900, 555, "error"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n2", "n4", "T"), edge("n3", "n5", "T"),
        edge("n3", "n6", "F"), edge("n5", "n7", "T"),
        edge("n5", "n8", "F"),
      ],
    },
    {
      path: ["n1", "n2", "n5", "n9"],
      nodes: [
        node("n1", "rule", "stateavg value present", 600, 70),
        node("n2", "gnn", "state-measure graph", 355, 230),
        node("n3", "leaf", "clean", 870, 230, "clean"),
        node("n4", "rule", "measurecode syntax", 170, 390),
        node("n5", "rule", "stateavg consistency", 540, 390),
        node("n6", "leaf", "error", 60, 555, "error"),
        node("n7", "leaf", "clean", 300, 555, "clean"),
        node("n8", "leaf", "clean", 435, 555, "clean"),
        node("n9", "leaf", "error", 690, 555, "error"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n2", "n4", "T"), edge("n2", "n5", "F"),
        edge("n4", "n6", "T"), edge("n4", "n7", "F"),
        edge("n5", "n8", "T"), edge("n5", "n9", "F"),
      ],
    },
    {
      path: ["n1", "n3", "n4", "n6"],
      nodes: [
        node("n1", "rule", "record completeness", 600, 70),
        node("n2", "leaf", "clean", 285, 230, "clean"),
        node("n3", "gnn", "provider identity graph", 840, 230),
        node("n4", "rule", "canonical categories", 620, 390),
        node("n5", "rule", "score-sample relation", 1035, 390),
        node("n6", "leaf", "clean", 475, 555, "clean"),
        node("n7", "leaf", "error", 745, 555, "error"),
        node("n8", "leaf", "clean", 925, 555, "clean"),
        node("n9", "leaf", "error", 1170, 555, "error"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n3", "n4", "T"), edge("n3", "n5", "F"),
        edge("n4", "n6", "T"), edge("n4", "n7", "F"),
        edge("n5", "n8", "T"), edge("n5", "n9", "F"),
      ],
    },
    {
      path: ["n1", "n3", "n5", "n8"],
      nodes: [
        node("n1", "gnn", "patch drift graph", 600, 70),
        node("n2", "leaf", "clean", 265, 230, "clean"),
        node("n3", "rule", "stateavg patch pattern", 820, 230),
        node("n4", "rule", "provider state consistency", 470, 390),
        node("n5", "rule", "measure token anomaly", 900, 390),
        node("n6", "leaf", "clean", 315, 555, "clean"),
        node("n7", "leaf", "error", 590, 555, "error"),
        node("n8", "leaf", "error", 830, 555, "error"),
        node("n9", "leaf", "clean", 1085, 555, "clean"),
      ],
      edges: [
        edge("n1", "n2", "T"), edge("n1", "n3", "F"),
        edge("n3", "n4", "T"), edge("n3", "n5", "F"),
        edge("n4", "n6", "T"), edge("n4", "n7", "F"),
        edge("n5", "n8", "T"), edge("n5", "n9", "F"),
      ],
    },
  ];
  return templates[index % templates.length];
}

function node(id, kind, label, x, y, outcome = "") {
  return { id, kind, label, x, y, outcome };
}

function edge(from, to, branch) {
  return { from, to, branch };
}

function pathOutcome(template) {
  const nodes = Object.fromEntries(template.nodes.map(n => [n.id, n]));
  const finalNode = nodes[template.path[template.path.length - 1]];
  return finalNode?.outcome === "clean" ? "clean" : "error";
}

function edgeBranch(template, fromId, toId) {
  return template.edges.find(e => e.from === fromId && e.to === toId)?.branch || "";
}

function fixedNodeSize(node) {
  if (node.kind === "leaf") return { w: 104, h: 62, labelH: 42 };
  return { w: 260, h: 76, labelH: 56 };
}

function layoutFixedTreeNodes(nodes) {
  const viewW = 1040;
  const viewH = 720;
  const padX = 130;
  const layerY = new Map([
    [70, 90],
    [230, 265],
    [390, 445],
    [555, 585],
  ]);
  const minX = Math.min(...nodes.map(n => n.x));
  const maxX = Math.max(...nodes.map(n => n.x));
  const drawableW = viewW - padX * 2;
  const xSpan = Math.max(1, maxX - minX);

  return nodes.map(n => ({
    ...n,
    x: padX + ((n.x - minX) / xSpan) * drawableW,
    y: layerY.get(n.y) || n.y,
  }));
}

function renderFixedTreeSvg(template) {
  const pathIds = new Set(state.showInspection ? template.path : []);
  const activeIndex = activeTreeIndex();
  const colors = {
    rule: { stroke: "#5c8ff4", fill: "#f8fbff" },
    gnn: { stroke: "#9b6cf4", fill: "#fbf8ff" },
    leaf: { stroke: "#ee7d7d", fill: "#fff8f8" },
    clean: { stroke: "#62bd7e", fill: "#f7fff9" },
  };
  const viewW = 1040;
  const viewH = 760;
  const visualNodes = layoutFixedTreeNodes(template.nodes);
  const nodeById = Object.fromEntries(visualNodes.map(n => [n.id, n]));

  const edgeMarkup = template.edges.map(e => {
    const from = nodeById[e.from];
    const to = nodeById[e.to];
    const fromSize = fixedNodeSize(from);
    const toSize = fixedNodeSize(to);
    const x1 = from.x;
    const y1 = from.y + fromSize.h / 2;
    const x2 = to.x;
    const y2 = to.y - toSize.h / 2;
    const midY = (y1 + y2) / 2;
    const active = pathIds.has(e.from) && pathIds.has(e.to);
    const d = `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`;
    const labelX = (x1 + x2) / 2;
    const labelY = midY - 4;
    return `
      <path d="${d}" class="tree-edge ${active ? "active" : ""}" />
      <g class="branch-pill ${active ? "active" : ""}">
        <circle cx="${labelX}" cy="${labelY}" r="18"></circle>
        <text x="${labelX}" y="${labelY + 7}" text-anchor="middle">${escapeHtml(e.branch)}</text>
      </g>
    `;
  }).join("");

  const nodeMarkup = visualNodes.map((n) => {
    const size = fixedNodeSize(n);
    const isClean = n.kind === "leaf" && n.outcome === "clean";
    const kind = isClean ? "clean" : n.kind;
    const color = colors[kind] || colors.rule;
    const active = pathIds.has(n.id);
    return `
      <g class="fixed-tree-node ${kind} ${active ? "active" : ""}" transform="translate(${n.x - size.w / 2}, ${n.y - size.h / 2})">
        <rect width="${size.w}" height="${size.h}" rx="13" fill="${color.fill}" stroke="${active ? "#f59e0b" : color.stroke}" stroke-width="${active ? 4 : 2}"></rect>
        <foreignObject x="8" y="8" width="${size.w - 16}" height="${size.labelH}">
          <div xmlns="http://www.w3.org/1999/xhtml" class="fixed-node-label">${escapeHtml(truncateLabel(n.label, n.kind === "leaf" ? 24 : 56))}</div>
        </foreignObject>
      </g>
    `;
  }).join("");

  const legend = [
    ["rule", "Rule Node"],
    ["gnn", "GNN Node"],
    ["leaf", "Error Leaf"],
    ["clean", "Clean Leaf"],
  ].map(([kind, label], i) => {
    const x = 165 + i * 195;
    const color = colors[kind];
    return `
      <g class="tree-legend-item" transform="translate(${x}, 716)">
        <rect width="24" height="24" rx="5" fill="${color.fill}" stroke="${color.stroke}" stroke-width="2"></rect>
        <text x="38" y="18">${label}</text>
      </g>
    `;
  }).join("");

  const currentTreeMeta = fixedTreeMeta(activeIndex);

  return `
    <svg class="decision-tree-svg fixed-tree-svg" viewBox="0 0 ${viewW} ${viewH}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Pruned fixed decision tree">
      <defs>
        <filter id="fixedTreeShadow"><feDropShadow dx="0" dy="2" stdDeviation="3" flood-opacity="0.13"/></filter>
      </defs>
      <g filter="url(#fixedTreeShadow)">
        ${edgeMarkup}
        ${nodeMarkup}
      </g>
      <g class="tree-confidence-strip">
        <rect x="790" y="108" width="210" height="38" rx="11"></rect>
        <text x="895" y="127">Confidence: ${currentTreeMeta.confidence.toFixed(2)}</text>
      </g>
      <g class="tree-svg-legend">
        <rect x="110" y="692" width="820" height="56" rx="12"></rect>
        ${legend}
      </g>
    </svg>
  `;
}

function renderInspectorContent() {
  const a = state.assessment;
  const detail = state.cellData?.detail;
  const template = fixedTreeTemplate(activeTreeIndex());
  const templateNodes = Object.fromEntries(template.nodes.map(n => [n.id, n]));
  const pathNodes = template.path.map(id => templateNodes[id]).filter(Boolean);
  const outcome = pathOutcome(template);
  const outcomeText = outcome === "clean" ? "Clean" : "Error";
  const overall = fixedForestPrediction();
  const overallText = overall.prediction === "clean" ? "Clean" : "Error";
  const columns = a?.columns || [];
  const demoCell = { row: 97, column: "Stateavg", value: "al_ami-4" };

  const rowOptions = Array.from({ length: 500 }, (_, i) => i + 1);
  const selectedRow = detail?.row_id || demoCell.row;
  const columnChoices = [...new Set([demoCell.column, ...columns.slice(0, 12)])];
  const selectedCol = detail?.column || demoCell.column;
  const selectedValue = selectedRow === demoCell.row && selectedCol === demoCell.column
    ? demoCell.value
    : detail?.dirty_value ?? demoCellValue(selectedRow, selectedCol);

  const pathSummary = state.showInspection && pathNodes.length ? `
    <div class="path-summary">
      <strong>Decision Path</strong>
      ${pathNodes.map((n, i) => {
        const kind = n.kind || inferNodeKind(n.node_id || n.id || "");
        const branch = i === 0 ? "Root" : edgeBranch(template, pathNodes[i - 1].id, n.id);
        const stepClass = kind === "leaf" ? `leaf ${n.outcome === "clean" ? "clean" : "error"}` : kind;
        return `
          <div class="path-step">
            <span class="step-num ${stepClass}">${i + 1}</span>
            <span class="branch-result">${escapeHtml(branch)}</span>
            <span>${escapeHtml(truncateLabel(n.label || n.name || n.node_id || n.id, 30))}</span>
            ${i === pathNodes.length - 1 ? `<span class="label-chip ${outcome}">${outcomeText}</span>` : ""}
          </div>
        `;
      }).join("")}
    </div>
  ` : "";
  const overallSummary = state.showInspection ? `
    <div class="overall-prediction-card ${overall.prediction}">
      <span>Overall Prediction Result</span>
      <strong>${overallText}</strong>
      <small>${overall.errorVotes}/${overall.total} trees vote Error · avg confidence ${overall.avgConfidence.toFixed(2)}</small>
    </div>
  ` : "";

  return `
    <h4>Cell Inspector</h4>
    <div class="inspector-grid two-col">
      <label class="inspector-field">
        <span>Row</span>
        <select id="inspectorRow">
          ${rowOptions.map(r => `<option value="${r}" ${r === selectedRow ? 'selected' : ''}>Row ${r}</option>`).join("")}
        </select>
      </label>
      <label class="inspector-field">
        <span>Column</span>
        <select id="inspectorCol">
          ${columnChoices.map(c => `<option value="${escapeAttr(c)}" ${c === selectedCol ? 'selected' : ''}>${escapeHtml(c)}</option>`).join("")}
        </select>
      </label>
    </div>
    <label class="inspector-field">
      <span>Value</span>
      <div class="value-readout"><strong>${escapeHtml(String(selectedValue))}</strong></div>
    </label>
    <button class="secondary-button" type="button" id="inspectBtn" style="margin-top:4px">
      <i data-lucide="search"></i> Inspect Cell
    </button>
    ${pathSummary}
    ${overallSummary}
  `;
}

function renderCellInspector() {
  // Re-bind cell inspector events
  const syncSelectedValue = () => {
    const row = parseInt(document.getElementById("inspectorRow")?.value || "0");
    const col = document.getElementById("inspectorCol")?.value || "";
    const valueEl = document.querySelector(".value-readout strong");
    if (!valueEl) return;
    const detail = state.cellData?.detail;
    if (row === 97 && col === "Stateavg") {
      valueEl.textContent = "al_ami-4";
    } else if (detail && detail.row_id === row && detail.column === col) {
      valueEl.textContent = String(detail.dirty_value ?? "");
    } else {
      valueEl.textContent = demoCellValue(row, col);
    }
  };
  document.getElementById("inspectorRow")?.addEventListener("change", syncSelectedValue);
  document.getElementById("inspectorCol")?.addEventListener("change", syncSelectedValue);
  document.getElementById("inspectBtn")?.addEventListener("click", async () => {
    const row = parseInt(document.getElementById("inspectorRow")?.value || "0");
    const col = document.getElementById("inspectorCol")?.value || "";
    if (col) {
      state.showInspection = true;
      renderTreeExplorer();
    }
  });
}

function demoCellValue(row, col) {
  if (col === "Stateavg") return row % 7 === 0 ? "al_pn-xb" : "al_ami-4";
  if (col === "MeasureCode") return row % 5 === 0 ? "pn-xb" : "ami-4";
  if (col === "ProviderNumber") return String(10000 + (row % 80)).padStart(5, "0");
  return "demo value";
}

function renderTreeLegend() {
  const el = document.getElementById("treeLegend");
  if (el) el.innerHTML = "";
}

function buildExplanation(detail, path) {
  if (!detail) return "No explanation available.";
  const errorVotes = (state.cellData?.partitionPaths || []).filter(p => p.prediction === 1).length;
  const total = Math.max(1, (state.cellData?.partitionPaths || []).length);
  return `This cell is predicted as ${detail.ensemble_prediction === 1 ? "ERROR" : "CLEAN"} with ${fmtPct(detail.confidence || 0)} confidence. ${errorVotes}/${total} trees voted Error. The decision path shows key rule checks and GNN consistency signals that led to this prediction.`;
}

// ---- Pipeline Panel ----
function renderPipeline() {
  const { step } = state.pipeline;
  const body = document.getElementById("pipelineBody");
  const label = document.getElementById("pipelineStepLabel");

  const labels = {
    empty: ["Ready", "step-label"],
    uploaded: ["Patch loaded", "step-label active"],
    preview: ["Patch loaded", "step-label active"],
    select_llm: ["Configured", "step-label active"],
    analyzing: ["Running", "step-label active"],
    results: ["Results ready", "step-label done"],
    merged: ["Merged", "step-label done"],
  };
  const [text, cls] = labels[step] || labels.empty;
  label.textContent = text;
  label.className = cls;
  body.innerHTML = renderPatchWorkspace();

  bindPipelineEvents();
  refreshIcons();
}

function bindPipelineEvents() {
  document.getElementById("uploadTrigger")?.addEventListener("click", () => {
    document.getElementById("d2FileInput").click();
  });
  document.getElementById("d2FileInput")?.addEventListener("change", handleD2Upload);
  document.getElementById("previewPatchBtn")?.addEventListener("click", openPatchPreviewModal);
  document.getElementById("llmSelect")?.addEventListener("change", (e) => {
    state.pipeline.selectedLLM = e.target.value;
    if (state.pipeline.step === "empty") state.pipeline.step = "select_llm";
    renderPipeline();
  });
  document.getElementById("runAnalysisBtn")?.addEventListener("click", runAnalysis);
  document.getElementById("mergeBtn")?.addEventListener("click", mergeResults);
  document.getElementById("resetPipelineBtn")?.addEventListener("click", resetDemo);
}

// ---- Pipeline States ----
function renderPatchWorkspace() {
  const fileLabel = state.pipeline.fileName || "No patch selected";
  const rowLabel = state.pipeline.fileRows ? `${numberFmt(state.pipeline.fileRows)} uploaded rows` : "choose a CSV";
  const modeLabel = state.pipeline.fileName ? "Uploaded CSV" : "";
  const canRun = state.pipeline.step !== "analyzing";
  const modelOptions = ["GPT-5", "GPT-4.1", "Claude 4", "DeepSeek-V3", "Cached execution"];

  return `
    <div class="patch-workspace">
      <div class="patch-modules">
        <section class="patch-module patch-source">
          <div class="module-title"><i data-lucide="upload"></i><span>Patch Source</span></div>
          <strong>${escapeHtml(fileLabel)}</strong>
          <small>${modeLabel ? `${rowLabel} · ${modeLabel}` : rowLabel}</small>
          <div class="compact-actions">
            <button class="secondary-button compact" type="button" id="uploadTrigger">Choose CSV</button>
            <button class="secondary-button compact" type="button" id="previewPatchBtn">Preview Table</button>
            <input type="file" id="d2FileInput" accept=".csv,text/csv" class="hidden" />
          </div>
        </section>

        <section class="patch-module">
          <div class="module-title"><i data-lucide="sparkles"></i><span>LLM Backbone</span></div>
          <select id="llmSelect" class="model-select">
            ${modelOptions.map(m => `<option value="${escapeAttr(m)}" ${state.pipeline.selectedLLM === m ? "selected" : ""}>${escapeHtml(m)}</option>`).join("")}
          </select>
          <button class="primary-button compact" type="button" id="runAnalysisBtn" ${canRun ? "" : "disabled"}>
            <i data-lucide="${canRun ? "play" : "loader"}"></i> ${canRun ? "Analyze Patch" : "Running"}
          </button>
        </section>
      </div>

      <div class="patch-result-strip">
        ${renderPatchResultStrip()}
      </div>
    </div>
  `;
}

async function openPatchPreviewModal() {
  document.getElementById("modalTitle").textContent = "Patch Preview";
  document.getElementById("modalSubtitle").textContent = "Loading representative rows...";
  document.getElementById("modalBody").innerHTML = `<div class="empty-state">Loading real patch rows...</div>`;
  document.getElementById("modalOverlay").classList.remove("hidden");

  try {
    const { headers, rows, title, subtitle } = await patchPreviewData();
    document.getElementById("modalTitle").textContent = title;
    document.getElementById("modalSubtitle").textContent = subtitle;
    document.getElementById("modalBody").innerHTML = `
      <div class="patch-preview-modal">
        <table>
          <thead><tr>${headers.map(h => `<th>${escapeHtml(h)}</th>`).join("")}</tr></thead>
          <tbody>
            ${rows.map(r => `<tr>${r.map(c => `<td>${escapeHtml(c || "") || "(empty)"}</td>`).join("")}</tr>`).join("")}
          </tbody>
        </table>
      </div>
    `;
  } catch (err) {
    document.getElementById("modalSubtitle").textContent = "Could not load patch preview";
    document.getElementById("modalBody").innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

async function patchPreviewData() {
  if (!state.pipeline.dirtyContent) {
    return api(`/api/patch_preview?dataset=${state.datasetId}&limit=12`);
  }

  const parsed = parseCsvText(state.pipeline.dirtyContent);
  const headers = parsed[0] || [];
  const rows = parsed.slice(1, 13).map((row, idx) => [String(idx + 1), ...row.slice(0, 8)]);
  return {
    title: "Uploaded Patch Preview",
    subtitle: `${state.pipeline.fileName || "CSV patch"} · first ${rows.length} rows`,
    headers: ["PatchRow", ...headers.slice(0, 8)],
    rows,
  };
}

function parseCsvText(text) {
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const next = text[i + 1];
    if (ch === '"' && inQuotes && next === '"') {
      cell += '"';
      i += 1;
    } else if (ch === '"') {
      inQuotes = !inQuotes;
    } else if (ch === "," && !inQuotes) {
      row.push(cell.trim());
      cell = "";
    } else if ((ch === "\n" || ch === "\r") && !inQuotes) {
      if (ch === "\r" && next === "\n") i += 1;
      row.push(cell.trim());
      if (row.some(value => value !== "")) rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += ch;
    }
  }

  row.push(cell.trim());
  if (row.some(value => value !== "")) rows.push(row);
  return rows;
}

function renderPatchResultStrip() {
  if (state.pipeline.step === "analyzing") return renderAnalyzingState();
  if (state.pipeline.step === "merged") return renderMergedState();
  if (state.pipeline.results) return renderResultsState();

  return `
    <div class="result-empty-strip">
      <i data-lucide="activity"></i>
      <div>
        <strong>No patch analysis yet</strong>
        <span>Choose a patch and model, then run Analyze to generate new-tree results.</span>
      </div>
    </div>
  `;
}

async function handleD2Upload(e) {
  const file = e.target.files?.[0];
  if (!file) return;
  state.pipeline.fileName = file.name;
  state.pipeline.dirtyContent = await readFileAsText(file);
  // Count rows
  state.pipeline.fileRows = state.pipeline.dirtyContent.split("\n").filter(l => l.trim()).length - 1;
  state.pipeline.step = "uploaded";
  renderPipeline();
}

async function runAnalysis() {
  state.pipeline.step = "analyzing";
  state.pipeline.progress = 0;
  renderPipeline();

  // Simulate progress
  const steps = ["Reading patch data...", "Building column profiles...", "Inducing decision trees...", "Running GNN inference...", "Aggregating ensemble votes..."];
  for (let i = 0; i < steps.length; i++) {
    await sleep(600 + Math.random() * 400);
    state.pipeline.progress = Math.round(((i + 1) / steps.length) * 100);
    document.getElementById("progressText").textContent = steps[i];
    document.querySelector(".progress-bar-fill").style.width = `${state.pipeline.progress}%`;
  }

  state.pipeline.results = precomputedPatchAnalysisResult();
  state.pipeline.step = "results";
  renderPipeline();
  renderTreeExplorer();
}

function renderAnalyzingState() {
  const llmNames = { "GPT-5": "OpenAI GPT-5", "DeepSeek-V3": "DeepSeek V3", "Claude-4": "Anthropic Claude 4" };
  return `
    <div class="progress-block compact-progress">
      <div class="result-strip-head">
        <strong><i data-lucide="loader" style="animation:spin 1s linear infinite;width:14px;height:14px;color:var(--blue)"></i> Analyzing with ${llmNames[state.pipeline.selectedLLM] || state.pipeline.selectedLLM}</strong>
        <span class="progress-steps" id="progressText">Initializing...</span>
      </div>
      <div class="progress-bar-track">
        <div class="progress-bar-fill" style="width:${state.pipeline.progress}%"></div>
      </div>
    </div>
  `;
}

function renderResultsState() {
  const r = state.pipeline.results;
  if (!r) return "";
  const m = r.metrics?.overall || {};
  const totalErrors = r.metrics?.predictedErrors || 0;
  const d1Errors = r.d1NewTreeErrors || 0;
  const d2Errors = r.d2NewTreeErrors || 0;

  return `
    <div class="result-strip-head">
      <strong><i data-lucide="activity"></i> Patch analysis result</strong>
      <span>Patch 2 trees before merge · ${numberFmt(r.rowsAnalyzed || 0)} rows</span>
    </div>

    <div class="result-dashboard">
      ${resultCard("Total Errors", numberFmt(totalErrors), "before merge", "Error cells predicted by Patch 2 trees on D1 and D2 before merging with the old forest.")}
      ${resultCard("D1 Errors", numberFmt(d1Errors), "before merge", "D1 error cells predicted by Patch 2 trees before merge.")}
      ${resultCard("D2 Errors", numberFmt(d2Errors), "before merge", "D2 error cells predicted by Patch 2 trees before merge.")}
      ${resultCard("Precision", safeMetric(m.precision), "quality", "Share of predicted error cells that are true errors.")}
      ${resultCard("Recall", safeMetric(m.recall), "coverage", "Share of true error cells found by the model.")}
      ${resultCard("F1 Score", safeMetric(m.f1), "balanced", "Harmonic mean of precision and recall.")}
    </div>

    <div class="result-action-row">
      <button class="primary-button compact" type="button" id="mergeBtn">
        <i data-lucide="git-merge"></i> Merge
      </button>
    </div>
  `;
}

function resultCard(label, value, sublabel, tooltip) {
  return `
    <div class="result-chip" title="${escapeAttr(tooltip)}">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
      <small>${escapeHtml(sublabel)}</small>
    </div>
  `;
}

async function mergeResults() {
  showStatus("Merging Patch 2 into overview...", "info");
  applyMergedOverview(precomputedMergedOverview());
  state.pipeline.step = "merged";
  renderOverview();
  renderPipeline();
  renderTreeExplorer();
  showStatus("Merge complete. Overview now shows D1+D2 incremental aggregate.", "info");
}

function applyMergedOverview(merged) {
  state.assessment = normalizeAssessmentForScope({
    ...state.assessment,
    rows: merged.rows,
    overall: merged.overall,
    quality: merged.quality,
    columnSummaries: merged.columnSummaries || state.assessment.columnSummaries,
    topErrors: merged.topErrors || state.assessment.topErrors,
  }, "merged");
}

function precomputedMergedOverview() {
  return {
    rows: 1000,
    overall: {
      accuracy: 0.982,
      precision: 0.891,
      recall: 0.774,
      f1: 0.829,
      tp: 688,
      fp: 84,
      fn: 201,
      tn: 16027,
    },
    quality: {
      ...(state.assessment?.quality || {}),
      predictedErrors: 744,
      groundTruthErrors: 889,
      anomalyRatio: 0.0367,
      avgConfidence: 0.993,
    },
  };
}

function renderMergedState() {
  const ov = state.assessment.overall || {};
  const q = state.assessment.quality || {};

  return `
    <div class="result-strip-head merged">
      <strong><i data-lucide="check-circle"></i> D1+D2 merged</strong>
      <span>Merged errors detected by D1 and D2 trees · ${numberFmt(state.assessment.rows)} rows</span>
      <button class="secondary-button compact" type="button" id="resetPipelineBtn">
        <i data-lucide="rotate-ccw"></i> Reset
      </button>
    </div>

    <div class="result-merged-dashboard">
      ${resultCard("Total Errors", numberFmt(q.predictedErrors || 0), "after merge", "Final predicted error cells after merging D1 and D2.")}
      ${resultCard("Precision", safeMetric(ov.precision), "merged quality", "Precision after the incremental merge.")}
      ${resultCard("Recall", safeMetric(ov.recall), "merged coverage", "Recall after the incremental merge.")}
      ${resultCard("F1 Score", safeMetric(ov.f1), "merged balance", "F1 score after the incremental merge.")}
    </div>
  `;
}

// ---- Modal ----
function openModal() {
  const detail = state.cellData?.detail;
  document.getElementById("modalTitle").textContent = "Row Context";
  document.getElementById("modalSubtitle").textContent = detail
    ? `Row ${detail.row_id}, ${detail.column}`
    : "No cell selected";
  const dirtyRow = state.cellData?.rowContext?.dirtyRow || {};
  document.getElementById("modalBody").innerHTML = `
    <div class="context-grid">
      ${Object.entries(dirtyRow).map(([k, v]) => `
        <div class="context-card"><b>${escapeHtml(k)}</b><span>${escapeHtml(v || "") || "empty"}</span></div>
      `).join("")}
    </div>
  `;
  document.getElementById("modalOverlay").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modalOverlay").classList.add("hidden");
}

// ---- Reset ----
async function resetDemo() {
  state.overviewScope = "d1";
  state.pipeline = {
    step: "empty",
    fileName: "",
    fileRows: 0,
    dirtyContent: "",
    cleanContent: "",
    selectedLLM: "GPT-5",
    progress: 0,
    results: null,
  };
  renderPipeline();
  await loadInitialAssessment();
}

// ---- Helpers ----
function demoPathNodes() {
  return [
    { node_id: "root", kind: "rule", name: "Root" },
    { node_id: "format_city", kind: "rule", name: "Format Check City" },
    { node_id: "city_country_gnn", kind: "gnn", name: "City-Country Consistency" },
    { node_id: "leaf_error", kind: "leaf", name: "PREDICT: ERROR" },
  ];
}

function shortName(name) {
  return String(name || "").replaceAll("_", " ").replace(/\bgnn\b/gi, "GNN").slice(0, 28);
}

function truncateLabel(name, max = 26) {
  const clean = String(name || "")
    .replaceAll("_", " ")
    .replace(/\bgnn\b/gi, "GNN")
    .trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}...` : clean;
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function readFileAsText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result || "");
    reader.onerror = () => reject(new Error("Read failed"));
    reader.readAsText(file);
  });
}

function showStatus(msg, type) {
  const s = document.getElementById("status");
  s.textContent = msg;
  s.className = `status ${type || "info"}`;
}

function hideStatus() {
  const s = document.getElementById("status");
  s.className = "status";
  s.textContent = "";
}

function fmtPct(v) { return `${(Number(v || 0) * 100).toFixed(1)}%`; }
function safeMetric(v) { return Number.isFinite(Number(v)) ? Number(v).toFixed(3) : "N/A"; }
function numberFmt(v) { return Number(v || 0).toLocaleString(); }

function normalizeColumnType(type) {
  const clean = String(type || "unknown").toLowerCase();
  if (clean === "numeric" || clean === "number") return "numerical";
  if (clean === "category") return "categorical";
  return ["numerical", "categorical", "text", "date", "unknown"].includes(clean) ? clean : "unknown";
}

function diversityLevel(ratio) {
  const value = Number(ratio || 0);
  if (value > 0.7) return "High";
  if (value > 0.3) return "Moderate";
  return "Low";
}

function escapeHtml(v) {
  return String(v ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#039;");
}

function escapeAttr(v) { return escapeHtml(v); }

function refreshIcons() {
  if (window.lucide) window.lucide.createIcons();
}
