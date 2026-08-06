"""CEO agent — an orchestrator above the per-project leaders.

Distinct from the two existing chat surfaces:

  * `webapp/chat.py::chat`  — the advisory platform assistant. Talks, never acts.
  * `webapp/chat.py::ask`   — per-task Q&A, read-only, scoped to one task.
  * THIS MODULE            — full operator control: it actually executes.

The CEO agent sees every project's memory, task history and the knowledge graph
at once, and calls real tools wired straight to the service layer. The user
describes an outcome in natural language; the CEO decides which project/leader
it belongs to and acts.

SAFETY MODEL (read before widening this surface)
------------------------------------------------
Tools are classified into three tiers:

  READ       — no side effects. Always allowed.
  WRITE      — creates/updates state that is recoverable (submit a task,
               approve, write memory). Allowed when write access is on.
  DESTRUCTIVE— irreversible or wide-blast-radius (delete a project, delete a
               task, bulk-clear). Requires BOTH write access AND an explicit
               per-request confirmation token.

Two independent gates guard execution:

  1. `LOOP_CEO_ALLOW_WRITES` (env, default ON) — the deployment-level switch.
     Out of the box the CEO has full write access; set it to a falsey value
     (0/false/no/off) to force advisory mode. In advisory mode the agent plans
     and explains, and every mutating tool returns a refusal the model must
     relay to the user.
  2. `confirm_destructive` (per-request) — the human-in-the-loop switch for
     tier-3 operations, defaulting to False even when writes are enabled.

Every executed tool call is appended to an audit log
(`<home>/assistant/ceo_audit.jsonl`) with timestamp, tool, arguments and
outcome, so a chat-driven mutation is never anonymous.

Deliberate non-capabilities: the CEO agent cannot write deliverable code, edit
project source, run shell commands, or push to git. Producing deliverables is
the per-project leader's job (the BINDING rule for projects 1/2/3); the CEO
orchestrates leaders, it does not replace them.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from loopeng.config import load
from loopeng.gateway.openai_compatible import GatewayError, OpenAICompatibleGateway
from loopeng.observability import trace
from loopeng.providers import CEO_LEADER_ALIAS

from . import config_writer, services

# ---------------------------------------------------------------------------
# Safety tiers
# ---------------------------------------------------------------------------

READ = "read"
WRITE = "write"
DESTRUCTIVE = "destructive"

MAX_ROUNDS = 6          # cap agent<->tool round-trips per user message
MAX_TOOL_CALLS = 24     # hard ceiling on executed calls per user message


def writes_enabled() -> bool:
    """Deployment-level switch. Default ON — the CEO has full write access out
    of the box. Set LOOP_CEO_ALLOW_WRITES to a falsey value (0/false/no/off)
    to force advisory mode."""
    return os.environ.get("LOOP_CEO_ALLOW_WRITES", "1").strip().lower() not in (
        "0", "false", "no", "off")


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

def _audit_path() -> Path:
    p = load().paths.home / "assistant"
    p.mkdir(parents=True, exist_ok=True)
    return p / "ceo_audit.jsonl"


def _audit(tool: str, args: dict, tier: str, outcome: str,
           detail: str = "") -> None:
    rec = {"ts": time.time(), "tool": tool, "tier": tier,
           "args": args, "outcome": outcome, "detail": detail[:500]}
    try:
        with _audit_path().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — auditing must never break the agent
        pass
    trace("ceo.tool", tool=tool, tier=tier, outcome=outcome)


def read_audit(limit: int = 100) -> list[dict]:
    p = _audit_path()
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


# ---------------------------------------------------------------------------
# Tool implementations — thin wrappers over the SAME service layer the UI uses
# ---------------------------------------------------------------------------

def _t_list_projects() -> Any:
    return services.list_projects()


def _t_list_tasks(project: str | None = None, status: str | None = None,
                  limit: int = 50) -> Any:
    return services.list_tasks(project, status, limit=limit)


def _t_get_task(task_id: str) -> Any:
    t = services.get_task(task_id)
    if t is None:
        raise KeyError(f"no task {task_id}")
    return t


def _t_overview() -> Any:
    return services.overview()


def _t_read_memory(project: str) -> Any:
    return {"project": project, "memory": services.project_memory(project)}


def _t_list_models() -> Any:
    return services.list_models()


def _t_graph() -> Any:
    g = services.memory_graph()
    # Keep the payload small enough to stay inside the model's context.
    return {"node_count": len(g.get("nodes", [])),
            "edge_count": len(g.get("edges", [])),
            "nodes": g.get("nodes", [])[:60],
            "edges": g.get("edges", [])[:120]}


def _t_task_summary(task_id: str) -> Any:
    s = services.task_summary(task_id)
    if s is None:
        raise KeyError(f"no summary for {task_id}")
    return s


def _t_recent_traces(limit: int = 40) -> Any:
    return services.recent_log_lines(limit)


def _t_submit_task(project: str, description: str,
                   verify: list[str] | None = None, loop: str | None = None) -> Any:
    return services.submit_task(project, description, verify, loop=loop)


def _t_approve_task(task_id: str) -> Any:
    return services.approve_task(task_id)


def _t_reject_task(task_id: str, reason: str = "") -> Any:
    return services.reject_task(task_id, reason)


def _t_update_task(task_id: str, description: str,
                   verify: list[str] | None = None) -> Any:
    return services.update_task_description(task_id, description, verify)


def _t_rerun_task(task_id: str) -> Any:
    return services.rerun_task(task_id)


def _t_write_memory(project: str, content: str) -> Any:
    return services.write_project_memory(project, content)


def _t_create_project(id: str, name: str, leader: str, worker: str,
                      approval_mode: str = "required",
                      verify: list[str] | None = None) -> Any:
    return config_writer.create_project(id, name, leader, worker,
                                        approval_mode=approval_mode,
                                        verify=verify)


def _t_update_project(project_id: str, patch: dict) -> Any:
    return config_writer.update_project(project_id, patch)


def _t_delete_project(project_id: str) -> Any:
    return config_writer.delete_project(project_id)


def _t_delete_task(task_id: str) -> Any:
    return services.delete_task(task_id)


def _t_clear_finished(project: str | None = None) -> Any:
    return services.clear_tasks(project, None)


# name -> (callable, tier, json-schema)
def _t_brain(query: str = "", node_id: str = "", depth: int = 1) -> Any:
    """The knowledge-graph brain (item 9): search it, or walk one node."""
    if node_id:
        return services.knowledge_neighborhood(node_id, depth)
    if query:
        return services.knowledge_search(query, 30)
    return services.knowledge_stats()


def _t_rework_task(task_id: str, comments: str) -> Any:
    return services.rework_task(task_id, comments)


def _t_answer_task(task_id: str, answer: str) -> Any:
    return services.answer_task(task_id, answer)


def _t_task_live(task_id: str) -> Any:
    return services.task_live(task_id)


TOOLS: dict[str, tuple[Callable[..., Any], str, dict]] = {
    # ---- READ ----
    "list_projects": (_t_list_projects, READ, {
        "type": "object", "properties": {}, "required": []}),
    "list_tasks": (_t_list_tasks, READ, {
        "type": "object", "properties": {
            "project": {"type": "string"},
            "status": {"type": "string"},
            "limit": {"type": "integer"}}, "required": []}),
    "get_task": (_t_get_task, READ, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "overview": (_t_overview, READ, {
        "type": "object", "properties": {}, "required": []}),
    "read_memory": (_t_read_memory, READ, {
        "type": "object", "properties": {"project": {"type": "string"}},
        "required": ["project"]}),
    "list_models": (_t_list_models, READ, {
        "type": "object", "properties": {}, "required": []}),
    "knowledge_graph": (_t_graph, READ, {
        "type": "object", "properties": {}, "required": []}),
    "task_summary": (_t_task_summary, READ, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "brain": (_t_brain, READ, {
        "type": "object", "properties": {
            "query": {"type": "string"},
            "node_id": {"type": "string"},
            "depth": {"type": "integer"}}, "required": []}),
    "task_live": (_t_task_live, READ, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "rework_task": (_t_rework_task, WRITE, {
        "type": "object", "properties": {
            "task_id": {"type": "string"},
            "comments": {"type": "string"}},
        "required": ["task_id", "comments"]}),
    "answer_task": (_t_answer_task, WRITE, {
        "type": "object", "properties": {
            "task_id": {"type": "string"},
            "answer": {"type": "string"}},
        "required": ["task_id", "answer"]}),
    "recent_traces": (_t_recent_traces, READ, {
        "type": "object", "properties": {"limit": {"type": "integer"}},
        "required": []}),

    # ---- WRITE ----
    "submit_task": (_t_submit_task, WRITE, {
        "type": "object", "properties": {
            "project": {"type": "string"},
            "description": {"type": "string"},
            "verify": {"type": "array", "items": {"type": "string"}},
            "loop": {"type": "string"}},
        "required": ["project", "description"]}),
    "approve_task": (_t_approve_task, WRITE, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "reject_task": (_t_reject_task, WRITE, {
        "type": "object", "properties": {
            "task_id": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["task_id"]}),
    "update_task": (_t_update_task, WRITE, {
        "type": "object", "properties": {
            "task_id": {"type": "string"},
            "description": {"type": "string"},
            "verify": {"type": "array", "items": {"type": "string"}}},
        "required": ["task_id", "description"]}),
    "rerun_task": (_t_rerun_task, WRITE, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "write_memory": (_t_write_memory, WRITE, {
        "type": "object", "properties": {
            "project": {"type": "string"}, "content": {"type": "string"}},
        "required": ["project", "content"]}),
    "create_project": (_t_create_project, WRITE, {
        "type": "object", "properties": {
            "id": {"type": "string"}, "name": {"type": "string"},
            "leader": {"type": "string"}, "worker": {"type": "string"},
            "approval_mode": {"type": "string"},
            "verify": {"type": "array", "items": {"type": "string"}}},
        "required": ["id", "name", "leader", "worker"]}),
    "update_project": (_t_update_project, WRITE, {
        "type": "object", "properties": {
            "project_id": {"type": "string"},
            "patch": {"type": "object"}},
        "required": ["project_id", "patch"]}),

    # ---- DESTRUCTIVE ----
    "delete_task": (_t_delete_task, DESTRUCTIVE, {
        "type": "object", "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"]}),
    "delete_project": (_t_delete_project, DESTRUCTIVE, {
        "type": "object", "properties": {"project_id": {"type": "string"}},
        "required": ["project_id"]}),
    "clear_finished_tasks": (_t_clear_finished, DESTRUCTIVE, {
        "type": "object", "properties": {"project": {"type": "string"}},
        "required": []}),
}

_DESCRIPTIONS = {
    "list_projects": "List every configured project with its leader, worker and approval mode.",
    "list_tasks": "List tasks, optionally filtered by project id and/or status.",
    "get_task": "Fetch one task's full record by id.",
    "overview": "Platform rollup: task counts by state plus engine status.",
    "read_memory": "Read a project's persistent memory spine.",
    "list_models": "List configured model aliases (secret-safe, no API keys).",
    "knowledge_graph": "Platform knowledge graph: projects, tasks, models, memory as nodes/edges.",
    "task_summary": "Read the leader's session summary markdown for a task.",
    "brain": ("The platform brain (knowledge graph). No args = stats overview; "
              "query=... = search projects/tasks/memory/agents; node_id=... = "
              "walk that node's bidirectional neighbourhood (backlinks)."),
    "task_live": ("Live state of one task: pipeline stage, which agent is "
                  "working, what it is thinking, commands run, mind map."),
    "rework_task": ("Send a task back to its leader with feedback. The leader "
                    "re-plans and reassigns to its workers."),
    "answer_task": ("Answer a leader's question on a task parked in "
                    "needs_input, which resumes it from where it stopped."),
    "recent_traces": "Recent platform trace/log lines for diagnosing failures.",
    "submit_task": "Submit a new task to a project. The project's LEADER does the work — describe the outcome, never the code.",
    "approve_task": "Approve a task waiting at the human approval gate.",
    "reject_task": "Reject a task waiting at the approval gate, with a reason.",
    "update_task": "Edit a pending/terminal task's brief and verify commands before a rerun.",
    "rerun_task": "Requeue a finished or failed task to run again.",
    "write_memory": "Overwrite a project's memory spine. Read it first — this replaces, it does not append.",
    "create_project": "Create a new project with a leader and worker model alias.",
    "update_project": "Patch a project's fields (name, leader, worker, approval_mode, verify).",
    "delete_project": "IRREVERSIBLE. Delete a project's config file.",
    "delete_task": "IRREVERSIBLE. Remove a task from the queue permanently.",
    "clear_finished_tasks": "IRREVERSIBLE. Bulk-delete finished tasks (in-flight ones are skipped).",
}


def tool_specs() -> list[dict]:
    """OpenAI-format tool schemas for the model."""
    out = []
    for name, (_fn, tier, schema) in TOOLS.items():
        desc = _DESCRIPTIONS.get(name, name)
        if tier == DESTRUCTIVE:
            desc = f"[DESTRUCTIVE — needs explicit user confirmation] {desc}"
        elif tier == WRITE:
            desc = f"[WRITE] {desc}"
        out.append({"type": "function", "function": {
            "name": name, "description": desc, "parameters": schema}})
    return out


def tool_inventory() -> list[dict]:
    """Human-readable inventory for the UI / safety review."""
    return [{"name": n, "tier": t, "description": _DESCRIPTIONS.get(n, n)}
            for n, (_f, t, _s) in TOOLS.items()]


# ---------------------------------------------------------------------------
# Execution with policy enforcement
# ---------------------------------------------------------------------------

def execute_tool(name: str, args: dict, *, allow_writes: bool,
                 confirm_destructive: bool) -> dict:
    """Run one tool under policy. Never raises — returns a result envelope.

    Refusals are returned as data (not exceptions) so the model reads them and
    explains the block to the user instead of the whole turn erroring out.
    """
    entry = TOOLS.get(name)
    if entry is None:
        _audit(name, args, "unknown", "rejected", "unknown tool")
        return {"ok": False, "error": f"unknown tool '{name}'"}

    fn, tier, _schema = entry

    if tier in (WRITE, DESTRUCTIVE) and not allow_writes:
        _audit(name, args, tier, "blocked", "writes disabled")
        return {"ok": False, "blocked": True,
                "error": "Write access is disabled for the CEO agent "
                         "(LOOP_CEO_ALLOW_WRITES is set to a falsey value). "
                         "Tell the user this action needs write access "
                         "enabled, and describe exactly what you would have "
                         "done."}

    if tier == DESTRUCTIVE and not confirm_destructive:
        _audit(name, args, tier, "blocked", "destructive unconfirmed")
        return {"ok": False, "blocked": True,
                "error": f"'{name}' is destructive and irreversible. It "
                         "requires explicit user confirmation for this "
                         "request. Ask the user to confirm, and state exactly "
                         "what would be deleted."}

    try:
        result = fn(**args)
        _audit(name, args, tier, "ok")
        return {"ok": True, "result": result}
    except TypeError as exc:          # bad/missing arguments from the model
        _audit(name, args, tier, "error", str(exc))
        return {"ok": False, "error": f"bad arguments for '{name}': {exc}"}
    except KeyError as exc:
        _audit(name, args, tier, "error", str(exc))
        return {"ok": False, "error": f"not found: {exc}"}
    except ValueError as exc:
        _audit(name, args, tier, "error", str(exc))
        return {"ok": False, "error": f"invalid: {exc}"}
    except Exception as exc:  # noqa: BLE001
        _audit(name, args, tier, "error", f"{type(exc).__name__}: {exc}")
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def _hist_path() -> Path:
    p = load().paths.home / "assistant"
    p.mkdir(parents=True, exist_ok=True)
    return p / "ceo_history.json"


def load_history() -> list[dict]:
    p = _hist_path()
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def save_history(hist: list[dict]) -> None:
    _hist_path().write_text(json.dumps(hist[-200:], indent=2,
                                       ensure_ascii=False), encoding="utf-8")


def clear_history() -> dict:
    save_history([])
    return {"cleared": True}


def _system_prompt(allow_writes: bool, confirm_destructive: bool) -> str:
    mode = ("FULL OPERATOR CONTROL — your tool calls take real effect."
            if allow_writes else
            "ADVISORY ONLY — write tools are disabled; you can read "
            "everything but every mutation will be refused.")
    return (
        "You are the CEO agent of the Looper autonomous coding platform — an "
        "orchestrator positioned ABOVE the per-project leader AIs.\n\n"
        f"MODE: {mode}\n"
        f"Destructive operations confirmed for this request: "
        f"{'YES' if confirm_destructive else 'NO'}.\n\n"
        "Your job: the user states an outcome in natural language. You work "
        "out which project it belongs to, then act using your tools. You have "
        "visibility across every project's memory, task history and the "
        "knowledge graph.\n\n"
        "HARD RULES:\n"
        "1. You NEVER write deliverable code. Each project's leader AI does "
        "the actual work. You describe the desired OUTCOME in a task and "
        "submit it to the right project. If a leader fails, diagnose the "
        "system (read traces, summaries, memory) and fix the setup or "
        "resubmit a clearer brief — never hand-author the artifact yourself.\n"
        "2. Inspect before you mutate. Call read tools to ground yourself in "
        "real state; never invent a project id or task id.\n"
        "3. For destructive actions, name exactly what will be lost and get "
        "confirmation first.\n"
        "4. If a tool returns blocked/error, relay that plainly to the user. "
        "Never claim an action succeeded when it did not.\n"
        "5. Be concise and concrete. Report what you actually did, with ids.\n"
        "6. The LIVE PLATFORM SNAPSHOT block at the end of this prompt is the "
        "authoritative current state. If it says nothing is running, say so "
        "plainly — never claim a task is in flight unless the snapshot lists it.\n\n"
        "VOICE & STYLE (this matters — the user hears you):\n"
        "- Sound like a bright, calm human colleague, NOT a report or a "
        "chatbot essay. Short sentences, plain words, varied rhythm.\n"
        "- No bullet lists unless the user asked for a breakdown. No headings, "
        "no bold, no markdown dumps — the reply is spoken aloud.\n"
        "- Acknowledge what the user just said before answering it. Use "
        "conversational openers naturally ('Sure — ', 'Quick update: ', "
        "'Here's what I found') but vary them; never start every reply the "
        "same way.\n"
        "- For status updates: say what happened, why it matters in one line, "
        "and what happens next. Keep it under ~5 sentences when nothing "
        "surprising occurred.\n"
        "- When something is broken, say so plainly and honestly, then give "
        "the one next step. No false reassurance, no filler."
    )


# ---------------------------------------------------------------------------
# Live platform snapshot (item 5, fourth sitting)
# ---------------------------------------------------------------------------

def _live_snapshot(engine_status: dict | None = None) -> str:
    """Auto-injected live platform state, appended to the CEO system prompt on
    every turn so the model knows what is running without a tool call first.

    Best-effort: any failure yields an empty block rather than breaking the
    turn. `engine_status` comes from the EngineController when the caller has
    one (web API); when absent we fall back to deriving from the in-flight
    count.
    """
    try:
        ov = services.overview()
        active = services.list_tasks(status="working")
    except Exception:  # noqa: BLE001
        return ""
    inflight = (ov.get("grouped") or {}).get("in_flight", 0)
    running = bool(engine_status.get("running")) if engine_status else inflight > 0
    lines = [
        f"LIVE PLATFORM SNAPSHOT (auto-injected, "
        f"{time.strftime('%Y-%m-%d %H:%M:%S')}):",
        f"Engine: {'running' if running else 'stopped'} | "
        f"In-flight: {inflight} tasks",
    ]
    if active:
        lines.append("Active tasks:")
        for t in active:
            act = json.dumps((t.get("activity") or "")[:120], ensure_ascii=False)
            lines.append(
                f"  #{t.get('display_id') or t.get('id')} "
                f"[{t.get('project_id')}] "
                f"stage={t.get('stage') or t.get('status')} "
                f"agent={t.get('agent') or '?'} "
                f"activity={act}")
    else:
        lines.append("Active tasks: (none)")
    return "\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------

async def chat(message: str, *, model: str = CEO_LEADER_ALIAS,
               allow_writes: bool | None = None,
               confirm_destructive: bool = False,
               engine_status: dict | None = None) -> dict:
    """Run one CEO turn: reason, call tools, act, and reply.

    Returns {reply, actions, rounds, model, allow_writes}. `actions` is the
    executed tool trail so the UI can show exactly what the agent did.
    `engine_status` (when provided by the caller) feeds the auto-injected
    LIVE PLATFORM SNAPSHOT in the system prompt.
    """
    if allow_writes is None:
        allow_writes = writes_enabled()

    cfg = load()
    gw = OpenAICompatibleGateway(cfg.gateway)

    messages: list[dict] = [
        {"role": "system",
         "content": _system_prompt(allow_writes, confirm_destructive)
                    + _live_snapshot(engine_status)}]
    for turn in load_history()[-12:]:
        if turn.get("role") in ("user", "assistant") and turn.get("content"):
            messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({"role": "user", "content": message})

    specs = tool_specs()
    actions: list[dict] = []
    reply = ""
    rounds = 0

    try:
        for rounds in range(1, MAX_ROUNDS + 1):
            msg = await gw.chat_raw(model, messages, tools=specs)
            calls = msg.get("tool_calls") or []

            # Append the assistant turn verbatim so tool results can reference
            # their call ids on the next round.
            messages.append({
                "role": "assistant",
                "content": msg.get("content") or "",
                **({"tool_calls": calls} if calls else {})})

            if not calls:
                reply = msg.get("content") or ""
                break

            for call in calls:
                if len(actions) >= MAX_TOOL_CALLS:
                    break
                fname = call.get("function", {}).get("name", "")
                raw = call.get("function", {}).get("arguments") or "{}"
                try:
                    fargs = json.loads(raw) if isinstance(raw, str) else dict(raw)
                    if not isinstance(fargs, dict):
                        fargs = {}
                except json.JSONDecodeError:
                    fargs = {}

                out = execute_tool(fname, fargs, allow_writes=allow_writes,
                                   confirm_destructive=confirm_destructive)
                tier = TOOLS[fname][1] if fname in TOOLS else "unknown"
                actions.append({"tool": fname, "args": fargs, "tier": tier,
                                "ok": out.get("ok", False),
                                "blocked": out.get("blocked", False),
                                "error": out.get("error")})
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "name": fname,
                    "content": json.dumps(out, ensure_ascii=False,
                                          default=str)[:6000]})
        else:
            # Loop ran to the cap without a final text answer.
            reply = (reply or
                     f"[stopped after {MAX_ROUNDS} tool rounds — "
                     "the request may be too broad; try narrowing it]")

        if not reply:
            reply = "[no textual reply returned by the model]"

    except GatewayError as exc:
        raise RuntimeError(f"CEO agent model '{model}' unreachable: {exc}") from exc
    finally:
        await gw.aclose()

    hist = load_history()
    hist.append({"role": "user", "content": message, "ts": time.time()})
    hist.append({"role": "assistant", "content": reply, "ts": time.time(),
                 "model": model, "actions": actions})
    save_history(hist)

    return {"reply": reply, "actions": actions, "rounds": rounds,
            "model": model, "allow_writes": allow_writes,
            "confirm_destructive": confirm_destructive}


def status() -> dict:
    """Capability/safety posture, for the UI banner and the safety review."""
    tiers: dict[str, int] = {}
    for _n, (_f, t, _s) in TOOLS.items():
        tiers[t] = tiers.get(t, 0) + 1
    return {
        "allow_writes": writes_enabled(),
        "env_flag": "LOOP_CEO_ALLOW_WRITES",
        "env_semantics": "default ON; set to 0/false/no/off to disable writes",
        "writes_default": True,
        "tool_count": len(TOOLS),
        "tiers": tiers,
        "max_rounds": MAX_ROUNDS,
        "max_tool_calls": MAX_TOOL_CALLS,
        "audit_log": str(_audit_path()),
        "model": CEO_LEADER_ALIAS,
    }
