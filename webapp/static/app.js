// ============================================================================
// Looper Web Console — SPA controller (vanilla ES modules, no build step)
//
// Enterprise console. Consolidates the platform into focused modules:
//   Dashboard · Tasks (inline New Task + execution-loop selector) · Monitor
//   (ApexCharts visualizations + insights) · CEO Agent (JARVIS-style voice) ·
//   Models (provider + model registry in one module) · Knowledge Graph.
//
// Removed modules (2026-08-06 rationalisation): Live Feed, Memory, Assistant,
// separate New Task view, and the split Providers view (folded into Models).
// ============================================================================

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---- access token (only when WEB_AUTH_TOKEN is set server-side) -----------
const AUTH_KEY = "looper-auth-token";
const getAuthToken = () => localStorage.getItem(AUTH_KEY) || "";
const setAuthToken = (t) => t ? localStorage.setItem(AUTH_KEY, t)
                              : localStorage.removeItem(AUTH_KEY);
function authHeaders(extra = {}) {
  const t = getAuthToken();
  return t ? { ...extra, Authorization: `Bearer ${t}` } : extra;
}

const api = {
  async get(p) {
    const r = await fetch(p, { headers: authHeaders() });
    if (!r.ok) throw await err(r);
    return r.json();
  },
  async send(method, p, body) {
    const r = await fetch(p, {
      method,
      headers: authHeaders(body ? { "Content-Type": "application/json" } : {}),
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw await err(r);
    return r.status === 204 ? {} : r.json();
  },
  post(p, b) { return this.send("POST", p, b); },
  patch(p, b) { return this.send("PATCH", p, b); },
  put(p, b) { return this.send("PUT", p, b); },
  del(p) { return this.send("DELETE", p); },
  async audio(p, body) {
    const r = await fetch(p, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    });
    if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || r.statusText); }
    return r.arrayBuffer();
  },
};
async function err(r) {
  if (r.status === 401) {
    // session expired (no token configured) — the sign-in page is the door
    if (!getAuthToken()) { window.location.href = "/login"; }
    return new Error("Unauthorized — this server requires an access token. Click 🔑 Access token in the sidebar and enter it.");
  }
  let d = ""; try { d = (await r.json()).detail; } catch { d = r.statusText; }
  return new Error(typeof d === "string" ? d : JSON.stringify(d) || `HTTP ${r.status}`);
}

// Turn a raw API/model error into a clear, actionable user message. The webapp
// surfaces model failures as 502 "couldn't reach the model: ...", which means
// the LiteLLM gateway (:4000) or the provider key is unavailable — say so
// plainly instead of dumping an opaque stack string.
function friendlyError(e, fallback = "something went wrong") {
  const raw = String((e && e.message) || e || "");
  const lower = raw.toLowerCase();
  if (lower.includes("couldn't reach the model") || lower.includes("unreachable")
      || lower.includes("all connection attempts failed")) {
    return "The model couldn't be reached. The AI gateway (port 4000) may be "
      + "stopped, or the provider key is missing/expired. Start the gateway or "
      + "check the key in Models, then try again.";
  }
  if (lower.includes("unauthorized") || lower.includes("401")) {
    return "Access denied — this server requires an access token (🔑 in the sidebar) "
      + "or the provider key is invalid.";
  }
  if (raw) return raw;
  return fallback;
}

function toast(msg, kind = "info") {
  const t = document.createElement("div");
  t.className = `toast ${kind}`; t.textContent = msg;
  $("body").appendChild(t);
  // attach to .toasts container if present
  const host = $("#toasts"); if (host) host.appendChild(t);
  setTimeout(() => { t.style.opacity = "0"; setTimeout(() => t.remove(), 300); }, 3800);
}

const APPROVAL_MODES = [
  ["required", "Required", "Human approves before publishing (safest)"],
  ["plan", "Plan", "Approve the plan first, then auto-build & publish"],
  ["auto", "Auto", "No human gate — publish when all gates pass"],
  ["bypass", "Bypass", "No human gate AND skip the review stage"],
];

function fmtStatus(s) { return `<span class="badge s-${s}">${esc(s.replace(/_/g, " "))}</span>`; }
function fmtAgo(ts) {
  if (!ts) return "—";
  const d = Math.max(0, Date.now() / 1000 - ts);
  if (d < 60) return `${Math.floor(d)}s`;
  if (d < 3600) return `${Math.floor(d / 60)}m`;
  if (d < 86400) return `${Math.floor(d / 3600)}h`;
  return `${Math.floor(d / 86400)}d`;
}

// ---- state ----------------------------------------------------------------
const state = {
  view: "dashboard", projects: [], models: [], loops: [],
  range: "all", customFrom: "", customTo: "",
  filterProject: "", filterStatus: "",
};

// ---- theme ----------------------------------------------------------------
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("looper-theme", theme);
  const btn = $("#themeToggle");
  if (btn) {
    $(".theme-icon", btn).textContent = theme === "dark" ? "🌙" : "☀️";
    $(".theme-label", btn).textContent = theme === "dark" ? "Dark" : "Light";
  }
}
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "dark" ? "light" : "dark");
}

// ---- modal ----------------------------------------------------------------
let taskModalTimer = null;
// Monotonic guard for async modal fills: showTask/drilldown open the modal
// immediately and fill it later; if the user opens another modal in between,
// the stale fill must not clobber the newer one (seq check before every write).
let modalSeq = 0;

function openModal(html) {
  $("#modalBox").innerHTML = html;
  $("#modal").classList.remove("hidden");
  // lock the page behind the modal so a deep drilldown never scrolls away
  document.body.classList.add("modal-open");
}
function closeModal() {
  clearInterval(taskModalTimer); taskModalTimer = null;
  $("#modal").classList.add("hidden");
  document.body.classList.remove("modal-open");
}
window.closeLooperModal = closeModal;
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
// Delegate published-files collapse AND the drill-down "View all" button ONCE on
// #modal (survives re-renders, never double-fires).
$("#modal").addEventListener("click", (e) => {
  const all = e.target.closest("[data-view-all]");
  if (all) {
    const tile = all.dataset.drillView;
    closeModal();
    // set the Tasks view status filter to the tile's group, then jump there
    state.filterStatus = TILE_STATUS_FILTER[tile] || "";
    state.filterProject = "";
    nav("tasks");
    return;
  }
  const head = e.target.closest("[data-collapse]");
  if (!head) return;
  const body = head.nextElementSibling;
  if (body) {
    body.classList.toggle("hidden");
    const arrow = head.querySelector("span");
    if (arrow) arrow.textContent = body.classList.contains("hidden") ? "▶" : "▼";
  }
});

// ---- date range -----------------------------------------------------------
function rangeParams() {
  const now = Date.now() / 1000;
  const day = 86400;
  if (state.range === "day") return { since: now - day };
  if (state.range === "week") return { since: now - 7 * day };
  if (state.range === "month") return { since: now - 30 * day };
  if (state.range === "custom") {
    const p = {};
    if (state.customFrom) p.since = new Date(state.customFrom).getTime() / 1000;
    if (state.customTo) p.until = new Date(state.customTo).getTime() / 1000 + day;
    return p;
  }
  return {};
}
function rangeQuery() {
  const p = rangeParams();
  return Object.entries(p).map(([k, v]) => `${k}=${v}`).join("&");
}

// ============================================================================
// Views
// ============================================================================
const views = {};

views.dashboard = async () => {
  const q = rangeQuery();
  const ov = await api.get("/api/overview" + (q ? "?" + q : ""));
  const g = ov.grouped || {};
  const tiles = [
    ["total", "Total tasks", g.total || 0, "☰"],
    ["published", "Published", g.published || 0, "✓"],
    ["waiting", "Waiting", g.waiting || 0, "✋"],
    ["in_flight", "In flight", g.in_flight || 0, "⚙"],
    ["failed", "Failed", g.failed || 0, "✕"],
  ];
  const tilesHtml = tiles.map(([key, label, num, ic]) => {
    const pct = key === "total" ? 100 : (g.total ? Math.round((num / g.total) * 100) : 0);
    return `
    <div class="card stat" data-tile="${key}">
      <div class="stat-num">${num}</div>
      <div class="stat-label">${label}</div>
      <div class="stat-accent">${ic}</div>
      <div class="bar" style="width:${Math.max(6, pct)}%"></div>
      <div class="stat-hint">click to view</div>
    </div>`;
  }).join("");

  const eng = ov.engine || {};
  const both = (await api.get("/api/tasks?status=awaiting_approval,needs_input"));
  const approvals = both.filter((t) => t.status === "awaiting_approval");
  const blocked = both.filter((t) => t.status === "needs_input");
  const niCount = blocked.length;
  const niBanner = niCount ? `
    <div class="banner banner-warn">
      <div class="flex between wrap"><strong>⚠ ${niCount} task(s) need your input</strong>
        <button class="btn btn-sm" data-nav="tasks" data-status="needs_input">Open tasks</button></div>
      ${blocked.map((t) => `<div style="margin-top:6px"><code>${esc(t.display_id || t.id)}</code> — ${esc((t.question || "").slice(0, 90))}</div>`).join("")}
    </div>` : "";
  const approvalsBanner = approvals.length ? `
    <div class="banner banner-approve">
      <div class="flex between wrap"><strong>✋ ${approvals.length} task(s) awaiting your approval</strong>
        <button class="btn btn-primary btn-sm" data-nav="tasks" data-status="awaiting_approval">Review</button></div>
    </div>` : "";

  return `
    ${niBanner}
    ${approvalsBanner}
    <div class="toolbar">
      <span class="muted">Range:</span>
      ${["all", "day", "week", "month", "custom"].map((r) =>
        `<button class="chip ${state.range === r ? "active" : ""}" data-range="${r}">${
          { all: "All time", day: "Today", week: "7 days", month: "30 days", custom: "Custom" }[r]}</button>`).join("")}
      ${state.range === "custom" ? `
        <input type="date" class="input" id="cFrom" style="max-width:160px" value="${state.customFrom}">
        <span class="muted">→</span>
        <input type="date" class="input" id="cTo" style="max-width:160px" value="${state.customTo}">
        <button class="btn btn-sm" id="applyRange">Apply</button>` : ""}
    </div>
    <div class="grid grid-stats">${tilesHtml}</div>
    <div class="card" style="margin-top:16px">
      <div class="flex between">
        <strong>Engine</strong>
        ${eng.running ? '<span class="badge s-published">running</span>' : '<span class="badge s-pending">stopped</span>'}
      </div>
      <div class="kv" style="margin-top:12px">
        <dt>Uptime</dt><dd class="mono">${eng.running ? fmtAgo(eng.started_at) : "—"}</dd>
        <dt>Heartbeat</dt><dd class="mono">${eng.heartbeat_s}s</dd>
        <dt>Max concurrent</dt><dd class="mono">${eng.max_tasks}</dd>
        <dt>Gateway</dt><dd class="mono">${esc(eng.gateway || "")}</dd>
        <dt>Projects</dt><dd class="mono">${ov.projects}</dd>
        <dt>Exec loop (default)</dt><dd class="mono">${state.loops.find((l) => l.legacy)?.id || "linear"}</dd>
      </div>
    </div>`;
};

const TILE_LABELS = {
  total: "All tasks", published: "Published tasks", waiting: "Waiting tasks",
  in_flight: "In-flight tasks", failed: "Failed / blocked tasks",
};
// How a dashboard tile drill-down maps to the Tasks view's status filter, so the
// "View all" button shows exactly the group the tile represents. `null` = no filter
// (all tasks).
const TILE_STATUS_FILTER = {
  total: null,
  published: "published",
  // Match the server's tile groupings exactly (webapp/services.py overview)
  // so "Open in Tasks view" shows the same tasks the drilldown modal listed.
  waiting: "pending,awaiting_approval,approved,needs_input",
  in_flight: "checkout,planning,working,verifying,securing,reviewing,publishing",
  failed: "failed,blocked",
};
async function drilldown(tile) {
  const label = TILE_LABELS[tile] || tile;
  const seq = ++modalSeq;
  const q = rangeQuery();
  // Open the modal IMMEDIATELY (the old popup behaviour) so the click always
  // responds, then fill in the task list once the (fast) data arrives.
  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>${label} <span class="muted" style="font-size:13px">…</span></h2>
    <div class="muted" style="margin-top:16px;padding:24px;text-align:center">Loading ${label.toLowerCase()}…</div>`);
  bindTaskActions($("#modalBox"));
  try {
    const ov = await api.get("/api/overview" + (q ? "?" + q : ""));
    const ids = new Set((ov.group_ids || {})[tile] || []);
    const all = await api.get("/api/tasks?limit=500");
    const rows = all.filter((t) => ids.has(t.id));
    const body = rows.length ? rows.map(taskRowFull).join("") :
      `<tr><td colspan="6" class="muted">No tasks in this group for the selected range.</td></tr>`;
    // repopulate the same modal window with the loaded rows + a "View all" shortcut
    const viewAllBtn = `<div style="margin-top:14px;display:flex;justify-content:flex-end">
      <button class="btn btn-ghost btn-sm" data-drill-view="${tile}" data-view-all>Open in Tasks view →</button>
    </div>`;
    if (seq !== modalSeq) return;  // a newer modal opened meanwhile — don't clobber
    $("#modalBox").innerHTML = `
      <button class="modal-close" onclick="closeLooperModal()">×</button>
      <h2>${label} <span class="muted" style="font-size:13px">(${rows.length})</span></h2>
      <div style="margin-top:14px"><table class="table">
        <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Loop</th><th>Activity</th></tr></thead>
        <tbody>${body}</tbody></table></div>
      ${viewAllBtn}`;
    bindTaskActions($("#modalBox"));
  } catch (e) {
    if (seq !== modalSeq) return;
    const modalBox = $("#modalBox");
    if (modalBox) modalBox.innerHTML = `<button class="modal-close" onclick="closeLooperModal()">×</button>
      <div class="empty"><div class="big">⚠</div>${esc(friendlyError(e))}</div>`;
  }
}

// ---- task rows ------------------------------------------------------------
function taskRow(t) {
  const act = (t.activity && !["published", "failed", "blocked"].includes(t.status))
    ? `<div class="activity">${esc(t.activity)}</div>` : "";
  return `<tr class="row-click" data-open="${t.id}">
    <td><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 60)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td><span class="mono">${esc(t.loop || "linear")}</span></td>
    <td style="max-width:200px">${act}</td>
    ${t.awaiting_approval ? `<td><button class="btn btn-ok btn-sm" data-approve="${t.id}">Approve</button></td>` : ""}
  </tr>`;
}
function taskRowFull(t) {
  const actions = [];
  if (t.awaiting_approval) actions.push(`<button class="btn btn-ok btn-sm" data-approve="${t.id}">${t.plan_gate ? "Approve plan" : "Approve"}</button>`);
  if (t.can_rerun) actions.push(`<button class="btn btn-sm" data-rerun="${t.id}">↻ Run again</button>`);
  const del = t.can_delete ? `<button class="btn btn-danger btn-sm" data-delete="${t.id}">🗑</button>` : "";
  const act = (t.activity && !["published", "failed", "blocked"].includes(t.status))
    ? `<div class="activity">${esc(t.activity)}</div>` : "";
  return `<tr>
    <td class="row-click" data-open="${t.id}"><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 55)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td><span class="mono">${esc(t.loop || "linear")}</span></td>
    <td style="max-width:180px">${act}</td>
    <td>${actions.join(" ")}</td>
    <td>${del}</td>
  </tr>`;
}

// ---- New Task form (inline, consolidated; includes execution-loop selector) --
function newTaskForm() {
  const projOpts = state.projects.map((p) =>
    `<option value="${p.id}">${esc(p.name)} — leader ${esc(p.leader)}</option>`).join("");
  const loopOpts = `<option value="">Please choose…</option>` + state.loops.map((l) =>
    `<option value="${esc(l.id)}">${esc(l.label)}</option>`).join("");
  return `
  <div class="card">
    <div class="section-title" style="margin-top:0">New Task</div>
    <div class="form">
      <div class="grid2">
        <div class="field"><label>Project</label>
          <select class="select" id="sProject">${projOpts}</select></div>
        <div class="field"><label>Execution loop</label>
          <select class="select" id="sLoop" title="How this task is orchestrated">${loopOpts}</select>
          <div class="hint" id="loopHint"></div></div>
      </div>
      <div id="loopDiagram" class="loop-diagram hidden"></div>
      <div id="loopLive" class="loop-live hidden"></div>
      <div class="field"><label>Task description</label>
        <textarea class="textarea" id="sDesc" style="min-height:88px"
          placeholder="Describe the OUTCOME you want, not code — the leader plans and delegates."></textarea></div>
      <div class="field"><label>Attach files (optional)</label>
        <input type="file" id="sFiles" multiple class="input" /></div>
      <div class="flex">
        <button class="btn btn-primary" id="sSubmit">Queue task</button>
        <span class="muted">The engine picks it up on the next heartbeat.</span>
      </div>
    </div>
  </div>`;
}

// ---- loop diagram renderer (animated SVG per strategy) --------------------
function renderLoopDiagram(id) {
  const el = document.getElementById("loopDiagram");
  if (!el) return;
  if (!id) { el.classList.add("hidden"); el.innerHTML = ""; return; }
  el.classList.remove("hidden");
  const def = (state.loops || []).find((l) => l.id === id) || {};
  // Object.hasOwn guards against prototype-chain keys (e.g. id="toString");
  // def.label is operator-editable data, so escape it like any other HTML.
  el.innerHTML = Object.hasOwn(LOOP_DIAGRAMS, id)
    ? LOOP_DIAGRAMS[id]
    : `<div class="muted" style="padding:16px;text-align:center">No diagram for "${esc(def.label || id)}" yet.</div>`;
}

// ---- Live Pipeline (follows the SELECTED loop) -----------------------------
// The panel under the loop diagram always reflects the loop currently chosen
// in the New Task form: it polls for tasks actually running that loop and
// re-renders immediately whenever the selection changes.
let _loopLiveTimer = null;

function stopLoopLive() {
  if (_loopLiveTimer) { clearInterval(_loopLiveTimer); _loopLiveTimer = null; }
  const box = $("#loopLive");
  if (box) { box.classList.add("hidden"); box.innerHTML = ""; }
}

function renderLoopLive(loopId) {
  const box = $("#loopLive");
  if (!box || !loopId) return;
  api.get("/api/tasks?limit=200").then((tasks) => {
    if (!box || !$("#loopLive")) return;                 // view re-rendered
    const active = (tasks || []).filter((t) =>
      t.loop === loopId && !["published", "failed", "blocked"].includes(t.status));
    const def = (state.loops || []).find((l) => l.id === loopId) || {};
    const head = `<div class="section-title" style="margin-top:10px">Live pipeline — ${esc(def.label || loopId)} <span class="muted" style="font-size:11px">(auto-refresh 2s)</span></div>`;
    if (!active.length) {
      box.innerHTML = head + `<div class="muted" style="font-size:12px;padding:4px 0">No tasks are currently running this loop.</div>`;
      return;
    }
    const rows = active.map((t) => `
      <div class="loop-live-row" data-open="${t.id}">
        <span class="mono" style="font-size:11px">${esc(t.id.slice(0, 8))}</span>
        <span class="tag" style="font-size:10px">${fmtStatus(t.status)}</span>
        <span class="muted" style="font-size:11px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.activity || t.stage || "")}</span>
        <span class="pulse" style="width:7px;height:7px"></span>
      </div>`).join("");
    box.innerHTML = head + `<div style="display:flex;flex-direction:column;gap:4px;margin-top:4px">${rows}</div>`;
    // clicking a live row opens that task's detail modal
    $$(".loop-live-row", box).forEach((r) => r.addEventListener("click", () => showTask(r.dataset.open)));
  }).catch(() => {});
}

function startLoopLive(loopId) {
  stopLoopLive();
  if (!loopId) return;
  const box = $("#loopLive");
  if (!box) return;
  box.classList.remove("hidden");
  renderLoopLive(loopId);                                  // immediate update
  _loopLiveTimer = setInterval(() => renderLoopLive(loopId), 2000);
}

const LOOP_DIAGRAMS = {};

// Linear pipeline — straight left-to-right sequential stages
LOOP_DIAGRAMS.linear = `
<div class="loop-flow">
  <div class="flow-stage"><span class="flow-dot demand"></span>Demand</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot plan"></span>Plan</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot build"></span>Build</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Verify</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot secure"></span>Secure</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot review"></span>Review</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot publish"></span>Publish</div>
</div>
<div class="hint" style="text-align:center;margin-top:10px">Sequential pipeline — each stage completes before the next begins. Reliable and predictable.</div>`;

// Plan-then-review — approval gate before work starts
LOOP_DIAGRAMS.plan_review = `
<div class="loop-flow">
  <div class="flow-stage"><span class="flow-dot demand"></span>Demand</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot plan"></span>Plan</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage flow-gate"><span class="flow-dot gate"></span>✋ Review Gate</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot build"></span>Build</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Verify</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot secure"></span>Secure</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot publish"></span>Publish</div>
</div>
<div class="hint" style="text-align:center;margin-top:10px">Plan first, get human approval, then auto-execute. Safety gate before any work.</div>`;

// Swarm — parallel fan-out
LOOP_DIAGRAMS.swarm = `
<div class="loop-flow" style="flex-wrap:wrap;justify-content:center;gap:8px">
  <div class="flow-stage"><span class="flow-dot demand"></span>Demand</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot plan"></span>Plan</div>
  <div class="flow-arrow">→</div>
  <div style="display:flex;flex-direction:column;align-items:center;gap:6px;padding:8px;border:2px dashed var(--accent2);border-radius:12px;min-width:140px">
    <div class="flow-stage"><span class="flow-dot build"></span>Worker</div>
    <div class="flow-stage"><span class="flow-dot build"></span>Worker</div>
    <div class="flow-stage"><span class="flow-dot build"></span>Worker</div>
    <div class="muted" style="font-size:10px">parallel</div>
  </div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Merge</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Verify</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot publish"></span>Publish</div>
</div>
<div class="hint" style="text-align:center;margin-top:10px">Parallel workers attack the same problem, then results merge. Fast, concurrent.</div>`;

// Supervisor — loop with reflection feedback
LOOP_DIAGRAMS.supervisor = `
<div class="loop-flow" style="flex-wrap:wrap;justify-content:center;gap:8px">
  <div class="flow-stage"><span class="flow-dot demand"></span>Demand</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot plan"></span>Plan</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot build"></span>Build</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage flow-gate"><span class="flow-dot gate"></span>🧠 Supervise</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Verify</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot publish"></span>Publish</div>
</div>
<div class="loop-supervise-loop">
  <span class="loop-supervise-label">↻ Feedback loop</span>
</div>
<div class="hint" style="text-align:center;margin-top:10px">Supervisor reflects after each build and feeds back improvements before finalising.</div>`;

// Progressive — milestone-by-milestone
LOOP_DIAGRAMS.progressive = `
<div class="loop-flow" style="flex-wrap:wrap;justify-content:center;gap:8px">
  <div class="flow-stage"><span class="flow-dot demand"></span>Milestone 1</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot build"></span>Build</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Deliver</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot demand"></span>Milestone 2</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot build"></span>Build</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot verify"></span>Deliver</div>
  <div class="flow-arrow">→</div>
  <div class="flow-stage"><span class="flow-dot publish"></span>Publish</div>
</div>
<div class="hint" style="text-align:center;margin-top:10px">Break the goal into milestones. Each milestone builds, delivers, then the next begins.</div>`;

views.tasks = async () => {
  const params = new URLSearchParams({ limit: "500" });
  if (state.filterProject) params.set("project", state.filterProject);
  if (state.filterStatus) params.set("status", state.filterStatus);
  const tasks = await api.get("/api/tasks?" + params.toString());
  const projOpts = ['<option value="">All projects</option>',
    ...state.projects.map((p) => `<option value="${p.id}" ${state.filterProject === p.id ? "selected" : ""}>${esc(p.name)}</option>`)].join("");
  const statuses = ["", "pending", "checkout", "planning", "working", "verifying",
    "securing", "reviewing", "awaiting_approval", "approved", "publishing",
    "published", "needs_input", "failed", "blocked"];
  // A tile drilldown sets a comma-separated group (e.g. the waiting tile →
  // "pending,awaiting_approval,approved,needs_input"); a single select can't
  // show a set, so reflect the first member and let the banner/list show the
  // real filter rather than lying with "All statuses".
  const fList = (state.filterStatus || "").split(",").filter(Boolean);
  const shown = fList.length ? fList[0] : state.filterStatus;
  const sel = (s) => (s === shown ? "selected" : "");
  const statOpts = statuses.map((s) => `<option value="${s}" ${sel(s)}>${s || "All statuses"}</option>`).join("");
  const rows = tasks.length ? tasks.map(taskRowFull).join("") :
    `<tr><td colspan="7" class="muted">No matching tasks.</td></tr>`;
  return `
    ${newTaskForm()}
    <div class="toolbar" style="margin-top:16px">
      <select class="select" id="fProject" style="max-width:200px">${projOpts}</select>
      <select class="select" id="fStatus" style="max-width:200px">${statOpts}</select>
      <div class="spacer"></div>
      <button class="btn btn-ghost btn-sm" data-clear-finished>🧹 Clear finished</button>
    </div>
    <div class="card"><table class="table">
      <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Loop</th><th>Activity</th><th>Actions</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
};

views.projects = async () => {
  const cards = state.projects.map(projectCard).join("");
  return `<div class="grid grid-cards">${cards || '<div class="empty"><div class="big">▤</div>No projects yet.</div>'}</div>
    <button class="fab" id="addProject" title="Add project">＋</button>`;
};

function projectCard(p) {
  const mode = p.approval_mode || (p.require_approval ? "required" : "auto");
  return `
    <div class="card">
      <div class="flex between"><strong>${esc(p.name)}</strong>
        <span class="tag ${p.repository ? "repo-tag" : ""}">${p.repository ? "repo" : "greenfield"}</span></div>
      <div class="kv" style="margin-top:12px">
        <dt>ID</dt><dd class="mono">${esc(p.id)}</dd>
        <dt>Leader</dt><dd class="mono">${esc(p.leader)}</dd>
        <dt>Worker</dt><dd class="mono">${esc(p.worker)}</dd>
        <dt>Approval</dt><dd><span class="badge s-awaiting_approval">${esc(mode)}</span></dd>
        <dt>Concurrency</dt><dd class="mono">${p.worker_concurrency}</dd>
        <dt>Verify</dt><dd class="mono">${p.verify.map(esc).join("<br>") || "—"}</dd>
      </div>
      <div class="flex" style="margin-top:14px">
        <button class="btn btn-sm" data-edit-project="${p.id}">✎ Edit</button>
        <div class="spacer"></div>
        <button class="btn btn-danger btn-sm" data-del-project="${p.id}">Delete</button>
      </div>
    </div>`;
}

function modelOptions(selected) {
  return state.models.map((m) =>
    `<option value="${esc(m.alias)}" ${m.alias === selected ? "selected" : ""}>${esc(m.alias)} — ${esc(m.model)}</option>`).join("");
}

function projectEditor(p) {
  const isNew = !p;
  p = p || { id: "", name: "", leader: state.models[0]?.alias || "",
             worker: state.models[0]?.alias || "", approval_mode: "required",
             worker_concurrency: 3, verify: [] };
  const mode = p.approval_mode || "required";
  return `
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>${isNew ? "Add project" : "Edit " + esc(p.name)}</h2>
    <div class="form" style="margin-top:14px">
      ${isNew ? `<div class="field"><label>Project ID (lowercase, no spaces)</label>
        <input class="input" id="pId" placeholder="my-project"></div>` : ""}
      <div class="field"><label>Name</label><input class="input" id="pName" value="${esc(p.name)}"></div>
      <div class="grid2">
        <div class="field"><label>Leader model</label><select class="select" id="pLeader">${modelOptions(p.leader)}</select></div>
        <div class="field"><label>Worker model</label><select class="select" id="pWorker">${modelOptions(p.worker)}</select></div>
      </div>
      <div class="field"><label>Approval method</label>
        <div class="chips" id="pApproval">
          ${APPROVAL_MODES.map(([v, lbl, desc]) =>
            `<button class="chip ${v === mode ? "active" : ""}" data-mode="${v}" title="${esc(desc)}">${lbl}</button>`).join("")}
        </div>
        <div class="hint" id="approvalHint">${esc(APPROVAL_MODES.find((m) => m[0] === mode)[2])}</div>
      </div>
      <div class="grid2">
        <div class="field"><label>Worker concurrency</label>
          <input class="input" id="pConc" type="number" min="1" max="16" value="${p.worker_concurrency}"></div>
      </div>
      <div class="field"><label>Verify commands (one per line)</label>
        <textarea class="textarea" id="pVerify" style="min-height:70px">${esc((p.verify || []).join("\n"))}</textarea></div>
      <div class="flex"><button class="btn btn-primary" id="pSave" data-id="${esc(p.id)}" data-new="${isNew}">${isNew ? "Create project" : "Save changes"}</button></div>
    </div>`;
}

function openProjectEditor(p) {
  openModal(projectEditor(p));
  let mode = (p && p.approval_mode) || "required";
  $$("#pApproval .chip").forEach((c) => c.addEventListener("click", () => {
    mode = c.dataset.mode;
    $$("#pApproval .chip").forEach((x) => x.classList.toggle("active", x === c));
    $("#approvalHint").textContent = APPROVAL_MODES.find((m) => m[0] === mode)[2];
  }));
  $("#pSave").addEventListener("click", async () => {
    const isNew = $("#pSave").dataset.new === "true";
    const payload = {
      name: $("#pName").value.trim(),
      leader: $("#pLeader").value, worker: $("#pWorker").value,
      approval_mode: mode, worker_concurrency: parseInt($("#pConc").value, 10) || 3,
      verify: $("#pVerify").value.split("\n").map((s) => s.trim()).filter(Boolean),
    };
    try {
      if (isNew) {
        payload.id = $("#pId").value.trim();
        if (!payload.id) { toast("Project ID is required", "err"); return; }
        await api.post("/api/projects", payload);
        toast("Project created", "ok");
      } else {
        await api.patch("/api/projects/" + $("#pSave").dataset.id, payload);
        toast("Project updated", "ok");
      }
      closeModal();
      state.projects = await api.get("/api/projects");
      render();
    } catch (e) { toast(e.message, "err"); }
  });
}

// ---- Models + Providers consolidated (item 3) ------------------------------
views.models = async () => {
  let providers = [];
  try { providers = await api.get("/api/providers"); } catch { providers = []; }
  const modelRows = state.models.map((m) => `
    <tr>
      <td><span class="tag">${esc(m.alias)}</span></td>
      <td class="mono">${esc(m.model)}</td>
      <td class="mono">${esc(m.api_base) || "—"}</td>
      <td>${m.key_env ? (m.key_set
        ? `<span class="badge s-published">${esc(m.key_env)} ✓</span>`
        : `<span class="badge s-failed">${esc(m.key_env)} ✕</span>`) : '<span class="muted">local</span>'}</td>
      <td class="mono muted">${m.fallbacks.map(esc).join(" → ") || "—"}</td>
    </tr>`).join("");
  const providerCards = providers.map((p) => {
    const keyBadge = p.requires_key
      ? (p.key_present ? `<span class="badge s-published">key ✓</span>` : `<span class="badge s-failed">key ✕</span>`)
      : `<span class="badge s-published">no key needed</span>`;
    const keyUi = p.requires_key ? `
      <div style="margin-top:10px">
        <button class="btn btn-sm" data-key-provider="${esc(p.id)}">🔑 ${p.key_present ? "Update key" : "Set key"}</button>
        <div class="key-form hidden" data-key-form="${esc(p.id)}" style="margin-top:8px">
          <div class="flex" style="gap:6px">
            <input type="password" class="input" data-key-input="${esc(p.id)}"
              placeholder="sk-…" autocomplete="off" spellcheck="false" />
            <button class="btn btn-primary btn-sm" data-key-save="${esc(p.id)}">Save</button>
          </div>
        </div>
      </div>` : "";
    const ex = (p.example_models || []).map((m) => `<code class="chip-soft">${esc(m)}</code>`).join(" ");
    return `<div class="card">
      <div class="flex between"><strong>${esc(p.label)}</strong>${keyBadge}</div>
      <div class="kv" style="margin-top:10px">
        <dt>ID</dt><dd class="mono">${esc(p.id)}</dd>
        <dt>API base</dt><dd class="mono">${esc(p.api_base) || "—"}</dd>
      </div>
      ${p.notes ? `<div class="hint" style="margin-top:6px">${esc(p.notes)}</div>` : ""}
      <div style="margin-top:8px">${ex}</div>
      ${keyUi}
    </div>`;
  }).join("");
  return `
    <div class="card">
      <div class="section-title" style="margin-top:0">Execution loops</div>
      <div class="hint" style="margin-bottom:8px">Choose one per task from the New Task form. The legacy linear loop is always available.</div>
      <div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(250px,1fr))">
        ${state.loops.map((l) => `
          <div class="insight">
            <div class="flex between"><span class="mono" style="color:var(--accent)">${esc(l.id)}</span>
              ${l.legacy ? '<span class="badge s-published">default</span>' : '<span class="badge s-pending">experimental</span>'}</div>
            <div style="font-weight:600;margin-top:6px">${esc(l.label)}</div>
            <div class="hint" style="margin-top:4px">${esc(l.summary)}</div>
          </div>`).join("")}
      </div>
    </div>
    <div class="card">
      <div class="section-title" style="margin-top:0">Model registry</div>
      <div class="hint" style="margin-bottom:10px">Routed through the LiteLLM gateway. Assign to a project's leader/worker in the Projects editor. Keys are never shown.</div>
      <table class="table">
        <thead><tr><th>Alias</th><th>Model</th><th>API base</th><th>Key</th><th>Fallback chain</th></tr></thead>
        <tbody>${modelRows || '<tr><td colspan="5" class="muted">No models configured.</td></tr>'}</tbody>
      </table>
    </div>
    <div class="card">
      <div class="section-title" style="margin-top:0">Providers</div>
      <div class="hint" style="margin-bottom:10px">Set an API key to enable a provider. Persisted to <span class="mono">.env.local</span> (git-ignored) and applied live, no restart.</div>
      <div class="grid grid-cards">${providerCards}</div>
    </div>`;
};

function bindProviders() {
  $$("[data-key-provider]").forEach((b) => b.addEventListener("click", () => {
    const f = $(`[data-key-form="${b.dataset.keyProvider}"]`);
    if (f) f.classList.toggle("hidden");
  }));
  $$("[data-key-save]").forEach((b) => b.addEventListener("click", async () => {
    const id = b.dataset.keySave;
    const input = $(`[data-key-input="${id}"]`);
    const key = (input && input.value || "").trim();
    if (!key) { toast("Key cannot be empty", "err"); return; }
    b.disabled = true; b.textContent = "Saving…";
    try {
      const r = await api.put(`/api/providers/${encodeURIComponent(id)}/key`, { key });
      toast(`Key saved (${r.masked}) — live now`, "ok");
      render();
    } catch (e) { toast(e.message, "err"); b.disabled = false; b.textContent = "Save"; }
  }));
}

// ---- Monitor (redesigned, item 7) ------------------------------------------
const MONITOR_STATUSES = "checkout,planning,working,verifying,securing,reviewing,publishing";
const monitorCache = new Map();
let monitorTimer = null;
let _charts = [];

function destroyCharts() { (_charts || []).forEach((c) => { try { c.destroy(); } catch {} }); _charts = []; }

views.monitor = async () => {
  let ov = { grouped: {}, counts: {} };
  try { ov = await api.get("/api/overview"); } catch {}
  const g = ov.grouped || {};
  const counts = ov.counts || {};

  const insights = [
    ["in_flight", g.in_flight || 0, "In flight"],
    ["published", g.published || 0, "Published"],
    ["waiting", g.waiting || 0, "Waiting"],
    ["needs_input", g.needs_input || (counts.needs_input || 0), "Need input"],
    ["total", g.total || 0, "Total tasks"],
    ["failed", g.failed || 0, "Failed"],
  ];
  const insightHtml = insights.map(([k, num, lbl]) => `
    <div class="insight"><div class="num">${num}</div><div class="lbl">${lbl}</div></div>`).join("");

  return `
    <div class="insight-grid">${insightHtml}</div>
    <div class="chart-card">
      <div class="section-title" style="margin-top:0">Task distribution by status</div>
      <div class="chart-box" id="statusChart"></div>
    </div>
    <div class="card">
      <div class="section-title" style="margin-top:0">Live agents <span class="muted">(auto-refresh 2s)</span></div>
      <div class="monitor-grid" id="monitorGrid"></div>
    </div>`;
};

function drawMonitorCharts() {
  destroyCharts();
  const mount = $("#statusChart");
  if (!mount) return;
  // The ApexCharts CDN script tag is async — it can still be loading when
  // this runs. Poll briefly before falling back so a slow network still gets
  // charts instead of a permanent "failed to load" message.
  let tries = 20; // ~10s of 500ms polls
  const attempt = () => {
    if (typeof ApexCharts !== "undefined" || --tries <= 0) {
      renderStatusChart(mount);
      return;
    }
    setTimeout(attempt, 500);
  };
  attempt();
}

async function renderStatusChart(mount) {
  if (typeof ApexCharts === "undefined") {
    mount.innerHTML = '<span class="muted">ApexCharts failed to load (offline for the CDN).</span>';
    return;
  }
  try {
    const ov = await api.get("/api/overview");
    const counts = ov.counts || {};
    const labels = Object.keys(counts);
    const data = Object.values(counts);
    const palettes = {
      published: "#82d616", awaiting_approval: "#fbcf33", needs_input: "#ea0606",
      failed: "#ea0606", blocked: "#ea0606", pending: "#8392ab",
      planning: "#cb0c9f", working: "#cb0c9f", verifying: "#cb0c9f",
      securing: "#2152ff", reviewing: "#17c1e8", approved: "#fbcf33", publishing: "#17c1e8",
    };
    mount.innerHTML = "";
    _charts.push(new ApexCharts(mount, {
      chart: { type: "bar", toolbar: { show: false }, fontFamily: "inherit" },
      series: [{ name: "Tasks", data }],
      colors: labels.map((l) => palettes[l] || "#8392ab"),
      plotOptions: { bar: { borderRadius: 6, columnWidth: "55%", distributed: true } },
      dataLabels: { enabled: false },
      xaxis: { categories: labels, labels: { rotate: -35 } },
      yaxis: { min: 0, forceNiceScale: true },
      stroke: { curve: "smooth" },
      legend: { show: false },
      states: { hover: { filter: { type: "lighten" } } },
      grid: { borderColor: "#e9ecef" },
    }));
    _charts[_charts.length - 1].render();
  } catch { /* view may have re-rendered; next draw will retry */ }
}

async function monitorCardHtml(t) {
  let live = null;
  try { live = await api.get(`/api/tasks/${t.id}/live`); } catch {}
  const cmds = (live && live.commands && live.commands.length)
    ? `<div class="mon-cmds">${live.commands.slice(-3).map((c) =>
        `<span class="${c.exit_code === 0 || c.exit_code == null ? "ok" : "bad"}">${esc(String(c.command || c.event || ""))}</span>`).join("")}</div>`
    : "";
  const think = t.thinking
    ? `<div class="mon-think" title="${esc(t.thinking)}">${esc(t.thinking.slice(0, 120))}</div>`
    : "";
  return `
    <div class="flex between">
      <strong class="mono">${esc(t.display_id || t.id)} <span class="clip">${esc((t.description || "").slice(0, 42))}</span></strong>
      <span class="tag">${esc(t.project_id)}</span>
    </div>
    <div class="flex" style="gap:6px; margin:8px 0; flex-wrap:wrap; align-items:center">
      ${fmtStatus(t.status)}
      <span class="badge s-pending">${esc(t.stage_label || t.stage || t.status)}</span>
      <span class="mon-agent">loop: <code>${esc(t.loop || "linear")}</code> · agent: <code>${esc(t.agent || "?")}</code></span>
    </div>
    <div class="mon-activity">${esc(t.activity || "")}</div>
    ${think}
    ${cmds}`;
}

async function monitorRefresh() {
  const grid = $("#monitorGrid");
  if (!grid) return;
  let tasks = [];
  try { tasks = await api.get(`/api/tasks?status=${MONITOR_STATUSES}`); } catch { return; }
  if (!tasks.length) {
    monitorCache.clear();
    if (!grid.querySelector(".mon-empty")) {
      // Meaningful idle state: tell the user WHY nothing is in-flight and how
      // to start work, instead of a bare "no agents" line.
      let stateLine = "No in-flight tasks — the queue is idle.";
      try {
        const eng = await api.get("/api/engine");
        if (!eng.running) stateLine = "Engine is stopped — nothing will run until you press Start.";
        else stateLine = "Engine is running and the queue is idle. Submit a task to see it work.";
      } catch {}
      grid.innerHTML = `<div class="empty mon-empty" style="grid-column:1/-1">
        <div class="big">⚡</div>
        <div style="font-size:14px;font-weight:600">Nothing is running right now</div>
        <div class="muted" style="margin-top:6px;max-width:340px">${esc(stateLine)}</div>
      </div>`;
    }
    return;
  }
  const seen = new Set();
  const emptyEl = grid.querySelector(".mon-empty");
  if (emptyEl) emptyEl.remove();
  for (const t of tasks) {
    seen.add(t.id);
    const html = await monitorCardHtml(t);
    if (monitorCache.get(t.id) === html) continue;
    monitorCache.set(t.id, html);
    const el = grid.querySelector(`[data-mon-task="${CSS.escape(t.id)}"]`);
    if (el) el.outerHTML = `<div class="mon-card" data-mon-task="${esc(t.id)}">${html}</div>`;
    else grid.insertAdjacentHTML("beforeend", `<div class="mon-card" data-mon-task="${esc(t.id)}">${html}</div>`);
  }
  $$(".mon-card", grid).forEach((el) => {
    if (!seen.has(el.dataset.monTask)) { monitorCache.delete(el.dataset.monTask); el.remove(); }
  });
}
function startMonitor() { stopMonitor(); monitorRefresh(); monitorTimer = setInterval(monitorRefresh, 2000); }
function stopMonitor() { clearInterval(monitorTimer); monitorTimer = null; }

// ---- task detail modal ----------------------------------------------------
// Opens the modal IMMEDIATELY so the click always responds; the body is
// filled once the detail fetches land (previously the modal opened only
// after ~7 sequential fetches, freezing the UI during any latency).
async function showTask(id) {
  const seq = ++modalSeq;
  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>Task <span class="mono">${esc(id.slice(0, 8))}</span> <span class="muted" style="font-size:13px">…</span></h2>
    <div class="muted" style="margin-top:16px;padding:24px;text-align:center">Loading task…</div>`);
  bindTaskActions($("#modalBox"));
  try {
    await showTaskBody(id, seq);
  } catch (e) {
    if (seq !== modalSeq) return;  // a newer modal opened meanwhile
    const box = $("#modalBox");
    if (box) box.innerHTML = `<button class="modal-close" onclick="closeLooperModal()">×</button>
      <div class="empty"><div class="big">⚠</div>${esc(friendlyError(e))}</div>`;
  }
}

async function showTaskBody(id, seq) {
  const t = await api.get(`/api/tasks/${id}`);
  let outputsHtml = "";
  try {
    const o = await api.get(`/api/tasks/${id}/outputs`);
    if (o.exists && o.files.length) {
      outputsHtml = `
        <div class="section-title">Published files (${o.files.length})</div>
        <div class="collapse-head" data-collapse>
          <span>▶</span><span class="muted">Show / hide file list</span>
        </div>
        <div class="collapse-body hidden">
          ${o.files.map((f) => `<div class="flex between" style="padding:4px 0">
            <span class="mono">${esc(f.path)}</span>
            <button class="btn btn-sm btn-ghost" data-file="${esc(f.path)}" data-file-task="${id}">view</button></div>`).join("")}
        </div>`;
    }
    // collapse toggle handled by event delegation on #modal (once) — survives
    // modal re-renders and never double-fires.
  } catch { outputsHtml = ""; }
  let attachHtml = "";
  try {
    const a = await api.get(`/api/tasks/${id}/attachments`);
    if (a.files && a.files.length) {
      attachHtml = `<div class="section-title">Attached files</div>` +
        a.files.map((f) => `<div class="flex between" style="padding:4px 0">
          <span class="mono">${esc(f.filename)}</span><span class="muted">${f.bytes} bytes</span></div>`).join("");
    }
  } catch { attachHtml = ""; }
  let summaryHtml = "";
  try {
    const s = await api.get(`/api/tasks/${id}/summary`);
    if (s && s.markdown) {
      summaryHtml = `<div class="section-title">Leader session summary <span class="muted" style="font-size:11px">(live)</span></div>
        <pre class="block" style="max-height:34vh; white-space:pre-wrap">${esc(s.markdown)}</pre>`;
    }
  } catch { summaryHtml = ""; }
  let chatHistory = [];
  try { chatHistory = await api.get(`/api/tasks/${id}/chat`); } catch {}

  let live = null, preview = null;
  try { live = await api.get(`/api/tasks/${t.id}/live`); } catch {}
  try { preview = await api.get(`/api/tasks/${t.id}/preview`); } catch {}

  const acts = [];
  if (t.can_cancel) acts.push(`<button class="btn btn-danger" data-cancel="${t.id}">🛑 Cancel task</button>`);
  if (t.awaiting_approval) {
    acts.push(`<button class="btn btn-ok" data-approve="${t.id}">✓ ${t.plan_gate ? "Approve plan" : "Approve & publish"}</button>`);
    acts.push(`<button class="btn btn-danger" data-reject="${t.id}">✕ Reject</button>`);
  }
  if (t.can_rework) acts.push(`<button class="btn btn-warn" data-rework="${t.id}">✎ Rework</button>`);
  if (preview && preview.previewable) acts.push(`<button class="btn btn-primary" data-preview="${t.id}" data-preview-url="${esc(preview.url)}">▶ Launch preview</button>`);
  if (t.can_rerun) acts.push(`<button class="btn" data-rerun="${t.id}">↻ Run again</button>`);
  if (t.can_delete) acts.push(`<button class="btn btn-danger" data-delete="${t.id}">🗑 Delete</button>`);

  const liveHtml = live ? renderLive(live, t.loop) : "";
  const needsInputHtml = t.needs_input ? `
    <div class="banner banner-warn">
      <strong>⚠ The leader needs your input</strong>
      <div style="margin-top:6px; white-space:pre-wrap">${esc(t.question || "")}</div>
      <div class="hint" style="margin-top:6px">Answer in the leader chat below — the task resumes automatically.</div>
    </div>` : "";
  const approvalHtml = t.awaiting_approval
    ? await renderApprovalBrief(t.id, (preview && preview.previewable) ? preview.url : "")
    : "";
  const previewHtml = (preview && !preview.previewable && preview.reason) ? `
    <div class="hint" style="font-size:12px; margin-top:6px">▶ Preview unavailable — ${esc(preview.reason)}</div>` : "";

  // Fill the already-open modal (opened by showTask with a loading state).
  if (seq !== modalSeq) return;  // a newer modal opened meanwhile — don't clobber
  $("#modalBox").innerHTML = `
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>Task ${esc(t.display_id || t.id)}</h2>
    <div class="muted" style="white-space:pre-wrap">${esc(t.description)}</div>
    ${needsInputHtml}
    ${approvalHtml}
    <div class="kv" style="margin-top:16px">
      <dt>Loop</dt><dd><span class="tag">${esc(t.loop || "linear")}</span></dd>
      <dt>Project</dt><dd><span class="tag">${esc(t.project_id)}</span></dd>
      <dt>Status</dt><dd id="taskModalStatus">${fmtStatus(t.status)}</dd>
      <dt>Attempts</dt><dd class="mono">${t.attempts}</dd>
      <dt>Verify</dt><dd class="mono">${(t.verify_commands || []).map(esc).join("<br>") || "(project defaults)"}</dd>
    </div>
    <div class="progress" id="taskModalProgress" style="margin:10px 0 14px"><i style="width:${t.progress}%"></i></div>
    <div class="flex wrap">${acts.join(" ")}</div>
    <div class="section-title">Result</div>
    <pre class="block">${esc(t.result) || "(no result yet)"}</pre>
    <div id="taskLiveBox">${liveHtml}</div>
    ${previewHtml}
    ${outputsHtml}
    ${attachHtml}
    ${summaryHtml}
    <div class="section-title">Leader chat</div>
    <div id="chatThread" class="chat-thread">${renderChatThread(chatHistory)}</div>
    <div class="flex" style="gap:8px; margin-top:8px; align-items:flex-end">
      <textarea id="chatInput" class="textarea" style="resize:both; min-height:60px; flex:1"
        placeholder="Ask the leader about this task, or reply to its question…"></textarea>
      <button class="btn btn-primary btn-sm" id="chatSend" data-chat-task="${t.id}">Ask</button>
    </div>`;
  bindTaskActions($("#modalBox"));
  const thread = $("#chatThread");
  if (thread) thread.scrollTop = thread.scrollHeight;
  setTimeout(_initMindMap, 0);

  clearInterval(taskModalTimer); taskModalTimer = null;
  const TERMINAL = ["published", "failed", "blocked"];
  const modalHidden = () => $("#modal").classList.contains("hidden");
  if (!TERMINAL.includes(t.status) && seq === modalSeq && !modalHidden()) {
    taskModalTimer = setInterval(async () => {
      // Never poll a hidden modal (closed mid-fetch, or a newer modal open).
      if (modalHidden()) { clearInterval(taskModalTimer); taskModalTimer = null; return; }
      try {
        const t2 = await api.get(`/api/tasks/${id}`);
        if (TERMINAL.includes(t2.status)) { clearInterval(taskModalTimer); taskModalTimer = null; }
        let live2 = null;
        try { live2 = await api.get(`/api/tasks/${id}/live`); } catch {}
        const box = $("#taskLiveBox");
        if (box) { box.innerHTML = live2 ? renderLive(live2, t.loop) : ""; setTimeout(_initMindMap, 0); }
        const badge = $("#taskModalStatus");
        if (badge) badge.innerHTML = fmtStatus(t2.status);
        const bar = $("#taskModalProgress");
        if (bar) bar.innerHTML = `<i style="width:${t2.progress}%"></i>`;
      } catch {}
    }, 2000);
  }
}

function renderChatThread(hist) {
  if (!hist || !hist.length) return '<div class="muted" style="padding:8px 0">No conversation yet.</div>';
  return hist.map((m) => `
    <div class="chat-msg chat-${m.role === "user" ? "user" : "assistant"}">
      <div class="chat-role">${m.role === "user" ? "You" : "Leader"}</div>
      <div class="chat-content">${esc(m.content).replace(/\n/g, "<br>")}</div>
    </div>`).join("");
}

// ---- live task view + static mind map (items 3, 8) -------------------------
function renderLive(live, loopId) {
  const loopTag = loopId ? ` <span class="tag" style="font-size:10px">${esc(loopId)}</span>` : "";
  const flow = (live.flow || []).map((s) => `
    <div class="flow-step flow-${s.state}" title="${esc(s.agent)}"><div class="flow-dot"></div><div class="flow-label">${esc(s.label)}</div></div>`).join(`<div class="flow-arrow">→</div>`);
  const agentLine = live.current_agent ? `
    <div class="live-now"><span class="pulse"></span>
      <strong>${esc(live.current_label || live.current_stage || "")}</strong>
      <span class="muted">— agent: <code>${esc(live.current_agent)}</code></span>
    </div>` : "";
  // Loop-aware parallel lanes: swarm-style loops fan the workers out — show
  // the subtasks as parallel lanes instead of one sequential row.
  const subs = (live.subtasks || []).length ? `
    <div class="section-title">Subtasks delegated to workers</div>
    <div class="sub-lanes">${live.subtasks.map((s) => `
      <div class="sub-lane"><span class="pulse" style="width:7px;height:7px"></span><code>${esc(s.id)}</code> ${esc(s.title)}</div>`).join("")}
    </div>` : "";
  const thinking = live.thinking ? `
    <div class="section-title">What the agent is thinking</div>
    <pre class="block think" style="max-height:18vh; white-space:pre-wrap">${esc(live.thinking)}</pre>` : "";
  const cmds = (live.commands || []).length ? `
    <div class="section-title">Commands executed (${live.commands.length})</div>
    <pre class="block" style="max-height:22vh">${live.commands.map((c) =>
      `${c.exit_code === 0 || c.exit_code == null ? "✓" : "✗"} ${esc(String(c.command || c.event || ""))}`).join("\n")}</pre>` : "";
  return `
    <div class="section-title">Live pipeline${loopTag}</div>
    ${agentLine}
    <div class="flow">${flow}</div>
    ${thinking}
    ${subs}
    ${cmds}
    <div class="section-title">Mind map</div>
    <div class="hint">Leader → subtasks → workers → gates → artifacts. Active nodes highlighted; static layout, no animation.</div>
    ${renderMindMap(live.mind_map, live.leader_model, live.worker_model)}`;
}

// ---- static, meaningful mind map (item 8: no distracting physics) ----------
const MM_COLORS = {
  task: "#cb0c9f", leader: "#7928ca", worker: "#82d616", artifact: "#ff0080",
  project: "#2152ff", memory: "#fbcf33", model: "#8392ab", subtask: "#cb0c9f",
  note: "#17c1e8", human: "#ea0606", agent: "#7928ca",
};
function renderMindMap(map) {
  if (!map || !(map.nodes || []).length) return "";
  // build a static adjacency list from edges
  const nodes = map.nodes || [];
  const edges = map.edges || [];
  const byId = {}; nodes.forEach((n) => byId[n.id] = n);
  const children = {};
  edges.forEach((e) => { if (!children[e.from]) children[e.from] = []; children[e.from].push(e.to); });
  const roots = nodes.filter((n) => !edges.some((e) => e.to === n.id));
  function row(nid, depth) {
    const n = byId[nid]; if (!n) return "";
    const color = MM_COLORS[n.kind] || "#8b9bb4";
    const label = (n.label || n.id || "").split("\n")[0];
    // the ACTIVE node is the agent currently handling the task — give it a
    // purposeful working pulse + a clear "in progress" label (no random motion).
    const cls = n.active ? "mm-node active working" : "mm-node";
    const workingBadge = n.active
      ? '<span class="badge s-planning">⚙ working</span>' : "";
    const pad = depth * 26;
    const kids = (children[nid] || []).map((k) => row(k, depth + 1)).join("");
    return `
      <div style="margin-left:${pad}px;margin-top:6px">
        <div class="${cls}" style="border-left:4px solid ${color}">
          <span class="mm-kind">${esc(n.kind || "?")}</span>
          <span>${esc(label)}</span>${workingBadge}
        </div>
        ${kids}
      </div>`;
  }
  const rootList = roots.length ? roots.map((r) => row(r.id, 0)).join("") : "";
  return `
    <div class="mm-legend">
      ${Object.entries(MM_COLORS).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")}
    </div>
    <div class="mm-wrap block" style="padding:8px 12px">${rootList || '<span class="muted">No nodes yet.</span>'}</div>`;
}
function _initMindMap() {
  // Mind map is rendered statically in renderMindMap — no vis.js host needed.
  // Kept as a no-op hook so call sites stay consistent.
}

// ---- approval brief -------------------------------------------------------
async function renderApprovalBrief(id, previewUrl = "") {
  let b;
  try { b = await api.get(`/api/tasks/${id}/approval-brief`); } catch { return ""; }
  const list = (arr, empty) => (arr && arr.length)
    ? `<ul class="clean">${arr.map((x) => `<li>${esc(String(x))}</li>`).join("")}</ul>`
    : `<div class="muted">${esc(empty)}</div>`;
  return `
    <div class="banner banner-approve">
      <strong>✋ Your approval is required</strong>
      ${previewUrl ? `
        <div class="section-title" style="margin-top:10px">Live preview of the output</div>
        <iframe src="${previewUrl}" class="approval-preview" sandbox="allow-scripts allow-forms"
          style="width:100%;height:300px;border:1px solid var(--border);border-radius:10px"></iframe>` : ""}
      <div style="margin-top:6px">${esc(b.what_you_are_approving || "")}</div>
      <div class="section-title" style="margin-top:10px">Done</div>
      ${list(b.done, "Nothing marked done yet.")}
      <div class="section-title">Missing / issues</div>
      ${list(b.missing, "Nothing outstanding.")}
      <div class="section-title">Verification</div>
      ${list(b.verification, "") || `<div class="muted">${esc((b.verify_reason || "").slice(0, 300))}</div>`}
      ${b.interactive ? `<div class="hint" style="margin-top:8px">This is a playable / interactive deliverable — it needs a live check, not just a green gate.</div>` : ""}
    </div>`;
}

// ============================================================================
// CEO Agent — with JARVIS-style voice (items 4 + 8)
// ============================================================================
const ceoState = { history: [], confirmDestructive: false, status: null };
const TIER_BADGE = { read: "#4b7bec", write: "#f6b73c", destructive: "#f55f6c" };

function renderCeoActions(actions) {
  if (!actions || !actions.length) return "";
  const rows = actions.map((a) => {
    const color = TIER_BADGE[a.tier] || "#8b9bb4";
    const icon = a.ok ? "✓" : (a.blocked ? "⛔" : "✕");
    const err = a.error ? ` — ${esc(String(a.error)).slice(0, 160)}` : "";
    return `<div style="font-size:12px;padding:3px 0">
      <span style="color:${color};font-weight:600">${icon} ${esc(a.tool)}</span>
      <span class="muted"> [${esc(a.tier)}]</span>${err}</div>`;
  }).join("");
  return `<div class="actions-box"><div class="muted" style="font-size:11px;text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px">Actions taken</div>${rows}</div>`;
}

views.ceo = async () => {
  let st = null, tools = [], vcap = null;
  try { st = await api.get("/api/ceo/status"); } catch {}
  try { tools = await api.get("/api/ceo/tools"); } catch {}
  try { vcap = await api.get("/api/voice"); } catch {}
  ceoState.status = st;
  const writesOn = st && st.allow_writes;
  const banner = writesOn
    ? `<div class="banner banner-warn"><b>⚠ FULL OPERATOR CONTROL IS ON.</b> This agent's tool calls take real effect. Irreversible actions still need the confirmation toggle below. Disable by unsetting <code>LOOP_CEO_ALLOW_WRITES</code>.</div>`
    : `<div class="banner banner-approve"><b>Advisory mode (safe).</b> The CEO reads everything but every mutation is refused. Grant real control with <code>LOOP_CEO_ALLOW_WRITES=1</code> + restart.</div>`;
  const counts = st ? st.tiers || {} : {};
  const toolList = tools.map((t) =>
    `<div style="padding:2px 0;font-size:12px"><span style="color:${TIER_BADGE[t.tier] || "#8b9bb4"};font-weight:600">●</span> <code>${esc(t.name)}</code> <span class="muted">${esc(t.description)}</span></div>`).join("");
  const ms = (ceoState.history || []).map((m) => `
    <div class="chat-msg chat-${m.role}">
      <div class="chat-role">${m.role === "user" ? "You" : "CEO"}</div>
      <div class="chat-content">${esc(m.content).replace(/\n/g, "<br>")}</div>
      ${m.role === "assistant" ? renderCeoActions(m.actions) : ""}
    </div>`).join("") || `<div class="muted" style="padding:10px 0">Describe an outcome — the CEO decides which project it belongs to and acts. e.g. &quot;What&#39;s failing right now?&quot; or &quot;Get project2 to add a contact form.&quot;</div>`;

  const voiceUi = vcap && vcap.tts ? `
    <div class="flex" style="gap:6px;align-items:center;margin-bottom:10px;font-size:12px">
      <button class="btn btn-sm" id="ceoMic" title="Hold and speak">🎤 Speak</button>
      <button class="btn btn-sm" id="ceoConv" title="Voice conversation: after the CEO replies aloud the mic re-arms automatically — hands-free turn-taking">🎙 Conversation</button>
      <span id="ceoOrb" class="ceo-orb" title="CEO voice — speaking / listening"><i></i><i></i><i></i></span>
      <select class="select btn-sm" id="ceoVoice" style="max-width:200px;padding:6px 10px">
        ${(vcap.voices || []).map((v) => `<option value="${v}" ${v === vcap.default_voice ? "selected" : ""}>${esc(v)}</option>`).join("")}
      </select>
      <span class="muted">The CEO replies aloud, sentence by sentence.</span>
    </div>` : "";

  return `
    ${banner}
    <div class="card">
      <div class="flex between wrap" style="gap:8px;margin-bottom:10px">
        <div class="flex" style="gap:14px;align-items:center;font-size:12px">
          <span class="muted">${st ? st.tool_count : "?"} tools</span>
          <span style="color:${TIER_BADGE.read}">● ${counts.read || 0} read</span>
          <span style="color:${TIER_BADGE.write}">● ${counts.write || 0} write</span>
          <span style="color:${TIER_BADGE.destructive}">● ${counts.destructive || 0} destructive</span>
          <span class="muted">model: <code>${esc((st && st.model) || "")}</code></span>
        </div>
        <div class="flex" style="gap:8px">
          <button class="btn btn-ghost btn-sm" id="cTools">🧰 Capabilities</button>
          <button class="btn btn-ghost btn-sm" id="cAudit">📜 Audit log</button>
          <button class="btn btn-ghost btn-sm" id="cClear">🧹 Clear</button>
        </div>
      </div>
      <div id="cToolPanel" style="display:none;margin-bottom:10px;padding:10px;background:var(--panel-hi);border-radius:10px;max-height:220px;overflow:auto">${toolList}</div>
      <div id="cAuditPanel" style="display:none;margin-bottom:10px;padding:10px;background:var(--panel-hi);border-radius:10px;max-height:220px;overflow:auto"></div>
      ${voiceUi}
      <div class="chat-thread" id="cThread" style="min-height:240px;max-height:48vh;overflow:auto">${ms}</div>
      <label class="flex" style="gap:6px;align-items:center;margin-top:10px;font-size:12px;${writesOn ? "" : "opacity:.5"}">
        <input type="checkbox" id="cConfirm" ${ceoState.confirmDestructive ? "checked" : ""} ${writesOn ? "" : "disabled"}>
        <span>Allow <b style="color:var(--err)">irreversible</b> actions for the next message</span>
      </label>
      <div class="flex" style="gap:8px;margin-top:8px;align-items:flex-end">
        <textarea id="cInput" class="textarea" style="min-height:46px;flex:1" placeholder="Talk to the CEO — it plans, analyses and acts across every project."></textarea>
        <button class="btn btn-primary btn-sm" id="cSend">Send</button>
      </div>
      <div id="cStatus" class="muted" style="font-size:12px;margin-top:6px"></div>
    </div>`;
};

async function ceoSend(text) {
  const input = $("#cInput"), btn = $("#cSend"), thread = $("#cThread"), status = $("#cStatus");
  const msg = (text !== undefined ? text : (input.value || "")).trim();
  if (!msg) return;
  const confirmBox = $("#cConfirm");
  const confirmDestructive = !!(confirmBox && confirmBox.checked);
  if (input) input.value = "";
  if (btn) btn.disabled = true;
  if (status) status.textContent = "CEO is thinking — reasoning and calling tools…";
  thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-user"><div class="chat-role">You</div><div class="chat-content">${esc(msg)}</div></div>`);
  thread.scrollTop = thread.scrollHeight;
  try {
    const r = await api.post("/api/ceo/chat", { message: msg, confirm_destructive: confirmDestructive });
    ceoState.history.push({ role: "user", content: msg });
    ceoState.history.push({ role: "assistant", content: r.reply, actions: r.actions });
    thread.insertAdjacentHTML("beforeend",
      `<div class="chat-msg chat-assistant"><div class="chat-role">CEO</div><div class="chat-content"></div>${renderCeoActions(r.actions)}</div>`);
    const bubble = thread.querySelector(".chat-msg:last-child .chat-content");
    // The reply types out — the CEO feels like it is composing, not dumping.
    await typeReply(bubble, r.reply);
    const n = (r.actions || []).length;
    if (status) status.textContent = `${n} tool call${n === 1 ? "" : "s"} · ${r.rounds} round${r.rounds === 1 ? "" : "s"}`;
    if (confirmBox) { confirmBox.checked = false; ceoState.confirmDestructive = false; }
    // Spoken reply — short segments with pauses, human pacing.
    speakSegments(r.reply, () => {
      // Turn-taking: in voice-conversation mode, re-arm the mic so the user
      // can answer hands-free — a real back-and-forth.
      if (_ceoConvMode && !_ceoStopSpeaking) toggleCeoMic();
    });
  } catch (e) {
    if (status) status.textContent = `Error: ${friendlyError(e)}`;
  } finally {
    if (btn) btn.disabled = false;
    thread.scrollTop = thread.scrollHeight;
  }
}

// ---- conversational speech: typing + sentence-by-sentence TTS --------------
async function typeReply(el, text) {
  if (!el) return;
  const full = String(text || "");
  if (!full) { el.innerHTML = "…"; return; }
  const words = full.split(/(\s+)/);
  let shown = "";
  for (const w of words) {
    if (!el.isConnected) return;              // modal/view went away
    shown += w;
    el.innerHTML = esc(shown).replace(/\n/g, "<br>");
    // breathe at sentence ends so it reads like speech
    await new Promise((r) => setTimeout(r, /[.!?]["']?\s*$/.test(w) ? 55 : 5));
  }
}

let _ceoSpeaking = false;
let _ceoStopSpeaking = false;
let _ceoConvMode = false;

function splitSentences(text) {
  const clean = String(text || "").replace(/[\[\]]/g, "");
  return clean.split(/(?<=[.!?])\s+/).map((s) => s.trim()).filter(Boolean);
}

async function speakSegments(text, onDone) {
  if (_ceoSpeaking) { if (onDone) onDone(); return; }
  _ceoSpeaking = true; _ceoStopSpeaking = false;
  const status = $("#cStatus");
  const orb = $("#ceoOrb");
  const segs = splitSentences(text).slice(0, 14);   // hard cap for sanity
  if (!segs.length) { _ceoSpeaking = false; if (onDone) onDone(); return; }
  try {
    for (const seg of segs) {
      if (_ceoStopSpeaking) break;
      if (status) status.textContent = "CEO speaking…";
      if (orb) orb.classList.add("active");
      const voice = ($("#ceoVoice") || {}).value || "";
      const buf = await api.audio("/api/voice/speak", { text: seg, voice });
      const blob = new Blob([buf], { type: "audio/mpeg" });
      const url = URL.createObjectURL(blob);
      await new Promise((resolve) => {
        const a = new Audio(url);
        a.onended = () => { try { URL.revokeObjectURL(url); } catch {} resolve(); };
        a.onerror = () => { try { URL.revokeObjectURL(url); } catch {} resolve(); };
        a.play().catch(() => resolve());
      });
      if (_ceoStopSpeaking) break;
      await new Promise((r) => setTimeout(r, 240));  // natural gap between sentences
    }
  } catch { /* speech is best-effort */ }
  _ceoSpeaking = false;
  // the orb stays lit in voice-conversation mode while the mic re-arms;
  // otherwise it goes quiet.
  if (orb && !_ceoConvMode) orb.classList.remove("active");
  if (status && !_ceoStopSpeaking) status.textContent = "";
  if (onDone) onDone();
}

function stopSpeaking() {
  _ceoStopSpeaking = true;
  try {
    // silence whatever segment is mid-play
    document.querySelectorAll("audio").forEach((a) => { try { a.pause(); } catch {} });
  } catch {}
}

let _ceoRec = null;
function toggleCeoMic() {
  const mic = $("#ceoMic");
  const orb = $("#ceoOrb");
  if (_ceoSpeaking) { stopSpeaking(); }        // talking over the CEO = interrupt
  if (_ceoRec) {
    _ceoRec.stop(); _ceoRec = null;
    mic.classList.remove("voice-rec"); mic.textContent = "🎤 Speak";
    if (orb && !_ceoSpeaking) orb.classList.remove("active");
    return;
  }
  if (!navigator.mediaDevices || !(window.SpeechRecognition || window.webkitSpeechRecognition)) {
    toast("Hold-and-speak needs browser SpeechRecognition (Chrome/Edge).", "err"); return;
  }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const rec = new SR();
  _ceoRec = rec;
  rec.lang = "en-US";
  rec.interimResults = false;
  mic.classList.add("voice-rec"); mic.textContent = "⏹ Stop";
  if (orb) orb.classList.add("active");          // listening — the globe is alive
  rec.onresult = (ev) => {
    const txt = ev.results[0][0].transcript;
    mic.classList.remove("voice-rec"); mic.textContent = "🎤 Speak";
    _ceoRec = null;
    ceoSend(txt);
  };
  rec.onerror = (e) => { mic.classList.remove("voice-rec"); mic.textContent = "🎤 Speak"; _ceoRec = null; if (orb && !_ceoSpeaking) orb.classList.remove("active"); toast("Voice error: " + e.error, "err"); };
  rec.onend = () => { mic.classList.remove("voice-rec"); mic.textContent = "🎤 Speak"; _ceoRec = null; if (orb && !_ceoSpeaking) orb.classList.remove("active"); };
  rec.start();
}

function bindCeo() {
  const send = $("#cSend"); if (send) send.addEventListener("click", () => ceoSend());
  const input = $("#cInput");
  if (input) input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ceoSend(); } });
  const mic = $("#ceoMic"); if (mic) mic.addEventListener("click", toggleCeoMic);
  const conv = $("#ceoConv");
  if (conv) conv.addEventListener("click", () => {
    _ceoConvMode = !_ceoConvMode;
    conv.classList.toggle("active", _ceoConvMode);
    toast(_ceoConvMode ? "Voice conversation ON — the mic re-arms after each reply." : "Voice conversation OFF", "info");
  });
  const clear = $("#cClear");
  if (clear) clear.addEventListener("click", async () => {
    try { await api.del("/api/ceo/history"); } catch {}
    ceoState.history = []; render();
  });
  const tp = $("#cTools");
  if (tp) tp.addEventListener("click", () => { const el = $("#cToolPanel"); el.style.display = el.style.display === "none" ? "block" : "none"; });
  const ap = $("#cAudit");
  if (ap) ap.addEventListener("click", async () => {
    const el = $("#cAuditPanel");
    if (el.style.display !== "none") { el.style.display = "none"; return; }
    el.style.display = "block"; el.innerHTML = '<span class="muted">loading…</span>';
    try {
      const rows = await api.get("/api/ceo/audit?limit=60");
      el.innerHTML = rows.length ? rows.slice().reverse().map((a) => {
        const when = new Date((a.ts || 0) * 1000).toLocaleTimeString();
        return `<div style="font-size:12px;padding:2px 0"><span class="muted">${when}</span> <span style="color:${TIER_BADGE[a.tier] || "#8b9bb4"}">●</span> <code>${esc(a.tool)}</code> <span class="muted">${esc(a.outcome)}${a.detail ? " — " + esc(a.detail) : ""}</span></div>`;
      }).join("") : '<span class="muted">No tool calls recorded yet.</span>';
    } catch (e) { el.innerHTML = `<span class="muted">audit unavailable: ${esc(String(e))}</span>`; }
  });
  const cb = $("#cConfirm");
  if (cb) cb.addEventListener("change", () => { ceoState.confirmDestructive = cb.checked; });
}

// ---- Knowledge Graph ------------------------------------------------------
let _kgNetwork = null;
let _kgGraph = null;          // the graph currently rendered
let _kgActiveHl = null;       // active highlight selector ({kind}|{rel}|null)

const KG_KIND_LABELS = {
  project: "Project", task: "Task", leader: "Leader", agent: "Agent",
  worker: "Worker", artifact: "Artifact", memory: "Memory", model: "Model",
  subtask: "Subtask", note: "Note", human: "Human",
};

views.graph = async () => {
  let stats = {};
  try { stats = await api.get("/api/knowledge/stats"); } catch {}
  const kinds = stats.by_kind || {};
  const rels = stats.by_relation || {};
  const legend = Object.entries(KG_KIND_LABELS).map(([k, label]) =>
    `<div class="kg-legend-item"><span class="kg-swatch" style="background:${_vPalette(k).bg}"></span>${label}</div>`).join("");
  const kindRows = Object.entries(kinds).map(([k, v]) =>
    `<button class="kg-stat" data-hl="kind:${esc(k)}"><span>${esc(k)}</span><span class="mono">${v}</span></button>`).join("");
  const relRows = Object.entries(rels).map(([k, v]) =>
    `<button class="kg-stat" data-hl="rel:${esc(k)}"><span>${esc(k)}</span><span class="mono">${v}</span></button>`).join("");
  return `
    <div class="kg-wrap">
      <div class="kg-side">
        <input id="kgSearch" class="input kg-search" placeholder="Search the brain…" />
        <div id="kgSearchResults"></div>
        <div class="section-title" style="margin-top:14px">Legend</div>
        <div class="kg-legend">${legend}</div>
        <div class="section-title" style="margin-top:14px">Brain stats</div>
        ${kindRows || `<div class="muted" style="font-size:12px">No kinds yet.</div>`}
        <div class="section-title" style="margin-top:14px">Relations</div>
        ${relRows || `<div class="muted" style="font-size:12px">No relations yet.</div>`}
        <div class="hint" style="margin-top:10px">Click a stat or relation to highlight it in the graph · click a node to walk its neighbourhood · <button class="btn btn-ghost btn-sm" id="kgClearHl" style="margin-top:4px">✕ Clear highlight</button></div>
      </div>
      <div class="kg-canvas" id="kgCanvas"></div>
    </div>`;
};

function _vPalette(kind) {
  const p = {
    project: "#2152ff", task: "#cb0c9f", leader: "#7928ca", agent: "#7928ca",
    worker: "#82d616", artifact: "#ff0080", memory: "#fbcf33", model: "#8392ab",
    subtask: "#cb0c9f", note: "#17c1e8", human: "#ea0606",
  }[kind];
  return { bg: p || "#8392ab", border: p || "#8392ab" };
}

function renderKgGraph(canvas, g) {
  if (!canvas) return;
  const nodes = (g.nodes || []).filter((n) => n && n.id);
  if (!nodes.length) {
    if (_kgNetwork) { try { _kgNetwork.destroy(); } catch {} _kgNetwork = null; }
    _kgGraph = null; _kgActiveHl = null;
    canvas.innerHTML = `<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;color:var(--text-faint);gap:14px"><div style="font-size:52px">🕸</div><div style="font-size:14px">Nothing in the brain yet.</div></div>`;
    return;
  }
  if (_kgNetwork) { try { _kgNetwork.destroy(); } catch {} _kgNetwork = null; }
  canvas.innerHTML = "";
  _kgGraph = g;
  _kgActiveHl = null;
  const degree = {};
  (g.edges || []).forEach((e) => { if (e.from) degree[e.from] = (degree[e.from] || 0) + 1; if (e.to) degree[e.to] = (degree[e.to] || 0) + 1; });
  const textColor = getComputedStyle(document.documentElement).getPropertyValue("--text").trim() || "#eef1f8";
  const edgeColor = getComputedStyle(document.documentElement).getPropertyValue("--border-hi").trim() || "#3a4a6b";
  const visNodes = new vis.DataSet(nodes.map((n) => {
    const p = _vPalette(n.kind);
    const raw = n.label || n.id || "";
    const short = raw.length > 22 ? raw.slice(0, 22) + "…" : raw;
    const deg = degree[n.id] || 0;
    return { id: n.id, label: short, title: `<b>${esc(raw)}</b><br>type: ${esc(n.kind)} · connections: ${deg}`,
      shape: "dot", size: 13 + Math.min(deg * 4, 28),
      color: { background: p.bg, border: p.border, highlight: { background: p.bg, border: "#fff" } },
      font: { color: textColor, size: 11 },
      shadow: { enabled: true, size: 6, x: 0, y: 2, color: "rgba(0,0,0,0.3)" } };
  }));
  const visEdges = new vis.DataSet((g.edges || []).filter((e) => e.from && e.to).map((e, i) => ({
    id: i, from: e.from, to: e.to, title: e.relation || "",
    // smooth animated-feel: continuous curves; color picked up below
    color: { color: edgeColor, highlight: "#ffffff", opacity: 0.55 },
    smooth: { type: "continuous", roundness: 0.45 },
    arrows: { to: { enabled: true, scaleFactor: 0.6 } },
    width: 1.1, selectionWidth: 2.4, hoverWidth: 1.8,
  })));
  _kgNetwork = new vis.Network(canvas, { nodes: visNodes, edges: visEdges }, {
    nodes: { shape: "dot", font: { color: textColor, size: 11 } },
    edges: { color: { color: edgeColor }, smooth: true },
    interaction: { hover: true, tooltipDelay: 120, hideEdgesOnDrag: false },
    // physics stays ON for a calm, organic drift — the graph feels alive
    // instead of freezing into a static picture after stabilization.
    physics: {
      enabled: true, stabilization: { iterations: 220 },
      barnesHut: { gravitationalConstant: -26000, centralGravity: 0.12,
                   springLength: 130, springConstant: 0.03, damping: 0.12 },
    },
  });
  _kgNetwork.once("stabilizationIterationsDone", () => {
    try { _kgNetwork.fit({ animation: { duration: 600, easingFunction: "easeInOutQuad" } }); } catch {}
  });
  _kgNetwork.on("click", async (params) => {
    if (params.nodes.length) {
      const id = params.nodes[0];
      try {
        const hood = await api.get(`/api/knowledge/node/${encodeURIComponent(id)}?depth=2`);
        if (hood && hood.nodes) renderKgGraph(canvas, hood);
      } catch {}
      return;
    }
    // empty canvas click = clear highlight
    clearKgHighlight();
  });
}

// ---- highlight: emphasize nodes/edges matching a kind or relation ----------
function clearKgHighlight() {
  _kgActiveHl = null;
  if (_kgNetwork && _kgGraph) applyKgHighlight(null);
}

function applyKgHighlight(sel) {
  if (!_kgNetwork || !_kgGraph) return;
  _kgActiveHl = sel || null;
  const g = _kgGraph;
  const nodes = _kgNetwork.body.data.nodes;
  const edges = _kgNetwork.body.data.edges;
  const textColor = getComputedStyle(document.documentElement).getPropertyValue("--text").trim() || "#eef1f8";
  const edgeColor = getComputedStyle(document.documentElement).getPropertyValue("--border-hi").trim() || "#3a4a6b";
  const matchNode = new Set();
  if (sel && sel.kind) {
    (g.nodes || []).forEach((n) => { if (n.kind === sel.kind) matchNode.add(n.id); });
  } else if (sel && sel.rel) {
    (g.edges || []).forEach((e) => {
      if (e.relation === sel.rel) { if (e.from) matchNode.add(e.from); if (e.to) matchNode.add(e.to); }
    });
  }
  const hasSel = Boolean(sel);
  const updates = [];
  (g.nodes || []).forEach((n) => {
    const p = _vPalette(n.kind);
    const on = !hasSel || matchNode.has(n.id);
    updates.push({ id: n.id,
      color: { background: on ? p.bg : "#3a4157", border: on ? p.border : "#3a4157",
               highlight: { background: p.bg, border: "#fff" } },
      font: { color: on ? textColor : "#6a7390", size: 11 },
      size: on ? 13 + Math.min(((g.edges || []).filter((e) => e.from === n.id || e.to === n.id)).length * 4, 28) : 9,
      shadow: { enabled: on, size: on ? 8 : 2, x: 0, y: 2, color: "rgba(0,0,0,0.35)" } });
  });
  nodes.update(updates);
  const eUpdates = [];
  (g.edges || []).filter((e) => e.from && e.to).forEach((e, i) => {
    const on = !hasSel ? true
      : (sel.rel ? e.relation === sel.rel
         : (matchNode.has(e.from) && matchNode.has(e.to)));
    eUpdates.push({ id: i,
      color: { color: on ? edgeColor : "#2b3145", highlight: "#ffffff", opacity: on ? 0.9 : 0.18 },
      width: on ? (sel.rel ? 2.6 : 1.6) : 0.7 });
  });
  edges.update(eUpdates);
}

function highlightKg(sel) {
  if (!_kgGraph) { toast("Nothing in the graph yet to highlight.", "info"); return; }
  applyKgHighlight(sel);
}
function bindGraph() {
  const canvas = $(".kg-canvas");
  if (!canvas) return;
  const doRender = () => {
    api.get("/api/knowledge")
      .then((g) => renderKgGraph(canvas, g))
      .catch((e) => { canvas.innerHTML = `<div class="empty"><div class="big">⚠</div>${esc(e && e.message || String(e))}</div>`; });
  };
  // Delay until the view is laid out (the canvas has its fixed height) so vis
  // draws into real dimensions instead of a 0-height flex box.
  setTimeout(doRender, 80);
  // Brain stats + Relations highlight buttons (delegated: rows are re-rendered)
  canvas.closest(".kg-wrap").addEventListener("click", (e) => {
    const hl = e.target.closest("[data-hl]");
    if (!hl) return;
    const [kind, val] = hl.dataset.hl.split(":");
    highlightKg(kind === "kind" ? { kind: val } : { rel: val });
  });
  const clearBtn = $("#kgClearHl");
  if (clearBtn) clearBtn.addEventListener("click", () => { clearKgHighlight(); if (canvas) doRender(); });
  const search = $("#kgSearch");
  if (search) search.addEventListener("input", async (e) => {
    const q = e.target.value.trim(); const box = $("#kgSearchResults");
    if (!q) { if (box) box.innerHTML = ""; return; }
    try {
      const hits = await api.get(`/api/knowledge/search?q=${encodeURIComponent(q)}`);
      if (box) box.innerHTML = (hits || []).slice(0, 12).map((h) =>
        `<div class="kg-stat" style="cursor:pointer" data-node="${esc(h.id)}"><span>${esc(h.label)}</span><span class="mono">${esc(h.kind)}</span></div>`).join("");
      $$("[data-node]", box).forEach((el) => el.addEventListener("click", async () => {
        const hood = await api.get(`/api/knowledge/node/${encodeURIComponent(el.dataset.node)}?depth=2`);
        if (hood.nodes) renderKgGraph(canvas, hood);
      }));
    } catch { if (box) box.innerHTML = ""; }
  });
}

// ============================================================================
// Router / bindings / boot
// ============================================================================
const titles = { dashboard: "Dashboard", tasks: "Tasks", monitor: "Monitor",
  ceo: "CEO Agent", models: "Models & Providers", projects: "Projects", graph: "Knowledge Graph" };

async function render() {
  const el = $("#view");
  $("#viewTitle").textContent = titles[state.view] || "Looper";
  // show a clear "← Back" affordance on every non-dashboard view
  const back = $("#backBtn");
  if (back) back.classList.toggle("hidden", state.view === "dashboard");
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === state.view));
  destroyCharts();
  try {
    el.innerHTML = '<div class="muted" style="padding:40px">Loading…</div>';
    el.innerHTML = await views[state.view]();
    bindViewEvents();
    setTimeout(() => { if (state.view === "monitor") drawMonitorCharts(); }, 60);
  } catch (e) {
    el.innerHTML = `<div class="empty"><div class="big">⚠</div>${esc(e.message)}</div>`;
  }
}
function nav(view) {
  state.view = view; render();
  // The dashboard is the "clean state" home: clear drilldown filters so a
  // later visit to Tasks shows the full list, not a stale needs_input view.
  if (view === "dashboard") { state.filterStatus = ""; state.filterProject = ""; }
}
if ($("#backBtn")) $("#backBtn").addEventListener("click", () => nav("dashboard"));

// ---- task action bindings (approve/reject/rerun/delete/rework/open/preview/file) —
function bindTaskActions(root = document) {
  $$("[data-open]", root).forEach((b) => b.addEventListener("click", (e) => {
    e.stopPropagation(); showTask(b.dataset.open);
  }));
  $$("[data-approve]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    try { await api.post(`/api/tasks/${b.dataset.approve}/approve`); toast("Approved", "ok"); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-reject]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    const reason = prompt("Reason for reject (optional):", "");
    if (reason === null) return;
    try { await api.post(`/api/tasks/${b.dataset.reject}/reject`, { reason }); toast("Rejected", "info"); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-rerun]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    try { await api.post(`/api/tasks/${b.dataset.rerun}/rerun`); toast("Task re-queued", "ok"); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-delete]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    if (!confirm(`Delete task ${b.dataset.delete}?`)) return;
    try { await api.del(`/api/tasks/${b.dataset.delete}`); toast("Deleted", "info"); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-rework]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    const comments = prompt("What should the leader change?", "");
    if (!comments) return;
    try { await api.post(`/api/tasks/${b.dataset.rework}/rework`, { comments }); toast("Sent back to leader", "ok"); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-cancel]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    if (!confirm(`Cancel task ${b.dataset.cancel}? It will be marked as failed.`)) return;
    try { await api.post(`/api/tasks/${b.dataset.cancel}/cancel`); toast("Task cancelled", "info"); closeModal(); render(); }
    catch (ex) { toast(ex.message, "err"); }
  }));
  $$("[data-preview]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    // Open the preview INSIDE a modal iframe — the real served output, no
    // popup (window.open('/preview/<id>') without the entry file 404'd and
    // popup blockers killed the tab entirely).
    const url = b.dataset.previewUrl || `/preview/${b.dataset.preview}/index.html`;
    const pid = b.dataset.preview;
    openModal(`
      <button class="modal-close" onclick="closeLooperModal()">×</button>
      <h2>Preview — task ${esc(pid.slice(0, 8))} <span class="muted" style="font-size:12px">(live build output)</span></h2>
      <div style="margin-top:12px">
        <iframe src="${esc(url)}" sandbox="allow-scripts allow-forms allow-same-origin"
          style="width:100%;height:58vh;border:1px solid var(--border);border-radius:10px;background:#fff"
          title="Task preview"></iframe>
      </div>`);
  }));
  $$("[data-file]", root).forEach((b) => b.addEventListener("click", async (e) => {
    e.stopPropagation();
    window.open(`/preview/${b.dataset.fileTask}/${encodeURIComponent(b.dataset.file)}`, "_blank");
  }));
  // leader chat in the task modal
  const chatSend = $("#chatSend");
  if (chatSend) chatSend.addEventListener("click", async () => {
    const inp = $("#chatInput"); const msg = (inp.value || "").trim();
    if (!msg) return; inp.value = "";
    const tid = chatSend.dataset.chatTask;
    chatSend.disabled = true;
    const thread = $("#chatThread");
    try {
      thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-user"><div class="chat-role">You</div><div class="chat-content">${esc(msg)}</div></div>`);
      thread.scrollTop = thread.scrollHeight;
      const r = await api.post(`/api/tasks/${tid}/chat`, { message: msg });
      thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-assistant"><div class="chat-role">Leader</div><div class="chat-content">${esc(r.reply).replace(/\n/g, "<br>")}</div></div>`);
    } catch (ex) {
      const friendly = friendlyError(ex, "the model did not respond");
      thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-error">${esc(friendly)}</div>`);
      toast(friendly, "err");
    }
    finally { chatSend.disabled = false; thread.scrollTop = thread.scrollHeight; }
  });
}

function bindViewEvents() {
  bindTaskActions($("#view"));
  $$("[data-nav]").forEach((b) => b.addEventListener("click", () => {
    // Banner shortcuts (needs-input / approval) pre-filter the Tasks view so
    // the jump lands on the tasks that need attention, not the full list.
    if (b.dataset.status) state.filterStatus = b.dataset.status;
    nav(b.dataset.nav);
  }));

  // dashboard tiles: the delegated click is bound ONCE at module init (see
  // bottom) so repeated renders never stack listeners. Range buttons live with
  // the diff view and can be re-bound here safely.
  $$("[data-range]").forEach((b) => b.addEventListener("click", () => { state.range = b.dataset.range; render(); }));
  const cf = $("#cFrom"); if (cf) cf.addEventListener("change", () => state.customFrom = cf.value);
  const ct = $("#cTo"); if (ct) ct.addEventListener("change", () => state.customTo = ct.value);
  const ar = $("#applyRange"); if (ar) ar.addEventListener("click", render);

  // tasks filters
  const fp = $("#fProject"); if (fp) fp.addEventListener("change", () => { state.filterProject = fp.value; render(); });
  const fs = $("#fStatus"); if (fs) fs.addEventListener("change", () => { state.filterStatus = fs.value; render(); });

  // New Task submit (with execution-loop selector)
  const sp = $("#sProject");
  if (sp) {
    const hint = [];
    const upd = () => {
      const p = state.projects.find((x) => x.id === sp.value);
      const lo = $("#sLoop");
      const lh = $("#loopHint");
      if (lo) {
        const sel = state.loops.find((l) => l.id === lo.value);
        if (lh) lh.textContent = sel ? sel.summary : "";
        renderLoopDiagram(lo.value);
        // The Live Pipeline follows the SELECTED loop — immediate update on
        // change, then a 2s poll of tasks actually running that loop.
        startLoopLive(lo.value);
      }
    };
    sp.addEventListener("change", upd);
    const sl = $("#sLoop"); if (sl) sl.addEventListener("change", upd); upd();
  }
  const ss = $("#sSubmit");
  if (ss) ss.addEventListener("click", async () => {
    const project = $("#sProject").value;
    const loop = ($("#sLoop") || {}).value || "linear";
    const description = $("#sDesc").value.trim();
    if (!description) { toast("Description is required", "err"); return; }
    try {
      const t = await api.post("/api/tasks", { project, description, loop });
      const filesInput = $("#sFiles");
      if (filesInput && filesInput.files.length) {
        for (const file of filesInput.files) {
          const fd = new FormData(); fd.append("file", file);
          await fetch(`/api/tasks/${t.id}/attachments`, { method: "POST", body: fd });
        }
        toast(`Queued ${t.id.slice(0, 8)} (${loop}) with ${filesInput.files.length} file(s)`, "ok");
      } else {
        toast(`Queued ${t.id.slice(0, 8)} (${loop})`, "ok");
      }
      render();
    } catch (e) { toast(e.message, "err"); }
  });
  $$("[data-clear-finished]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Delete all finished tasks?")) return;
    try { await api.del("/api/tasks?status=published,failed,blocked"); toast("Cleared", "info"); render(); }
    catch (e) { toast(e.message, "err"); }
  }));

  // projects
  $$("[data-edit-project]").forEach((b) => b.addEventListener("click", () =>
    openProjectEditor(state.projects.find((p) => p.id === b.dataset.editProject))));
  $$("[data-del-project]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Delete project '${b.dataset.delProject}'? Its config file will be removed.`)) return;
    try { await api.del("/api/projects/" + b.dataset.delProject); toast("Project deleted", "info"); state.projects = await api.get("/api/projects"); render(); }
    catch (e) { toast(e.message, "err"); }
  }));
  const addP = $("#addProject"); if (addP) addP.addEventListener("click", () => openProjectEditor(null));

  if (state.view === "models") bindProviders();
  if (state.view === "ceo") bindCeo();
  if (state.view === "graph") bindGraph();
  if (state.view === "monitor") startMonitor(); else stopMonitor();
}

// ---- engine controls ------------------------------------------------------
async function refreshEngine() {
  try {
    const s = await api.get("/api/engine");
    const dot = $("#engineDot");
    // when running: a small rotating round-arrow ⟳ indicates the loop is working
    dot.className = `dot ${s.running ? "dot-on engine-dot-running running" : "dot-off"}`;
    // The Looper logo's inside arrow rotates while the engine runs and
    // stands still when it stops (CSS animation on .brand-mark.running).
    const mark = $(".brand-mark");
    if (mark) mark.classList.toggle("running", !!s.running);
    $("#engineMeta").textContent = s.running
      ? `running · ${s.in_flight} in-flight · up ${fmtAgo(s.started_at)}` : "stopped";
    $("#engineStart").disabled = s.running;
    $("#engineStop").disabled = !s.running;
    // sidebar SYSTEM STATUS card — same live state, always visible
    const sd = $("#sideEngineDot");
    if (sd) sd.className = `dot ${s.running ? "dot-on" : "dot-off"}`;
    const st = $("#sideEngineState");
    if (st) { st.textContent = s.running ? "running" : "stopped"; st.className = `side-status-state ${s.running ? "on" : "off"}`; }
  } catch {}
  try {
    const ov = await api.get("/api/overview");
    const g = ov.grouped || {};
    const box = $("#sideStats");
    if (box) box.innerHTML =
      `<span>${g.in_flight || 0} in flight</span>` +
      `<span>${g.waiting || 0} waiting</span>` +
      `<span>${g.published || 0} published</span>`;
  } catch {}
}
$("#engineStart").addEventListener("click", async () => {
  try { await api.post("/api/engine/start"); toast("Engine started", "ok"); refreshEngine(); } catch (e) { toast(e.message, "err"); }
});
$("#engineStop").addEventListener("click", async () => {
  try { await api.post("/api/engine/stop"); toast("Engine stopped", "info"); refreshEngine(); } catch (e) { toast(e.message, "err"); }
});
// click the Looper brand/logo to get home (any view -> dashboard)
document.addEventListener("click", (e) => {
  const brand = e.target.closest(".brand");
  if (brand && state.view !== "dashboard") nav("dashboard");
});
// Dashboard stat tiles -> drilldown popup. Bound ONCE here (not in every
// bindViewEvents) so rapid live-refresh / WS re-renders never accumulate
// duplicate listeners; delegation also survives #view innerHTML replacement.
document.addEventListener("click", (e) => {
  const tile = e.target.closest("[data-tile]");
  if (tile) drilldown(tile.dataset.tile);
});
$("#themeToggle").addEventListener("click", toggleTheme);
$("#authTokenBtn").addEventListener("click", () => {
  const current = getAuthToken();
  const next = prompt("Access token (only needed if the server was started with WEB_AUTH_TOKEN). Leave blank to clear. Stored in this browser only.", current);
  if (next === null) return;
  setAuthToken(next.trim());
  toast(next.trim() ? "Access token saved" : "Access token cleared", "info");
  location.reload();
});
$("#refreshBtn").addEventListener("click", render);
$$(".nav-item").forEach((b) => b.addEventListener("click", () => nav(b.dataset.view)));

// ---- websocket ------------------------------------------------------------
let wsOpenAt = 0; // epoch-ms when the current WS connection opened
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const t = getAuthToken();
  const qs = t ? `?token=${encodeURIComponent(t)}` : "";
  const ws = new WebSocket(`${proto}://${location.host}/api/ws${qs}`);
  ws.onopen = () => { wsOpenAt = Date.now(); $("#wsStatus").className = "ws-status ws-up"; };
  ws.onclose = () => { $("wsStatus").className = "ws-status ws-down"; setTimeout(connectWS, 3000); };
  ws.onmessage = (ev) => {
    let r; try { r = JSON.parse(ev.data); } catch { return; }
    if (r.event === "keepalive") return;
    if (r.event === "task.status") {
      // The server backfills the last 50 bus records on connect, so every
      // (re)connect replays stale task.status events. Re-rendering on those
      // wipes the current view (forms reset, mid-interaction clicks are lost).
      // Ignore statuses arriving inside the backfill window — the initial
      // render already fetched fresh state.
      if (Date.now() - wsOpenAt < 2000) return;
      // Never yank the keyboard out from under someone typing in the New
      // Task form; the next status event refreshes once they move on.
      if (document.activeElement && document.activeElement.closest("#view .form")) return;
      if (state.view === "monitor") monitorRefresh();
      if (state.view === "dashboard" || state.view === "tasks") debouncedRender();
    }
  };
}
let renderTimer = null;
function debouncedRender() { clearTimeout(renderTimer); renderTimer = setTimeout(render, 700); }

// ---- boot -----------------------------------------------------------------
async function initAuth() {
  try {
    const me = await api.get("/api/auth/me");
    const row = $("#userRow");
    if (row && me && me.authenticated) {
      $("#userName").textContent = me.username || "admin";
      row.classList.remove("hidden");
    }
  } catch { /* not signed in — the server bounces us to /login anyway */ }
  const out = $("#signOut");
  if (out) out.addEventListener("click", async () => {
    try { await api.post("/api/auth/logout"); } catch {}
    window.location.href = "/login";
  });
}

(async function boot() {
  applyTheme(localStorage.getItem("looper-theme") || "dark");
  initAuth();
  try { state.projects = await api.get("/api/projects"); } catch { state.projects = []; }
  try { state.models = await api.get("/api/models"); } catch { state.models = []; }
  try { state.loops = await api.get("/api/loops"); } catch { state.loops = []; }
  render();
  refreshEngine();
  connectWS();
  setInterval(refreshEngine, 5000);
})();


