# Changelog

All notable changes to Looper are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/); versioning
follows [SemVer](https://semver.org/).

## [v2.0.0] — 2026-08-03

Looper v2 — the autonomous coding pipeline grows a full web console, a CEO
agent, a provider registry, a memory backbone with knowledge graph, and
hardened security. This release covers everything since v1 (the CLI daemon
with maker/checker loop and security gate): the two web-console/hardening
commits plus all subsequent platform work. The complete per-sitting
implementation log lives in `docs/ENTERPRISE_PLAN_AUTONOMOUS_AI.md`
(Section 13).

### Added

- **Web console** (FastAPI + WebSocket, dependency-free ES-module SPA):
  dashboard, projects, models, memory, tasks, live monitor, engine
  start/stop, provider-key management UI.
- **CEO agent** (`webapp/ceo.py`): platform-level assistant with a live
  platform snapshot injected every turn; write access ON by default, while
  destructive tier-3 tools remain gated behind human confirmation.
- **Per-task "Ask the leader" chat** — read-only Q&A grounded in the task's
  real description/status/verify commands/results, plus a **platform
  assistant chatbox** with document upload.
- **Controlled shell panel** for inspecting and replaying a task's commands.
- **Live views**: live-updating task modal (2 s polling) and an agent
  **Monitor** view with in-place diffed cards; live `activity`/`stage`/
  `agent`/`thinking` fields in the task store.
- **Approval brief with inline preview**: sandboxed (`X-Frame-Options`,
  CSP `sandbox`) iframe of the deliverable before Approve.
- **Sequential ticket-style task ids** (`#1000XXXX`), allocated atomically
  in the store (no uuid hex to quote).
- **No-fail `needs_input` routing**: questions to the leader are recorded and
  the task parks cleanly until answered.
- **Provider registry** (`loopeng/providers.py`) and per-provider key
  management (`PUT /api/providers/{id}/key`): validates the provider, writes
  `ENV_VAR=<key>` to git-ignored `.env.local`, applies it live without a
  restart, and never echoes the key (masked response).
- **Memory backbone** (`loopeng/membackbone.py`) and **knowledge graph**
  (`loopeng/knowledge.py`) over the platform's model/config/task data.
- **vis.js v9.1.6 graph redesign** (dual MIT/Apache-2.0, vendored):
  rounded-rect nodes, arrowhead bezier edges, drop shadows, pulse ring on the
  active node, 18-char truncation with full-text tooltips, repulsion pass.
- Resizable autogrow chat input; new suites `test_ceo`, `test_harness`.

### Changed

- Projects uniformly use the `assistant-leader` model with `hy3-worker`;
  `approval_mode: required` / `require_approval: true` pinned on all shipped
  project configs. OpenRouter documented as the primary reachable provider
  (`.env.example`, `config/litellm.yaml`).
- CEO write access **ON by default** (`LOOP_CEO_ALLOW_WRITES` falsey values
  disable; `confirm_destructive` remains the human gate).
- Worker system prompt: RESEARCH FIRST — reuse existing code, smallest
  possible diff, no new dependencies for things the codebase already has.
- `test_pipeline`: leader-distinct invariant relaxed (uniform leader is now
  by design).
- `.claude/` and local dev launch configs git-ignored.

### Fixed

- **Windows verify crash**: `asyncio.create_subprocess_shell` raising bare
  `NotImplementedError` under uvicorn `--reload`'s SelectorEventLoop —
  `executor.run()` now falls back to `asyncio.to_thread(subprocess.run, ...)`;
  the default verify gate resolves the interpreter via `sys.executable`
  instead of hardcoded `python3` (project configs likewise).
- **Stale `verify_commands` on rerun**: `Store.requeue()` now refreshes the
  task's captured verify commands from the project's current config.
- CLI `approve`/`reject` broken for `approval_mode: plan`; plan-mode resume
  now replays the exact approved plan instead of re-planning.
- `ProjectConfig.approval_mode` fail-open default; unknown values now raise
  `ValueError` instead of silently behaving like `auto`.
- Cross-process race on `plan_approved.json` (portable exclusive lock).
- `EngineController.stop()` hang/task-leak on a stuck gateway call — timeout
  caught, orphaned daemon task cancelled, `{"timed_out": true}` reported.
- Sidebar-footer corner overlap; leader chatbox resizable/readable; Monitor
  empty-state linger.

### Security

- `WEB_AUTH_TOKEN` bearer gate on **all** `/api/*` HTTP routes **and** the
  WebSocket handshake (Starlette's `BaseHTTPMiddleware` does not intercept
  WebSocket connections — checked separately).
- Docker web container: loopback-only port binding (`127.0.0.1:8080:8080`)
  and non-root `USER` (dedicated `looper` user).
- Path-traversal fix on `GET /api/memory/{project}` (project id validated
  against real projects — closed an arbitrary-file-read primitive).
- Provider keys never echoed by the API; `.env.local` git-ignored and loaded
  only at startup.
- Pre-release sweep: no `.env`/`.key`/`.pem`/`credentials.json`, no DB or
  runtime data in the tracked tree.
