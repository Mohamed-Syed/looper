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
function openModal(html) { $("#modalBox").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); }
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
  const banner = approvals ? `
    <div class="card" style="border-color:rgba(255,180,84,0.4);margin-bottom:18px">
      <div class="flex between wrap">
        <div><strong>✋ ${approvals} task(s) awaiting your approval</strong></div>
        <button class="btn btn-primary btn-sm" data-nav="tasks">Review</button>
      </div>
    </div>` : "";

  return `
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
      <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Progress</th><th></th><th></th></tr></thead>
      <tbody>${body}</tbody></table></div>`);
  bindTaskActions($("#modalBox"));
}

// ---- task rows ------------------------------------------------------------
function taskRow(t) {
  return `<tr class="row-click" data-open="${t.id}">
    <td><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 60)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td style="width:120px"><div class="progress"><i style="width:${t.progress}%"></i></div></td>
    <td>${t.awaiting_approval ? `<button class="btn btn-ok btn-sm" data-approve="${t.id}">Approve</button>` : ""}</td>
  </tr>`;
}
function taskRowFull(t) {
  const actions = [];
  if (t.awaiting_approval) actions.push(`<button class="btn btn-ok btn-sm" data-approve="${t.id}">${t.plan_gate ? "Approve plan" : "Approve"}</button>`);
  if (t.can_rerun) actions.push(`<button class="btn btn-sm" data-rerun="${t.id}">↻ Run again</button>`);
  const del = t.can_delete ? `<button class="btn btn-danger btn-sm" data-delete="${t.id}">🗑</button>` : "";
  return `<tr>
    <td class="row-click" data-open="${t.id}"><span class="mono">${t.id.slice(0, 8)}</span> <span class="clip">${esc(t.description).slice(0, 55)}</span></td>
    <td><span class="tag">${esc(t.project_id)}</span></td>
    <td>${fmtStatus(t.status)}</td>
    <td style="width:110px"><div class="progress"><i style="width:${t.progress}%"></i></div></td>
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
      <button class="btn btn-primary btn-sm" data-nav="submit">＋ New Task</button>
    </div>
    <div class="card"><table class="table">
      <thead><tr><th>Task</th><th>Project</th><th>Status</th><th>Progress</th><th>Actions</th><th></th></tr></thead>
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
        <label>Verification commands (one per line — overrides project defaults)</label>
        <textarea class="textarea" id="sVerify" placeholder="pytest -q&#10;python -m compileall -q ." style="min-height:80px"></textarea>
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

  const acts = [];
  if (t.awaiting_approval) {
    acts.push(`<button class="btn btn-ok" data-approve="${t.id}">✓ ${t.plan_gate ? "Approve plan" : "Approve & publish"}</button>`);
    acts.push(`<button class="btn btn-danger" data-reject="${t.id}">✕ Reject</button>`);
  }
  if (t.can_rerun) acts.push(`<button class="btn" data-rerun="${t.id}">↻ Run again</button>`);
  if (t.can_delete) acts.push(`<button class="btn btn-danger" data-delete="${t.id}">🗑 Delete</button>`);

  openModal(`
    <button class="modal-close" onclick="closeLooperModal()">×</button>
    <h2>Task ${esc(t.id.slice(0, 8))}</h2>
    <div class="muted">${esc(t.description)}</div>
    <div class="kv" style="margin-top:16px">
      <dt>Full ID</dt><dd class="mono">${esc(t.id)}</dd>
      <dt>Project</dt><dd><span class="tag">${esc(t.project_id)}</span></dd>
      <dt>Status</dt><dd>${fmtStatus(t.status)}</dd>
      <dt>Attempts</dt><dd class="mono">${t.attempts}</dd>
      <dt>Verify</dt><dd class="mono">${(t.verify_commands || []).map(esc).join("<br>") || "(project defaults)"}</dd>
    </div>
    <div class="progress" style="margin:10px 0 14px"><i style="width:${t.progress}%"></i></div>
    <div class="flex wrap">${acts.join(" ")}</div>
    <div class="section-title">Result</div>
    <pre class="block">${esc(t.result) || "(no result yet)"}</pre>
    ${outputsHtml}`);
  bindTaskActions($("#modalBox"));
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

function bindTaskActions(root = document) {
  $$("[data-approve]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); approve(b.dataset.approve); }));
  $$("[data-reject]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); reject(b.dataset.reject); }));
  $$("[data-rerun]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); rerun(b.dataset.rerun); }));
  $$("[data-delete]", root).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); del(b.dataset.delete); }));
  $$("[data-open]", root).forEach((r) => r.addEventListener("click", (e) => {
    if (e.target.closest("button")) return; showTask(r.dataset.open);
  }));
  $$("[data-file]", root).forEach((b) => b.addEventListener("click", () => viewFile(b.dataset.fileTask, b.dataset.file)));
}

// ============================================================================
// Router + rendering
// ============================================================================
const titles = { dashboard: "Dashboard", tasks: "Tasks", submit: "New Task",
  projects: "Projects", models: "Models", memory: "Memory", traces: "Live Feed" };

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
    const verify = $("#sVerify").value.split("\n").map((s) => s.trim()).filter(Boolean);
    if (!description) { toast("Description is required", "err"); return; }
    try { const t = await api.post("/api/tasks", { project, description, verify });
      toast(`Queued ${t.id.slice(0, 8)}`, "ok"); nav("tasks"); }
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
