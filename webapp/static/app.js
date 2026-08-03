// ============================================================================
// Looper Web Console — SPA controller (vanilla ES modules, no build step)
// Features: dark/light theme, clickable dashboard tiles + drilldown, date-range
// filtering, task delete/rerun, project editor (rename/approval/models) + add,
// per-project memory editor, live WebSocket feed.
// ============================================================================

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// Access token — only relevant when the server was started with
// WEB_AUTH_TOKEN set (unset by default: no auth, nothing to configure here).
// Stored in this browser's localStorage only; never sent anywhere but this
// same-origin API.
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
};
async function err(r) {
  if (r.status === 401) {
    return new Error(
      "Unauthorized — this server requires an access token. Click 🔑 Access " +
      "token in the sidebar and enter it.");
  }
  let d = ""; try { d = (await r.json()).detail; } catch { d = r.statusText; }
  return new Error(typeof d === "string" ? d : JSON.stringify(d) || `HTTP ${r.status}`);
}

function toast(msg, kind = "info") {
  const t = document.createElement("div");
  t.className = `toast ${kind}`; t.textContent = msg;
  $("#toasts").appendChild(t);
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
  view: "dashboard", projects: [], models: [], feed: [],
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
let taskModalTimer = null;   // live-refresh interval for the task modal (item 3)
function openModal(html) { $("#modalBox").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() {
  clearInterval(taskModalTimer); taskModalTimer = null;
  $("#modal").classList.add("hidden");
}
window.closeLooperModal = closeModal;
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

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
  const tilesHtml = tiles.map(([key, label, num, ic]) => `
    <div class="card stat" data-tile="${key}">
      <div class="stat-num">${num}</div>
      <div class="stat-label">${label}</div>
      <div class="stat-accent">${ic}</div>
      <div class="stat-hint">click to view</div>
    </div>`).join("");

  const eng = ov.engine;
  const approvals = (await api.get("/api/tasks?status=awaiting_approval")).length;
  const blocked = await api.get("/api/tasks?status=needs_input");
  const niCount = blocked.length;
  const niList = niCount ? blocked.map((t) =>
    `<li><code>${esc(t.display_id || t.id)}</code> — ${esc((t.question || "").slice(0, 80))}</li>`
  ).join("") : "";
  const niBanner = niCount ? `
    <div class="card" style="border-color:rgba(233,69,96,0.45);margin-bottom:18px">
      <div class="flex between wrap">
        <div><strong>⚠ ${niCount} task(s) need your input</strong></div>
        <button class="btn btn-sm" data-nav="tasks">Open tasks</button>
      </div>
      <ul class="clean" style="margin-top:8px">${niList}</ul>
      <div class="muted" style="font-size:12px;margin-top:6px">
        A leader is blocked waiting on you. Reply in the task's Leader chat to resume it.
      </div>
    </div>` : "";
  const banner = approvals ? `
    <div class="card" style="border-color:rgba(255,180,84,0.4);margin-bottom:18px">
      <div class="flex between wrap">
        <div><strong>✋ ${approvals} task(s) awaiting your approval</strong></div>
        <button class="btn btn-primary btn-sm" data-nav="tasks">Review</button>
      </div>
    </div>` : "";

  return `
    ${niBanner}
    ${banner}
    <div class="toolbar">
      <span class="muted" style="font-size:12px">Range:</span>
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
    <div class="card" style="margin-top:18px">
      <div class="flex between">
        <strong>Engine</strong>
        ${eng.running ? '<span class="badge s-published">running</span>' : '<span class="badge s-pending">stopped</span>'}
      </div>
      <div class="kv" style="margin-top:12px">
        <dt>Uptime</dt><dd class="mono">${eng.running ? fmtAgo(eng.started_at) : "—"}</dd>
        <dt>Heartbeat</dt><dd class="mono">${eng.heartbeat_s}s</dd>
        <dt>Max concurrent</dt><dd class="mono">${eng.max_tasks}</dd>
        <dt>Gateway</dt><dd class="mono">${esc(eng.gateway)}</dd>
        <dt>Projects</dt><dd class="mono">${ov.projects}</dd>
      </div>
    </div>`;
};

const TILE_LABELS = {
  total: "All tasks", published: "Published tasks", waiting: "Waiting tasks",
  in_flight: "In-flight tasks", failed: "Failed / blocked tasks",
};
async function drilldown(tile) {
  const q = rangeQuery();
  const ov = await api.get("/api/overview" + (q ? "?" + q : ""));
  const ids = new Set((ov.group_ids || {})[tile] || []);
  const all = await api.get("/api/tasks?limit=500");
  const rows = all.filter((t) => ids.has(t.id));
  const body = rows.length ? rows.map(taskRowFull).join("") :
    `<tr><td colspan="6" class="muted">No tasks in this group for the selected range.</td></tr>`;
  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>${TILE_LABELS[tile] || tile} <span class="muted" style="font-size:13px">(${rows.length})</span></h2>
    <div style="margin-top:14px"><table class="table">
      <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Progress</th><th>Activity</th><th></th><th></th></tr></thead>
      <tbody>${body}</tbody></table></div>`);
  bindTaskActions($("#modalBox"));
}

// ---- task rows ------------------------------------------------------------
function taskRow(t) {
  const act = (t.activity && t.status !== "published" && t.status !== "failed" && t.status !== "blocked")
    ? `<div class="activity">${esc(t.activity)}</div>` : "";
  return `<tr class="row-click" data-open="${t.id}">
    <td><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 60)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td style="width:120px"><div class="progress"><i style="width:${t.progress}%"></i></div></td>
    <td style="max-width:260px">${act}</td>
    <td>${t.awaiting_approval ? `<button class="btn btn-ok btn-sm" data-approve="${t.id}">Approve</button>` : ""}</td>
  </tr>`;
}
function taskRowFull(t) {
  const actions = [];
  if (t.awaiting_approval) actions.push(`<button class="btn btn-ok btn-sm" data-approve="${t.id}">${t.plan_gate ? "Approve plan" : "Approve"}</button>`);
  if (t.can_rerun) actions.push(`<button class="btn btn-sm" data-rerun="${t.id}">↻ Run again</button>`);
  const del = t.can_delete ? `<button class="btn btn-danger btn-sm" data-delete="${t.id}">🗑</button>` : "";
  const act = (t.activity && t.status !== "published" && t.status !== "failed" && t.status !== "blocked")
    ? `<div class="activity">${esc(t.activity)}</div>` : "";
  return `<tr>
    <td class="row-click" data-open="${t.id}"><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 55)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td style="width:110px"><div class="progress"><i style="width:${t.progress}%"></i></div></td>
    <td style="max-width:260px">${act}</td>
    <td>${actions.join(" ")}</td>
    <td>${del}</td>
  </tr>`;
}

views.tasks = async () => {
  const params = new URLSearchParams({ limit: "500" });
  if (state.filterProject) params.set("project", state.filterProject);
  if (state.filterStatus) params.set("status", state.filterStatus);
  const tasks = await api.get("/api/tasks?" + params.toString());
  const projOpts = ['<option value="">All projects</option>',
    ...state.projects.map((p) => `<option value="${p.id}" ${state.filterProject === p.id ? "selected" : ""}>${esc(p.name)}</option>`)].join("");
  const statuses = ["", "pending", "planning", "working", "verifying", "securing",
    "reviewing", "awaiting_approval", "approved", "published", "failed", "blocked"];
  const statOpts = statuses.map((s) => `<option value="${s}" ${state.filterStatus === s ? "selected" : ""}>${s || "All statuses"}</option>`).join("");
  const rows = tasks.length ? tasks.map(taskRowFull).join("") :
    `<tr><td colspan="6" class="muted">No matching tasks.</td></tr>`;
  return `
    <div class="toolbar">
      <select class="select" id="fProject" style="max-width:200px">${projOpts}</select>
      <select class="select" id="fStatus" style="max-width:200px">${statOpts}</select>
      <div class="spacer"></div>
      <button class="btn btn-ghost btn-sm" data-clear-finished>🧹 Clear finished</button>
      <button class="btn btn-primary btn-sm" data-nav="submit">＋ New Task</button>
    </div>
    <div class="card"><table class="table">
      <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Progress</th><th>Activity</th><th>Actions</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
};

views.submit = async () => {
  const opts = state.projects.map((p) => {
    const tgt = p.repository ? `repo: ${p.repository.url}` : "greenfield";
    return `<option value="${p.id}">${esc(p.name)} — ${esc(p.leader)} (${esc(tgt)})</option>`;
  }).join("");
  return `
    <div class="form card">
      <div class="field">
        <label>Project</label>
        <select class="select" id="sProject">${opts}</select>
        <div class="hint" id="projHint"></div>
      </div>
      <div class="field">
        <label>Task description</label>
        <textarea class="textarea" id="sDesc" placeholder="e.g. Build a CLI calculator with add/subtract and a pytest suite"></textarea>
      </div>
      <div class="field">
        <label>Attach files (optional — reference material for the leader)</label>
        <input type="file" id="sFiles" multiple class="input" />
        <div class="hint">Attached files are shown to the leader as context. They are never executed or published.</div>
      </div>
      <div class="flex">
        <button class="btn btn-primary" id="sSubmit">Queue task</button>
        <span class="muted">The engine picks it up on the next heartbeat.</span>
      </div>
    </div>`;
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
      <div class="flex between">
        <strong>${esc(p.name)}</strong>
        <span class="tag ${p.repository ? "repo-tag" : ""}">${p.repository ? "repo" : "greenfield"}</span>
      </div>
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
        <button class="btn btn-sm" data-nav-submit="${p.id}">Submit task →</button>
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
      <div class="field"><label>Name</label>
        <input class="input" id="pName" value="${esc(p.name)}"></div>
      <div class="field"><label>Leader model</label>
        <select class="select" id="pLeader">${modelOptions(p.leader)}</select></div>
      <div class="field"><label>Worker model</label>
        <select class="select" id="pWorker">${modelOptions(p.worker)}</select></div>
      <div class="field"><label>Approval method</label>
        <div class="chips" id="pApproval">
          ${APPROVAL_MODES.map(([v, lbl, desc]) =>
            `<button class="chip ${v === mode ? "active" : ""}" data-mode="${v}" title="${esc(desc)}">${lbl}</button>`).join("")}
        </div>
        <div class="hint" id="approvalHint">${esc(APPROVAL_MODES.find((m) => m[0] === mode)[2])}</div>
      </div>
      <div class="field"><label>Worker concurrency</label>
        <input class="input" id="pConc" type="number" min="1" max="16" value="${p.worker_concurrency}"></div>
      <div class="field"><label>Verify commands (one per line)</label>
        <textarea class="textarea" id="pVerify" style="min-height:80px">${esc((p.verify || []).join("\n"))}</textarea></div>
      <div class="flex">
        <button class="btn btn-primary" id="pSave" data-id="${esc(p.id)}" data-new="${isNew}">${isNew ? "Create project" : "Save changes"}</button>
      </div>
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

views.models = async () => {
  const models = state.models;
  const rows = models.map((m) => `
    <tr>
      <td><span class="tag">${esc(m.alias)}</span></td>
      <td class="mono">${esc(m.model)}</td>
      <td class="mono">${esc(m.api_base) || "—"}</td>
      <td>${m.key_env ? (m.key_set
        ? `<span class="badge s-published">${esc(m.key_env)} ✓</span>`
        : `<span class="badge s-failed">${esc(m.key_env)} ✕</span>`) : '<span class="muted">local</span>'}</td>
      <td class="mono muted">${m.fallbacks.map(esc).join(" → ") || "—"}</td>
    </tr>`).join("");
  return `
    <div class="hint" style="margin-bottom:14px">Model registry from <span class="mono">config/litellm.yaml</span>. Assign these to a project's leader/worker in the Projects tab. Key values are never shown.</div>
    <div class="card"><table class="table">
      <thead><tr><th>Alias</th><th>Model</th><th>API base</th><th>Key</th><th>Fallback chain</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="muted">No models configured.</td></tr>'}</tbody>
    </table></div>`;
};

views.memory = async () => {
  const opts = state.projects.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  const pid = state.memoryProject || (state.projects[0] && state.projects[0].id);
  let mem = "";
  if (pid) { try { mem = (await api.get(`/api/memory/${pid}`)).memory; } catch { mem = ""; } }
  return `
    <div class="toolbar">
      <select class="select" id="mProject" style="max-width:240px">${opts}</select>
      <div class="spacer"></div>
      <button class="btn btn-ok btn-sm" id="mSave">Save memory</button>
    </div>
    <div class="card">
      <div class="hint" style="margin-bottom:10px">Each project keeps its own memory spine — the leader reads this at PLAN time and the loop appends outcomes here. Edit it directly to steer future planning.</div>
      <textarea class="textarea" id="mText" style="min-height:360px">${esc(mem)}</textarea>
    </div>`;
};

views.traces = async () => `
  <div class="toolbar between">
    <div class="flex"><strong>Live event feed</strong> <span class="muted">streamed over WebSocket</span></div>
    <button class="btn btn-ghost btn-sm" id="clearFeed">Clear</button>
  </div>
  <div class="card"><div class="feed" id="feed">${renderFeed()}</div></div>`;

function renderFeed() {
  if (!state.feed.length) return '<div class="muted" style="padding:20px">Waiting for events… start the engine and submit a task.</div>';
  return state.feed.slice(-300).reverse().map((r) => {
    const t = new Date((r.ts || 0) * 1000).toLocaleTimeString();
    const f = Object.entries(r.fields || {}).map(([k, v]) => `${k}=${v}`).join(" ");
    return `<div class="feed-line"><span class="feed-t">${t}</span><span class="feed-e">${esc(r.event)}</span><span class="feed-f">${esc(f)}</span></div>`;
  }).join("");
}

// ---- live agent monitor (item 4, fourth sitting) ---------------------------
// Cross-project view of every in-flight task. Polls the list endpoint every
// 2 s and diffs the DOM in place (cards are keyed by task id) so nothing
// flickers. Per-card live data (thinking/commands) is fetched once per card
// render — typically 0-2 in-flight tasks, so this stays cheap.
const MONITOR_STATUSES = "checkout,planning,working,verifying,securing,reviewing,publishing";
const monitorCache = new Map();   // task id -> last rendered card html
let monitorTimer = null;

views.monitor = async () => `
  <div class="hint" style="margin-bottom:12px">
    Every in-flight task across all projects — auto-refreshes every 2 s.
  </div>
  <div class="monitor-grid" id="monitorGrid"></div>`;

async function monitorCardHtml(t) {
  let live = null;
  try { live = await api.get(`/api/tasks/${t.id}/live`); } catch { /* best effort */ }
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
      <span class="mon-agent">agent: <code>${esc(t.agent || "?")}</code></span>
    </div>
    <div class="mon-activity">${esc(t.activity || "")}</div>
    ${think}
    ${cmds}`;
}

async function monitorRefresh() {
  const grid = $("#monitorGrid");
  if (!grid) return;
  let tasks = [];
  try { tasks = await api.get(`/api/tasks?status=${MONITOR_STATUSES}`); }
  catch { return; }
  if (!tasks.length) {
    monitorCache.clear();
    if (!grid.querySelector(".mon-empty")) {
      grid.innerHTML = `<div class="empty mon-empty" style="grid-column:1/-1"><div class="big">⚡</div>No agents running.</div>`;
    }
    return;
  }
  const seen = new Set();
  const emptyEl = grid.querySelector(".mon-empty");
  if (emptyEl) emptyEl.remove();   // clear the empty state once tasks appear
  for (const t of tasks) {
    seen.add(t.id);
    const html = await monitorCardHtml(t);
    if (monitorCache.get(t.id) === html) continue;   // unchanged — leave the DOM alone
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
async function showTask(id) {
  const t = await api.get(`/api/tasks/${id}`);
  let outputsHtml = "";
  try {
    const o = await api.get(`/api/tasks/${id}/outputs`);
    if (o.exists && o.files.length) {
      outputsHtml = `<div class="section-title">Published files</div>` +
        o.files.map((f) => `<div class="flex between" style="padding:4px 0">
          <span class="mono">${esc(f.path)}</span>
          <button class="btn btn-sm btn-ghost" data-file="${esc(f.path)}" data-file-task="${id}">view</button></div>`).join("");
    }
  } catch { /* none */ }
  let attachHtml = "";
  try {
    const a = await api.get(`/api/tasks/${id}/attachments`);
    if (a.files && a.files.length) {
      attachHtml = `<div class="section-title">Attached files</div>` +
        a.files.map((f) => `<div class="flex between" style="padding:4px 0">
          <span class="mono">${esc(f.filename)}</span>
          <span class="muted">${f.bytes} bytes</span></div>`).join("");
    }
  } catch { /* none */ }
  let summaryHtml = "";
  try {
    const s = await api.get(`/api/tasks/${id}/summary`);
    if (s && s.markdown) {
      summaryHtml = `<div class="section-title">Leader session summary <span class="muted" style="font-size:11px">(live)</span></div>
        <pre class="block" style="max-height:34vh; white-space:pre-wrap">${esc(s.markdown)}</pre>`;
    }
  } catch { /* no summary yet */ }
  let chatHistory = [];
  try { chatHistory = await api.get(`/api/tasks/${id}/chat`); } catch { /* none yet */ }

  // Live pipeline state (item 3) and preview availability (item 2).
  let live = null, preview = null;
  try { live = await api.get(`/api/tasks/${t.id}/live`); } catch { /* best effort */ }
  try { preview = await api.get(`/api/tasks/${t.id}/preview`); } catch { /* none */ }

  const acts = [];
  if (t.awaiting_approval) {
    acts.push(`<button class="btn btn-ok" data-approve="${t.id}">✓ ${t.plan_gate ? "Approve plan" : "Approve & publish"}</button>`);
    acts.push(`<button class="btn btn-danger" data-reject="${t.id}">✕ Reject</button>`);
  }
  // Rework is available wherever the task is at rest (item 1).
  if (t.can_rework) acts.push(`<button class="btn btn-warn" data-rework="${t.id}">✎ Rework</button>`);
  if (preview && preview.previewable) {
    acts.push(`<button class="btn btn-primary" data-preview="${t.id}">▶ Launch preview</button>`);
  }
  if (t.can_rerun) acts.push(`<button class="btn" data-rerun="${t.id}">↻ Run again</button>`);
  if (t.can_delete) acts.push(`<button class="btn btn-danger" data-delete="${t.id}">🗑 Delete</button>`);

  const liveHtml = live ? renderLive(live) : "";
  const needsInputHtml = t.needs_input ? `
    <div class="banner banner-warn">
      <strong>⚠ The leader needs your input</strong>
      <div style="margin-top:6px; white-space:pre-wrap">${esc(t.question || "")}</div>
      <div class="muted" style="margin-top:6px; font-size:12px">
        Answer in the leader chat below — the task resumes automatically from where it stopped.
      </div>
    </div>` : "";
  const approvalHtml = t.awaiting_approval
    ? await renderApprovalBrief(t.id, (preview && preview.previewable) ? preview.url : "")
    : "";
  const previewHtml = (preview && !preview.previewable && preview.reason) ? `
    <div class="muted" style="font-size:12px; margin-top:6px">▶ Preview unavailable — ${esc(preview.reason)}</div>` : "";

  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>Task ${esc(t.display_id || t.id)}</h2>
    <div class="muted" style="white-space:pre-wrap">${esc(t.description)}</div>
    ${needsInputHtml}
    ${approvalHtml}
    <div class="kv" style="margin-top:16px">
      <dt>Task ID</dt><dd class="mono">${esc(t.display_id || t.id)}</dd>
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
    <div class="muted" style="font-size:12px; margin-bottom:6px">
      Available for the whole life of this task — it is only removed when the
      task is deleted. If the leader is waiting on you, your reply resumes the work.
    </div>
    <div id="chatThread" class="chat-thread">${renderChatThread(chatHistory)}</div>
    <div class="flex" style="gap:8px; margin-top:8px; align-items:flex-end">
      <div style="flex:1; display:flex; flex-direction:column; min-width:200px">
        <textarea id="chatInput" class="textarea" style="resize:both; min-height:120px; width:100%"
          placeholder="e.g. Why did this fail? What should I change before rerunning?"></textarea>
      </div>
      <button class="btn btn-primary btn-sm" id="chatSend" data-chat-task="${t.id}">Ask</button>
    </div>`);
  bindTaskActions($("#modalBox"));
  const thread = $("#chatThread");
  if (thread) thread.scrollTop = thread.scrollHeight;
  setTimeout(_initMindMap, 0);

  // Item 3 — live-refresh the modal while the task is in flight. Only the
  // live-state section (flow / agent / thinking / commands) plus the status
  // badge and progress bar are updated in place — never a full redraw.
  clearInterval(taskModalTimer); taskModalTimer = null;
  const TERMINAL = ["published", "failed", "blocked"];
  if (!TERMINAL.includes(t.status)) {
    taskModalTimer = setInterval(async () => {
      try {
        const t2 = await api.get(`/api/tasks/${id}`);
        if (TERMINAL.includes(t2.status)) { clearInterval(taskModalTimer); taskModalTimer = null; }
        let live2 = null;
        try { live2 = await api.get(`/api/tasks/${id}/live`); } catch { /* best effort */ }
        const box = $("#taskLiveBox");
        if (box) { box.innerHTML = live2 ? renderLive(live2) : ""; setTimeout(_initMindMap, 0); }
        const badge = $("#taskModalStatus");
        if (badge) badge.innerHTML = fmtStatus(t2.status);
        const bar = $("#taskModalProgress");
        if (bar) bar.innerHTML = `<i style="width:${t2.progress}%"></i>`;
      } catch { /* modal may be gone */ }
    }, 2000);
  }
}

// ---- live task view (item 3) ----------------------------------------------
// Renders the pipeline flow, who is working, what they're thinking, the
// commands run, and a mind map of leader -> subtasks/workers -> artifacts.
function renderLive(live) {
  const flow = (live.flow || []).map((s) => `
    <div class="flow-step flow-${s.state}" title="${esc(s.agent)}">
      <div class="flow-dot"></div>
      <div class="flow-label">${esc(s.label)}</div>
    </div>`).join(`<div class="flow-arrow">→</div>`);

  const agentLine = live.current_agent ? `
    <div class="live-now">
      <span class="pulse"></span>
      <strong>${esc(live.current_label || live.current_stage || "")}</strong>
      <span class="muted">— agent: <code>${esc(live.current_agent)}</code></span>
    </div>` : "";

  const thinking = live.thinking ? `
    <div class="section-title">What the agent is thinking</div>
    <pre class="block think" style="max-height:20vh; white-space:pre-wrap">${esc(live.thinking)}</pre>` : "";

  const cmds = (live.commands || []).length ? `
    <div class="section-title">Commands executed (${live.commands.length})</div>
    <pre class="block" style="max-height:24vh">${live.commands.map((c) =>
      `${c.exit_code === 0 || c.exit_code == null ? "✓" : "✗"} ${esc(String(c.command || c.event || ""))}`
    ).join("\n")}</pre>` : "";

  const subs = (live.subtasks || []).length ? `
    <div class="section-title">Subtasks delegated to workers</div>
    <ul class="clean">${live.subtasks.map((s) =>
      `<li><code>${esc(s.id)}</code> ${esc(s.title)}</li>`).join("")}</ul>` : "";

  return `
    <div class="section-title">Live pipeline</div>
    ${agentLine}
    <div class="flow">${flow}</div>
    ${thinking}
    ${subs}
    ${cmds}
    <div class="section-title">Mind map</div>
    <div class="muted" style="font-size:12px; margin-bottom:6px">
      Leader → subtasks → workers → gates → artifacts. Highlighted nodes are active now.
    </div>
    ${renderMindMap(live.mind_map, live.leader_model, live.worker_model)}`;
}

// ---- vis.js graph helpers ---------------------------------------------------
// Graphify-style physics-based graphs for both the task mind map and the
// knowledge graph. vis-network.min.js is loaded globally before this module.

const VIS_NODE_PALETTE = {
  task:     { bg: "#c94f7c", border: "#a03060", icon: "🎯" },
  subtask:  { bg: "#c94f7c", border: "#a03060", icon: "🎯" },
  human:    { bg: "#c94f7c", border: "#a03060", icon: "🎯" },
  leader:   { bg: "#7c5cff", border: "#5a3adf", icon: "🧠" },
  agent:    { bg: "#7c5cff", border: "#5a3adf", icon: "🧠" },
  worker:   { bg: "#2f9e6e", border: "#1d7e4e", icon: "🔧" },
  artifact: { bg: "#e0803a", border: "#c06020", icon: "📄" },
  project:  { bg: "#3a7fe0", border: "#1a5fc0", icon: "📁" },
  memory:   { bg: "#c9a94f", border: "#a98930", icon: "💾" },
  model:    { bg: "#606878", border: "#404858", icon: "⚙️" },
  note:     { bg: "#4a8f6f", border: "#2a6f4f", icon: "📝" },
};
function _vPalette(kind) {
  return VIS_NODE_PALETTE[kind] || { bg: "#555b6e", border: "#3a3f4e", icon: "⬡" };
}

function _visBaseOptions(physics) {
  return {
    nodes: {
      shape: "box",
      shapeProperties: { borderRadius: 9 },
      font: { color: "#f0f0f0", size: 12, face: "system-ui,-apple-system,sans-serif" },
      borderWidth: 1.5,
      shadow: { enabled: true, size: 8, x: 0, y: 3, color: "rgba(0,0,0,0.55)" },
      margin: { top: 7, right: 11, bottom: 7, left: 11 },
    },
    edges: {
      arrows: { to: { enabled: true, scaleFactor: 0.55 } },
      smooth: { type: "cubicBezier", forceDirection: "none", roundness: 0.45 },
      color: { color: "#3a3f58", highlight: "#7a8acc", hover: "#5a6aaa" },
      width: 1.4,
    },
    physics: physics ? {
      enabled: true,
      solver: "forceAtlas2Based",
      forceAtlas2Based: {
        gravitationalConstant: -52,
        centralGravity: 0.01,
        springLength: 120,
        springConstant: 0.09,
        damping: 0.42,
        avoidOverlap: 0.95,
      },
      stabilization: { iterations: 200, fit: true },
    } : { enabled: false },
    interaction: {
      hover: true, tooltipDelay: 120,
      hideEdgesOnDrag: true, dragNodes: true,
      zoomView: true, navigationButtons: false,
    },
  };
}

// ---- Task mind map (vis.js) -------------------------------------------------
let _mmNetwork = null;

function renderMindMap(map) {
  if (!map || !(map.nodes || []).length) return "";
  const cid = "mm-vis-" + Date.now();
  window._mmPending = { cid, map };
  return `<div id="${cid}" style="height:390px;background:#080b12;border:1px solid #252a3e;border-radius:10px;margin-top:6px"></div>`;
}

function _initMindMap() {
  if (!window._mmPending || !window.vis) return;
  const { cid, map } = window._mmPending;
  window._mmPending = null;
  const container = document.getElementById(cid);
  if (!container) return;
  if (_mmNetwork) { try { _mmNetwork.destroy(); } catch {} _mmNetwork = null; }

  const visNodes = new vis.DataSet((map.nodes || []).map((n) => {
    const p = _vPalette(n.kind);
    const raw = (n.label || n.id || "").split("\n")[0];
    const label = p.icon + " " + (raw.length > 20 ? raw.slice(0, 20) + "…" : raw);
    const base = {
      id: n.id, label,
      title: raw,
      color: { background: p.bg, border: p.border,
               highlight: { background: p.bg, border: "#fff" },
               hover:      { background: p.bg, border: "#aaa" } },
    };
    if (n.active) {
      base.borderWidth = 3;
      base.color.border = "#ffffff";
      base.shadow = { enabled: true, size: 18, x: 0, y: 0, color: p.bg + "aa" };
    }
    return base;
  }));

  const visEdges = new vis.DataSet((map.edges || []).map((e, i) => ({
    id: i, from: e.from, to: e.to,
  })));

  const opts = _visBaseOptions(true);
  opts.physics.forceAtlas2Based.springLength = 90;
  opts.physics.forceAtlas2Based.gravitationalConstant = -42;

  _mmNetwork = new vis.Network(container, { nodes: visNodes, edges: visEdges }, opts);
  _mmNetwork.once("stabilizationIterationsDone", () =>
    _mmNetwork.setOptions({ physics: { enabled: false } }));
}

// ---- approval brief (item 1) ----------------------------------------------
// The user's complaint: "approve?" with no explanation. This spells out what
// is being approved, what is done, what is missing, and what went wrong.
// Item 2 (fourth sitting): when a preview URL is available it is embedded
// inline at the top of the brief, so the user sees the output BEFORE deciding.
async function renderApprovalBrief(id, previewUrl = "") {
  let b;
  try { b = await api.get(`/api/tasks/${id}/approval-brief`); }
  catch { return ""; }
  const list = (arr, empty) => (arr && arr.length)
    ? `<ul class="clean">${arr.map((x) => `<li>${esc(String(x))}</li>`).join("")}</ul>`
    : `<div class="muted">${esc(empty)}</div>`;
  return `
    <div class="banner banner-approve">
      <strong>✋ Your approval is required</strong>
      ${previewUrl ? `
        <div class="section-title" style="margin-top:10px">Live preview of the output</div>
        <iframe src="${previewUrl}" class="approval-preview" sandbox="allow-scripts allow-forms"></iframe>` : ""}
      <div style="margin-top:6px">${esc(b.what_you_are_approving || "")}</div>
      <div class="grid2" style="margin-top:10px">
        <div>
          <div class="section-title">Planned steps</div>
          ${list(b.plan_steps, "No recorded plan steps.")}
          <div class="section-title">Completed</div>
          ${list((b.completed || []).slice(-12), "No activity recorded yet.")}
        </div>
        <div>
          <div class="section-title">Gates</div>
          <div class="mono" style="font-size:12px">
            verification: ${esc(b.gates?.verification || "?")}<br>
            security: ${esc(b.gates?.security || "?")}
          </div>
          <div class="section-title">Issues / corrections</div>
          ${list(b.issues, "None reported.")}
          <div class="section-title">Still outstanding</div>
          ${list(b.outstanding, "Nothing outstanding.")}
          <div class="section-title">Files produced</div>
          <div class="mono" style="font-size:12px">${b.file_count || 0} file(s)</div>
        </div>
      </div>
      <div class="muted" style="margin-top:8px; font-size:12px">
        Approve to continue, or <strong>Rework</strong> to send it back to the
        leader with your comments.
      </div>
    </div>`;
}

// ---- rework (item 1) -------------------------------------------------------
// Unlimited comment box, as asked: no maxlength on the textarea and no
// max_length on the API model.
function openRework(id) {
  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>Rework task ${esc(id)}</h2>
    <div class="muted">
      Tell the leader what to change. It will re-plan and reassign the work to
      its worker agents. There is no length limit — be as detailed as you like.
    </div>
    <div class="field" style="margin-top:12px">
      <label>Your comments</label>
      <textarea id="rwComments" class="textarea" style="min-height:220px"
        placeholder="e.g. The layout is right but the colour scheme is wrong, and the export button does nothing. Rebuild the export path and use a dark theme."></textarea>
    </div>
    <div class="flex">
      <button class="btn btn-warn" id="rwSend">Send back to leader</button>
      <button class="btn" onclick="closeLooperModal()">Cancel</button>
    </div>`);
  const send = $("#rwSend");
  send.addEventListener("click", async () => {
    const comments = $("#rwComments").value.trim();
    if (!comments) { toast("Comments are required for a rework", "err"); return; }
    send.disabled = true; send.textContent = "Sending…";
    try {
      await api.post(`/api/tasks/${id}/rework`, { comments });
      toast("Sent back to the leader for rework", "ok");
      closeModal(); render();
    } catch (e) {
      toast(e.message, "err");
      send.disabled = false; send.textContent = "Send back to leader";
    }
  });
}

function openPreview(id) {
  api.get(`/api/tasks/${id}/preview`).then((p) => {
    if (!p.previewable) { toast(p.reason || "Nothing to preview", "err"); return; }
    openModal(`
      <button class="modal-close" onclick="closeLooperModal()">×</button>
      <h2>Preview — ${esc(p.entry)}</h2>
      <div class="muted" style="font-size:12px">
        Served from the platform, sandboxed. Task output: <code>${esc(p.dir || "")}</code>
      </div>
      <iframe src="${p.url}" class="preview-frame" sandbox="allow-scripts allow-forms"></iframe>
      <div class="flex" style="margin-top:8px">
        <a class="btn" href="${p.url}" target="_blank" rel="noopener">Open in new tab</a>
      </div>`);
  }).catch((e) => toast(e.message, "err"));
}

function renderChatThread(messages) {
  if (!messages.length) {
    return `<div class="muted" style="padding:6px 0">No questions yet.</div>`;
  }
  return messages.map((m) => `
    <div class="chat-msg chat-${m.role}">
      <div class="chat-role">${m.role === "user" ? "You" : "Leader"}</div>
      <div class="chat-content">${esc(m.content).replace(/\n/g, "<br>")}</div>
    </div>`).join("");
}

async function askLeader(taskId) {
  const input = $("#chatInput"), btn = $("#chatSend"), thread = $("#chatThread");
  if (!input || !thread) return;
  const question = input.value.trim();
  if (!question) return;
  input.disabled = true; btn.disabled = true; btn.textContent = "Asking…";
  thread.insertAdjacentHTML("beforeend", `
    <div class="chat-msg chat-user"><div class="chat-role">You</div><div class="chat-content">${esc(question)}</div></div>`);
  input.value = "";
  thread.scrollTop = thread.scrollHeight;
  try {
    const r = await api.post(`/api/tasks/${taskId}/chat`, { message: question });
    thread.insertAdjacentHTML("beforeend", `
      <div class="chat-msg chat-assistant"><div class="chat-role">Leader</div><div class="chat-content">${esc(r.reply).replace(/\n/g, "<br>")}</div></div>`);
  } catch (e) {
    thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-error">${esc(e.message)}</div>`);
  } finally {
    thread.scrollTop = thread.scrollHeight;
    input.disabled = false; btn.disabled = false; btn.textContent = "Ask"; input.focus();
  }
}

async function viewFile(taskId, path) {
  const r = await api.get(`/api/tasks/${taskId}/outputs/raw?path=${encodeURIComponent(path)}`);
  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>${esc(path)}</h2>
    <pre class="block" style="max-height:62vh">${esc(r.content)}</pre>`);
}

// ---- actions --------------------------------------------------------------
async function approve(id) {
  try { const r = await api.post(`/api/tasks/${id}/approve`); toast(r.status === "pending" ? "Plan approved — building" : "Approved", "ok"); closeModal(); render(); }
  catch (e) { toast(e.message, "err"); }
}
async function reject(id) {
  const reason = prompt("Reason for rejection (optional):") ?? "";
  try { await api.post(`/api/tasks/${id}/reject`, { reason }); toast("Rejected", "info"); closeModal(); render(); }
  catch (e) { toast(e.message, "err"); }
}
async function rerun(id) {
  try { await api.post(`/api/tasks/${id}/rerun`); toast("Re-queued — will run again", "ok"); closeModal(); render(); }
  catch (e) { toast(e.message, "err"); }
}
async function del(id) {
  if (!confirm("Delete this task permanently?")) return;
  try { await api.del(`/api/tasks/${id}`); toast("Deleted", "info"); closeModal(); render(); }
  catch (e) { toast(e.message, "err"); }
}
async function clearFinished() {
  const scope = [];
  if (state.filterProject) scope.push(`project "${state.filterProject}"`);
  if (state.filterStatus) scope.push(`status "${state.filterStatus}"`);
  const label = scope.length ? ` matching ${scope.join(" + ")}` : "";
  if (!confirm(`Delete every finished/pending task${label}? In-flight tasks are never touched.`)) return;
  try {
    const params = new URLSearchParams();
    if (state.filterProject) params.set("project", state.filterProject);
    if (state.filterStatus) params.set("status", state.filterStatus);
    const r = await api.del("/api/tasks?" + params.toString());
    toast(r.skipped_in_flight
      ? `Cleared ${r.deleted_count} — ${r.skipped_in_flight} in-flight left untouched`
      : `Cleared ${r.deleted_count} task(s)`, "info");
    render();
  } catch (e) { toast(e.message, "err"); }
}

function bindTaskActions(root = document) {
  $$("[data-approve]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); approve(b.dataset.approve); }));
  $$("[data-rework]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); openRework(b.dataset.rework); }));
  $$("[data-preview]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); openPreview(b.dataset.preview); }));
  $$("[data-reject]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); reject(b.dataset.reject); }));
  $$("[data-rerun]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); rerun(b.dataset.rerun); }));
  $$("[data-delete]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); del(b.dataset.delete); }));
  $$("[data-open]", root).forEach((r) => r.addEventListener("click", (e) => {
    if (e.target.closest("button")) return; showTask(r.dataset.open);
  }));
  $$("[data-file]", root).forEach((b) => b.addEventListener("click", () => viewFile(b.dataset.fileTask, b.dataset.file)));
  $$("[data-clear-finished]", root).forEach((b) => b.addEventListener("click", clearFinished));
  $$("[data-chat-task]", root).forEach((b) => {
    b.addEventListener("click", () => askLeader(b.dataset.chatTask));
    const input = $("#chatInput", root);
    if (input) {
      // Item 1 (fourth sitting): auto-grow the chat input as the user types.
      input.addEventListener("input", () => {
        input.style.height = "auto";
        input.style.height = input.scrollHeight + "px";
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); askLeader(b.dataset.chatTask); }
      });
    }
  });
}

// ============================================================================
// Router + rendering
// ============================================================================
const titles = { dashboard: "Dashboard", tasks: "Tasks", submit: "New Task",
  projects: "Projects", models: "Models", memory: "Memory", traces: "Live Feed",
  monitor: "Monitor" };
async function render() {
  const el = $("#view");
  $("#viewTitle").textContent = titles[state.view] || "Looper";
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === state.view));
  try {
    el.innerHTML = '<div class="muted" style="padding:40px">Loading…</div>';
    el.innerHTML = await views[state.view]();
    bindViewEvents();
  } catch (e) {
    el.innerHTML = `<div class="empty"><div class="big">⚠</div>${esc(e.message)}</div>`;
  }
}
function nav(view) { state.view = view; render(); }

function bindViewEvents() {
  bindTaskActions($("#view"));
  $$("[data-nav]").forEach((b) => b.addEventListener("click", () => nav(b.dataset.nav)));
  $$("[data-nav-submit]").forEach((b) => b.addEventListener("click", () => { state.presetProject = b.dataset.navSubmit; nav("submit"); }));

  // dashboard tiles + range
  $$("[data-tile]").forEach((t) => t.addEventListener("click", () => drilldown(t.dataset.tile)));
  $$("[data-range]").forEach((b) => b.addEventListener("click", () => { state.range = b.dataset.range; render(); }));
  const cf = $("#cFrom"); if (cf) cf.addEventListener("change", () => state.customFrom = cf.value);
  const ct = $("#cTo"); if (ct) ct.addEventListener("change", () => state.customTo = ct.value);
  const ar = $("#applyRange"); if (ar) ar.addEventListener("click", render);

  // tasks filters
  const fp = $("#fProject"); if (fp) fp.addEventListener("change", () => { state.filterProject = fp.value; render(); });
  const fs = $("#fStatus"); if (fs) fs.addEventListener("change", () => { state.filterStatus = fs.value; render(); });

  // projects
  $$("[data-edit-project]").forEach((b) => b.addEventListener("click", () =>
    openProjectEditor(state.projects.find((p) => p.id === b.dataset.editProject))));
  $$("[data-del-project]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Delete project '${b.dataset.delProject}'? Its config file will be removed.`)) return;
    try { await api.del("/api/projects/" + b.dataset.delProject); toast("Project deleted", "info");
      state.projects = await api.get("/api/projects"); render(); }
    catch (e) { toast(e.message, "err"); }
  }));
  const addP = $("#addProject"); if (addP) addP.addEventListener("click", () => openProjectEditor(null));

  // memory
  const mp = $("#mProject");
  if (mp) { if (state.memoryProject) mp.value = state.memoryProject; mp.addEventListener("change", () => { state.memoryProject = mp.value; render(); }); }
  const ms = $("#mSave");
  if (ms) ms.addEventListener("click", async () => {
    const pid = ($("#mProject") || {}).value || state.projects[0]?.id;
    try { await api.put("/api/memory/" + pid, { content: $("#mText").value }); toast("Memory saved", "ok"); }
    catch (e) { toast(e.message, "err"); }
  });

  // live feed
  const clf = $("#clearFeed"); if (clf) clf.addEventListener("click", () => { state.feed = []; $("#feed").innerHTML = renderFeed(); });

  // new views
  if (state.view === "assistant") bindAssistant();
  if (state.view === "ceo") bindCeo();
  if (state.view === "providers") bindProviders();
  if (state.view === "graph") bindGraph();
  if (state.view === "monitor") startMonitor(); else stopMonitor();

  // submit
  const sp = $("#sProject");
  if (sp) {
    if (state.presetProject) { sp.value = state.presetProject; state.presetProject = null; }
    const hint = $("#projHint");
    const upd = () => { const p = state.projects.find((x) => x.id === sp.value); if (p && hint) hint.textContent = `Approval: ${p.approval_mode} · leader ${p.leader}`; };
    sp.addEventListener("change", upd); upd();
  }
  const ss = $("#sSubmit");
  if (ss) ss.addEventListener("click", async () => {
    const project = $("#sProject").value;
    const description = $("#sDesc").value.trim();
    // Verify commands are no longer asked for at submit time (item 8) — the
    // project's configured defaults are used. They remain editable per-task
    // via PATCH /api/tasks/{id} for the rare case that needs an override.
    if (!description) { toast("Description is required", "err"); return; }
    try {
      const t = await api.post("/api/tasks", { project, description });
      // Upload any selected attachments to the new task.
      const filesInput = $("#sFiles");
      if (filesInput && filesInput.files.length) {
        for (const file of filesInput.files) {
          const fd = new FormData();
          fd.append("file", file);
          await fetch(`/api/tasks/${t.id}/attachments`, {
            method: "POST", body: fd,
          });
        }
        toast(`Queued ${t.id.slice(0, 8)} with ${filesInput.files.length} file(s)`, "ok");
      } else {
        toast(`Queued ${t.id.slice(0, 8)}`, "ok");
      }
      nav("tasks");
    }
    catch (e) { toast(e.message, "err"); }
  });
}

// ---- engine controls ------------------------------------------------------
async function refreshEngine() {
  try {
    const s = await api.get("/api/engine");
    $("#engineDot").className = `dot ${s.running ? "dot-on" : "dot-off"}`;
    $("#engineMeta").textContent = s.running
      ? `running · ${s.in_flight} in-flight · up ${fmtAgo(s.started_at)}` : "stopped";
    $("#engineStart").disabled = s.running;
    $("#engineStop").disabled = !s.running;
  } catch { /* ignore */ }
}
$("#engineStart").addEventListener("click", async () => {
  try { await api.post("/api/engine/start"); toast("Engine started", "ok"); refreshEngine(); }
  catch (e) { toast(e.message, "err"); }
});
$("#engineStop").addEventListener("click", async () => {
  try { await api.post("/api/engine/stop"); toast("Engine stopped", "info"); refreshEngine(); }
  catch (e) { toast(e.message, "err"); }
});
$("#themeToggle").addEventListener("click", toggleTheme);
$("#authTokenBtn").addEventListener("click", () => {
  const current = getAuthToken();
  const next = prompt(
    "Access token (only needed if this server was started with WEB_AUTH_TOKEN " +
    "set). Leave blank to clear. Stored in this browser only.",
    current);
  if (next === null) return;           // cancelled
  setAuthToken(next.trim());
  toast(next.trim() ? "Access token saved" : "Access token cleared", "info");
  location.reload();                    // re-run boot() + reconnect the WS with it
});
$("#refreshBtn").addEventListener("click", render);
$$(".nav-item").forEach((b) => b.addEventListener("click", () => nav(b.dataset.view)));

// ---- websocket ------------------------------------------------------------
function connectWS() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  // The browser WebSocket API cannot set custom headers on the handshake, so
  // an access token (if configured server-side) travels as a query param.
  const t = getAuthToken();
  const qs = t ? `?token=${encodeURIComponent(t)}` : "";
  const ws = new WebSocket(`${proto}://${location.host}/api/ws${qs}`);
  ws.onopen = () => { $("#wsStatus").className = "ws-status ws-up"; };
  ws.onclose = () => { $("#wsStatus").className = "ws-status ws-down"; setTimeout(connectWS, 3000); };
  ws.onmessage = (ev) => {
    const r = JSON.parse(ev.data);
    if (r.event === "keepalive") return;
    state.feed.push(r);
    if (state.feed.length > 500) state.feed = state.feed.slice(-500);
    if (state.view === "traces") { const f = $("#feed"); if (f) f.innerHTML = renderFeed(); }
    if (state.view === "monitor") monitorRefresh();
    if (r.event === "task.status" && (state.view === "dashboard" || state.view === "tasks")) debouncedRender();
  };
}
let renderTimer = null;
function debouncedRender() { clearTimeout(renderTimer); renderTimer = setTimeout(render, 700); }

// ---- boot -----------------------------------------------------------------
(async function boot() {
  applyTheme(localStorage.getItem("looper-theme") || "dark");
  try {
    state.projects = await api.get("/api/projects");
  } catch (e) {
    state.projects = [];
    if (String(e.message).startsWith("Unauthorized")) toast(e.message, "err");
  }
  try { state.models = await api.get("/api/models"); } catch { state.models = []; }
  render();
  refreshEngine();
  connectWS();
  setInterval(refreshEngine, 5000);
})();

// ============================================================================
// NEW VIEWS: Assistant (chatbox + docs + voice), Providers, Graph
// ============================================================================

// --- CEO Agent -------------------------------------------------------------
// Distinct from the Assistant: this one has real tool-calling and executes.
const ceoState = { history: [], confirmDestructive: false, status: null };

const TIER_BADGE = { read: "#3b82f6", write: "#f59e0b", destructive: "#ef4444" };

function renderCeoActions(actions) {
  if (!actions || !actions.length) return "";
  const rows = actions.map((a) => {
    const color = TIER_BADGE[a.tier] || "#6b7280";
    const icon = a.ok ? "✓" : (a.blocked ? "⛔" : "✕");
    const err = a.error ? ` — ${esc(String(a.error)).slice(0, 160)}` : "";
    return `<div style="font-size:12px;padding:3px 0">
      <span style="color:${color};font-weight:600">${icon} ${esc(a.tool)}</span>
      <span class="muted"> [${esc(a.tier)}]</span>${err}</div>`;
  }).join("");
  return `<div style="margin-top:8px;padding:8px 10px;border-left:2px solid #6366f1;background:rgba(99,102,241,.06)">
    <div class="muted" style="font-size:11px;text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px">Actions taken</div>
    ${rows}</div>`;
}

views.ceo = async () => {
  let st = null, tools = [];
  try { st = await api.get("/api/ceo/status"); } catch {}
  try { tools = await api.get("/api/ceo/tools"); } catch {}
  ceoState.status = st;

  const writesOn = st && st.allow_writes;
  const banner = writesOn
    ? `<div class="hint" style="border-left:3px solid #ef4444;background:rgba(239,68,68,.08)">
         <b>⚠ FULL OPERATOR CONTROL IS ON.</b> This agent's tool calls take real effect —
         it can submit tasks, approve/reject, and edit projects and memory.
         Irreversible actions still need the confirmation toggle below.
         Disable by unsetting <code>LOOP_CEO_ALLOW_WRITES</code>.</div>`
    : `<div class="hint" style="border-left:3px solid #3b82f6">
         <b>Advisory mode (safe default).</b> The CEO agent can read everything —
         projects, tasks, memory, the graph — but every mutation is refused.
         To grant real control set <code>LOOP_CEO_ALLOW_WRITES=1</code> and restart.</div>`;

  const counts = st ? st.tiers || {} : {};
  const toolList = tools.map((t) => {
    const color = TIER_BADGE[t.tier] || "#6b7280";
    return `<div style="padding:2px 0;font-size:12px">
      <span style="color:${color};font-weight:600">●</span>
      <code>${esc(t.name)}</code> <span class="muted">${esc(t.description)}</span></div>`;
  }).join("");

  const ms = (ceoState.history || []).map((m) => `
    <div class="chat-msg chat-${m.role}">
      <div class="chat-role">${m.role === "user" ? "You" : "CEO"}</div>
      <div class="chat-content">${esc(m.content).replace(/\n/g, "<br>")}</div>
      ${m.role === "assistant" ? renderCeoActions(m.actions) : ""}
    </div>`).join("") ||
    '<div class="muted" style="padding:10px 0">Describe an outcome — the CEO agent decides which project it belongs to and acts. e.g. "What\'s failing right now and why?" or "Get project2 to add a contact form."</div>';

  return `
    ${banner}
    <div class="card">
      <div class="flex between wrap" style="gap:8px;margin-bottom:10px">
        <div class="flex" style="gap:14px;align-items:center;font-size:12px" class="muted">
          <span class="muted">${st ? st.tool_count : "?"} tools</span>
          <span style="color:${TIER_BADGE.read}">● ${counts.read || 0} read</span>
          <span style="color:${TIER_BADGE.write}">● ${counts.write || 0} write</span>
          <span style="color:${TIER_BADGE.destructive}">● ${counts.destructive || 0} destructive</span>
        </div>
        <div class="flex" style="gap:8px">
          <button class="btn btn-ghost btn-sm" id="cTools">🧰 Capabilities</button>
          <button class="btn btn-ghost btn-sm" id="cAudit">📜 Audit log</button>
          <button class="btn btn-ghost btn-sm" id="cClear">🧹 Clear</button>
        </div>
      </div>

      <div id="cToolPanel" style="display:none;margin-bottom:10px;padding:10px;background:rgba(255,255,255,.03);max-height:220px;overflow:auto">${toolList}</div>
      <div id="cAuditPanel" style="display:none;margin-bottom:10px;padding:10px;background:rgba(255,255,255,.03);max-height:220px;overflow:auto"></div>

      <div class="chat-thread" id="cThread" style="min-height:260px;max-height:46vh;overflow:auto">${ms}</div>

      <label class="flex" style="gap:6px;align-items:center;margin-top:10px;font-size:12px;
             ${writesOn ? "" : "opacity:.5"}">
        <input type="checkbox" id="cConfirm" ${ceoState.confirmDestructive ? "checked" : ""} ${writesOn ? "" : "disabled"}>
        <span>Allow <b style="color:#ef4444">irreversible</b> actions for the next message (delete project / delete task / bulk clear)</span>
      </label>

      <div class="flex" style="gap:8px;margin-top:8px;align-items:flex-end">
        <textarea id="cInput" class="textarea" style="min-height:46px;flex:1"
          placeholder="e.g. Why did the last task fail? Then resubmit it with a clearer brief."></textarea>
        <button class="btn btn-primary btn-sm" id="cSend">Send</button>
      </div>
      <div id="cStatus" class="muted" style="font-size:12px;margin-top:6px"></div>
    </div>`;
};

async function ceoSend() {
  const input = $("#cInput"), btn = $("#cSend"), thread = $("#cThread"), status = $("#cStatus");
  const msg = (input.value || "").trim();
  if (!msg) return;
  const confirmBox = $("#cConfirm");
  const confirmDestructive = !!(confirmBox && confirmBox.checked);

  input.value = "";
  btn.disabled = true;
  status.textContent = "CEO agent working — reasoning and calling tools…";
  thread.insertAdjacentHTML("beforeend",
    `<div class="chat-msg chat-user"><div class="chat-role">You</div><div class="chat-content">${esc(msg)}</div></div>`);
  thread.scrollTop = thread.scrollHeight;

  try {
    const r = await api.post("/api/ceo/chat", { message: msg, confirm_destructive: confirmDestructive });
    ceoState.history.push({ role: "user", content: msg });
    ceoState.history.push({ role: "assistant", content: r.reply, actions: r.actions });
    thread.insertAdjacentHTML("beforeend",
      `<div class="chat-msg chat-assistant"><div class="chat-role">CEO</div>
        <div class="chat-content">${esc(r.reply).replace(/\n/g, "<br>")}</div>
        ${renderCeoActions(r.actions)}</div>`);
    const n = (r.actions || []).length;
    status.textContent = `${n} tool call${n === 1 ? "" : "s"} · ${r.rounds} round${r.rounds === 1 ? "" : "s"}`;
    // a destructive confirmation is single-use — reset it after every send
    if (confirmBox) { confirmBox.checked = false; ceoState.confirmDestructive = false; }
    refresh();
  } catch (e) {
    status.textContent = `Error: ${e.message || e}`;
  } finally {
    btn.disabled = false;
    thread.scrollTop = thread.scrollHeight;
  }
}

function bindCeo() {
  const send = $("#cSend"); if (send) send.addEventListener("click", ceoSend);
  const input = $("#cInput");
  if (input) input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ceoSend(); }
  });
  const clear = $("#cClear");
  if (clear) clear.addEventListener("click", async () => {
    try { await api.del("/api/ceo/history"); } catch {}
    ceoState.history = []; render();
  });
  const tp = $("#cTools");
  if (tp) tp.addEventListener("click", () => {
    const el = $("#cToolPanel");
    el.style.display = el.style.display === "none" ? "block" : "none";
  });
  const ap = $("#cAudit");
  if (ap) ap.addEventListener("click", async () => {
    const el = $("#cAuditPanel");
    if (el.style.display !== "none") { el.style.display = "none"; return; }
    el.style.display = "block";
    el.innerHTML = '<span class="muted">loading…</span>';
    try {
      const rows = await api.get("/api/ceo/audit?limit=60");
      el.innerHTML = rows.length ? rows.slice().reverse().map((a) => {
        const color = TIER_BADGE[a.tier] || "#6b7280";
        const when = new Date((a.ts || 0) * 1000).toLocaleTimeString();
        return `<div style="font-size:12px;padding:2px 0">
          <span class="muted">${when}</span>
          <span style="color:${color}">●</span> <code>${esc(a.tool)}</code>
          <span class="muted">${esc(a.outcome)}${a.detail ? " — " + esc(a.detail) : ""}</span></div>`;
      }).join("") : '<span class="muted">No tool calls recorded yet.</span>';
    } catch (e) { el.innerHTML = `<span class="muted">audit unavailable: ${esc(String(e))}</span>`; }
  });
  const cb = $("#cConfirm");
  if (cb) cb.addEventListener("change", () => { ceoState.confirmDestructive = cb.checked; });
}

// --- Assistant -------------------------------------------------------------
const assistantState = { model: "assistant-leader", history: [] };

views.assistant = async () => {
  let presets = { assistant_leader: { alias: "assistant-leader", model: "openrouter/openai/gpt-oss-120b" } };
  try { presets = await api.get("/api/assistant/models"); } catch {}
  const modelSelect = `<select class="select" id="aModel" style="max-width:260px">
      <option value="assistant-leader" selected>assistant-leader (gpt-oss-120b · OpenRouter)</option>
      ${state.models.map((m) => `<option value="${esc(m.alias)}">${esc(m.alias)} — ${esc(m.model)}</option>`).join("")}
    </select>`;
  const ms = (assistantState.history || []).map((m) => `
    <div class="chat-msg chat-${m.role}">
      <div class="chat-role">${m.role === "user" ? "You" : "Assistant"}</div>
      <div class="chat-content">${esc(m.content).replace(/\n/g, "<br>")}</div>
    </div>`).join("") || '<div class="muted" style="padding:10px 0">Ask the platform assistant anything — it can see your projects, tasks, models and memory.</div>';

  return `
    <div class="hint" style="margin-bottom:12px">
      Your GPT-OSS-120b platform manager. Talk to it, upload documents (PDF/TXT/MD/DOCX),
      or use the mic for voice. It manages the whole platform — propose tasks, inspect state, search memory.
    </div>
    <div class="card">
      <div class="flex between wrap" style="gap:8px;margin-bottom:10px">
        <div class="flex" style="gap:8px;align-items:center">
          <span class="muted" style="font-size:12px">Model</span>${modelSelect}
        </div>
        <button class="btn btn-ghost btn-sm" id="aClear">🧹 Clear</button>
      </div>
      <div class="chat-thread" id="aThread" style="min-height:260px;max-height:52vh;overflow:auto">${ms}</div>
      <div class="flex" style="gap:8px;margin-top:10px;align-items:flex-end">
        <button class="btn btn-ghost btn-sm" id="aMic" title="Hold to talk (voice)">🎤</button>
        <label class="btn btn-ghost btn-sm" title="Upload a document">📎
          <input type="file" id="aFile" accept=".txt,.md,.pdf,.docx,.json,.csv,.py,.html,.log" style="display:none">
        </label>
        <textarea id="aInput" class="textarea" style="min-height:46px;flex:1"
          placeholder="e.g. What tasks are in flight? Propose a new task to add a login page."></textarea>
        <button class="btn btn-primary btn-sm" id="aSend">Send</button>
      </div>
      <div id="aStatus" class="muted" style="font-size:12px;margin-top:6px"></div>
    </div>`;
};

async function assistantSend() {
  const input = $("#aInput"), btn = $("#aSend"), thread = $("#aThread"), status = $("#aStatus");
  if (!input || !thread) return;
  const msg = input.value.trim();
  if (!msg) return;
  input.disabled = true; btn.disabled = true; btn.textContent = "…";
  thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-user"><div class="chat-role">You</div><div class="chat-content">${esc(msg)}</div></div>`);
  input.value = ""; thread.scrollTop = thread.scrollHeight;
  if (status) status.textContent = "thinking…";
  try {
    const model = ($("#aModel") || {}).value || "assistant-leader";
    const r = await api.post("/api/assistant/chat", { message: msg, model });
    assistantState.history.push({ role: "user", content: msg });
    assistantState.history.push({ role: "assistant", content: r.reply });
    thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-assistant"><div class="chat-role">Assistant</div><div class="chat-content">${esc(r.reply).replace(/\n/g, "<br>")}</div></div>`);
  } catch (e) {
    thread.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-error">${esc(e.message)}</div>`);
  } finally {
    if (status) status.textContent = "";
    thread.scrollTop = thread.scrollHeight;
    input.disabled = false; btn.disabled = false; btn.textContent = "Send"; input.focus();
  }
}

async function assistantUpload(file) {
  const status = $("#aStatus");
  if (!file) return;
  if (status) status.textContent = `ingesting ${file.name}…`;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const r = await fetch("/api/assistant/upload", { method: "POST", headers: authHeaders(), body: fd });
    if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || `HTTP ${r.status}`); }
    const j = await r.json();
    if (status) status.textContent = `stored ${j.chunks_stored} chunk(s) from ${j.filename} (${j.backend}). Ask about it now.`;
    toast(`Uploaded ${file.name}`, "ok");
  } catch (e) {
    if (status) status.textContent = "";
    toast(e.message, "err");
  }
}

let _mediaRecorder = null, _chunks = [];
async function assistantToggleMic() {
  const status = $("#aStatus"), mic = $("#aMic");
  if (_mediaRecorder) { _mediaRecorder.stop(); _mediaRecorder = null; if (mic) mic.textContent = "🎤"; return; }
  if (!navigator.mediaDevices || !window.MediaRecorder) { toast("Voice not supported in this browser", "err"); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    _mediaRecorder = new MediaRecorder(stream);
    _chunks = [];
    _mediaRecorder.ondataavailable = (e) => _chunks.push(e.data);
    _mediaRecorder.onstop = async () => {
      const blob = new Blob(_chunks, { type: "audio/webm" });
      if (window.SpeechRecognition || window.webkitSpeechRecognition) {
        toast("Speech recognition available — use it to dictate, then Send", "info");
      } else {
        toast("Recording saved; transcribe with your OS tool and paste, or upload the file", "info");
      }
      stream.getTracks().forEach((t) => t.stop());
    };
    _mediaRecorder.start();
    if (mic) mic.textContent = "⏹";
    if (status) status.textContent = "listening… click 🎤 to stop";
  } catch (e) { toast(e.message, "err"); }
}

// --- Providers -------------------------------------------------------------
views.providers = async () => {
  let providers = [];
  try { providers = await api.get("/api/providers"); } catch {}
  const cards = providers.map((p) => {
    const keyBadge = p.requires_key
      ? (p.key_present
          ? `<span class="badge s-published">key ✓</span>`
          : `<span class="badge s-failed">key ✕</span>`)
      : `<span class="badge s-published">no key needed</span>`;
    // Item 6 (fourth sitting): inline key entry when the provider needs one.
    const keyUi = p.requires_key ? `
      <div style="margin-top:10px">
        <button class="btn btn-sm" data-key-provider="${esc(p.id)}">🔑 Set key</button>
        <div class="key-form hidden" data-key-form="${esc(p.id)}">
          <input type="password" class="input" data-key-input="${esc(p.id)}"
            placeholder="sk-…" autocomplete="off" spellcheck="false" />
          <button class="btn btn-primary btn-sm" data-key-save="${esc(p.id)}">Save</button>
        </div>
      </div>` : "";
    const ex = (p.example_models || []).map((m) => `<code class="chip-soft">${esc(m)}</code>`).join(" ");
    return `<div class="card">
      <div class="flex between"><strong>${esc(p.label)}</strong>${keyBadge}</div>
      <div class="kv" style="margin-top:10px">
        <dt>ID</dt><dd class="mono">${esc(p.id)}</dd>
        <dt>API base</dt><dd class="mono">${esc(p.api_base) || "—"}</dd>
      </div>
      <div class="hint" style="margin-top:6px">${esc(p.hint)}</div>
      ${p.notes ? `<div class="hint">${esc(p.notes)}</div>` : ""}
      <div style="margin-top:8px">${ex}</div>
      ${keyUi}
    </div>`;
  }).join("");
  return `
    <div class="hint" style="margin-bottom:12px">
      Every provider is integrated through the LiteLLM gateway — add its API key below
      (persisted to <span class="mono">.env.local</span>, git-ignored) or in <span class="mono">.env</span>
      (see <span class="mono">.env.example</span>). Keys are applied live, no restart needed. OpenRouter is the
      recommended one-key hub (covers GPT-OSS-120b, Claude, Qwen, DeepSeek, Llama and more).
    </div>
    <div class="grid grid-cards">${cards}</div>`;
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
      render();   // re-render -> card badge flips to green
    } catch (e) {
      toast(e.message, "err");
      b.disabled = false; b.textContent = "Save";
    }
  }));
}

// --- Graph (graphify) ------------------------------------------------------
views.graph = async () => {
  let stats = {};
  try { stats = await api.get("/api/knowledge/stats"); } catch { /* best effort */ }
  const kinds = stats.by_kind || {};
  const rels = stats.by_relation || {};
  const legend = [
    ["project", "#3a7fe0"], ["task", "#c94f7c"], ["agent", "#7c5cff"],
    ["model", "#8a8f98"], ["artifact", "#e0803a"], ["memory", "#8a8f98"],
    ["note", "#8a8f98"],
  ];
  return `
    <div class="kg-wrap">
      <div class="kg-side">
        <input id="kgSearch" class="input kg-search" placeholder="Search the brain…" />
        <div id="kgSearchResults"></div>
        <div class="section-title" style="margin-top:14px">Brain stats</div>
        ${Object.entries(kinds).map(([k, v]) =>
          `<div class="kg-stat"><span>${k}</span><span class="mono">${v}</span></div>`).join("")}
        <div class="section-title" style="margin-top:14px">Relations</div>
        ${Object.entries(rels).map(([k, v]) =>
          `<div class="kg-stat"><span>${k}</span><span class="mono">${v}</span></div>`).join("")}
        ${stats.needs_input ? `<div class="kg-stat" style="color:var(--err)"><span>needs input</span><span class="mono">${stats.needs_input.length}</span></div>` : ""}
        ${stats.orphan_count ? `<div class="kg-stat"><span>orphan nodes</span><span class="mono">${stats.orphan_count}</span></div>` : ""}
        <div class="kg-legend">
          ${legend.map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")}
        </div>
        <div class="hint" style="margin-top:12px">
          Click a node to walk its neighbourhood (Obsidian-style backlinks).
        </div>
      </div>
      <div class="kg-canvas" id="kgCanvas"></div>
    </div>`;
};

// ---- Knowledge graph (vis.js, Graphify-style) -------------------------------
let _kgNetwork = null;

function renderKgGraph(canvas, g) {
  if (!canvas) return;
  const nodes = (g.nodes || []).filter((n) => n && n.id);
  if (!nodes.length) {
    if (_kgNetwork) { try { _kgNetwork.destroy(); } catch {} _kgNetwork = null; }
    canvas.innerHTML = `<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;color:#555;gap:14px"><div style="font-size:52px">🕸</div><div style="font-size:14px">Nothing in the brain yet.</div></div>`;
    return;
  }

  if (_kgNetwork) { try { _kgNetwork.destroy(); } catch {} _kgNetwork = null; }
  canvas.innerHTML = "";

  // Node degree for size scaling (higher-degree nodes are bigger)
  const degree = {};
  (g.edges || []).forEach((e) => {
    if (e.from) degree[e.from] = (degree[e.from] || 0) + 1;
    if (e.to)   degree[e.to]   = (degree[e.to]   || 0) + 1;
  });

  const visNodes = new vis.DataSet(nodes.map((n) => {
    const p = _vPalette(n.kind);
    const raw = (n.label || n.id || "");
    const shortLabel = raw.length > 22 ? raw.slice(0, 22) + "…" : raw;
    const deg = degree[n.id] || 0;
    return {
      id: n.id,
      label: p.icon + "\n" + shortLabel,
      title: `<div style="font-family:system-ui;font-size:12px;background:#1a1a2e;color:#ddd;padding:8px 12px;border-radius:7px;border:1px solid #2a2a4e;max-width:220px"><b>${raw}</b><br><span style="color:#888">type: ${n.kind} · connections: ${deg}</span></div>`,
      shape: "dot",
      size: 14 + Math.min(deg * 4, 28),
      color: {
        background: p.bg, border: p.border,
        highlight: { background: p.bg, border: "#ffffff" },
        hover:      { background: p.bg, border: "#aabbdd" },
      },
      font: { color: "#ccccdd", size: 11, face: "system-ui,-apple-system,sans-serif", multi: true },
      shadow: { enabled: true, size: 6, x: 0, y: 2, color: "rgba(0,0,0,0.45)" },
    };
  }));

  const visEdges = new vis.DataSet((g.edges || [])
    .filter((e) => e.from && e.to)
    .map((e, i) => ({
      id: i, from: e.from, to: e.to,
      title: e.relation || "",
      label: "",
    })));

  const opts = _visBaseOptions(true);
  opts.nodes = {
    ...opts.nodes,
    shape: "dot",
    font: { color: "#ccccdd", size: 11, face: "system-ui,-apple-system,sans-serif", multi: true },
  };

  _kgNetwork = new vis.Network(canvas, { nodes: visNodes, edges: visEdges }, opts);

  _kgNetwork.once("stabilizationIterationsDone", () =>
    _kgNetwork.setOptions({ physics: { enabled: false } }));

  _kgNetwork.on("click", async (params) => {
    if (!params.nodes.length) return;
    const id = params.nodes[0];
    try {
      const hood = await api.get(`/api/knowledge/node/${encodeURIComponent(id)}?depth=2`);
      if (hood && hood.nodes) renderKgGraph(canvas, { nodes: hood.nodes, edges: hood.edges });
    } catch {}
  });

  _kgNetwork.on("hoverNode", () => { canvas.style.cursor = "pointer"; });
  _kgNetwork.on("blurNode",  () => { canvas.style.cursor = "default"; });
}

function bindGraph() {
  const canvas = $("#kgCanvas");
  if (!canvas) return;
  api.get("/api/knowledge").then((g) => renderKgGraph(canvas, g)).catch(() => {});
  const search = $("#kgSearch");
  if (search) search.addEventListener("input", async (e) => {
    const q = e.target.value.trim();
    const box = $("#kgSearchResults");
    if (!q) { if (box) box.innerHTML = ""; return; }
    try {
      const hits = await api.get(`/api/knowledge/search?q=${encodeURIComponent(q)}`);
      if (box) box.innerHTML = (hits || []).slice(0, 12).map((h) =>
        `<div class="kg-stat" style="cursor:pointer" data-node="${esc(h.id)}">
           <span>${esc(h.label)}</span><span class="mono">${esc(h.kind)}</span></div>`).join("");
      $$("[data-node]", box).forEach((el) => el.addEventListener("click", async () => {
        const hood = await api.get(`/api/knowledge/node/${encodeURIComponent(el.dataset.node)}?depth=2`);
        if (hood.nodes) renderKgGraph(canvas, { nodes: hood.nodes, edges: hood.edges });
      }));
    } catch { if (box) box.innerHTML = ""; }
  });
}

function bindAssistant() {
  const send = $("#aSend"); if (send) send.addEventListener("click", assistantSend);
  const input = $("#aInput");
  if (input) input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); assistantSend(); } });
  const mic = $("#aMic"); if (mic) mic.addEventListener("click", assistantToggleMic);
  const file = $("#aFile");
  if (file) file.addEventListener("change", () => { if (file.files[0]) assistantUpload(file.files[0]); file.value = ""; });
  const clear = $("#aClear");
  if (clear) clear.addEventListener("click", async () => {
    try { await api.del("/api/assistant/history"); } catch {}
    assistantState.history = [];
    const t = $("#aThread"); if (t) t.innerHTML = '<div class="muted" style="padding:10px 0">Chat cleared.</div>';
  });
}

Object.assign(titles, { assistant: "Assistant", providers: "Providers", graph: "Graph" });
