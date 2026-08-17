# Changelog

All notable changes to Looper are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/); versioning
follows [SemVer](https://semver.org/).

## [Unreleased]

### Security

- **Removed a real-looking fallback password** from the Cypress E2E specs. The
  specs now use an obviously fake test-only credential (`looper-e2e-test`); the
  console under test must be started with matching env vars (see the spec
  header).
- **Purged the old credential from all git history** (`git filter-repo` +
  force-push) so no recoverable copy exists in the repository.
- **Added a gitleaks secret-scan gate to CI** — any commit containing a
  credential now fails the build before it can land.
- **Fixed 3 npm dependency advisories** (extract-zip high, qs, uuid — merged
  dependabot PR #1).

### Added

- **CI pipeline** (`.github/workflows/ci.yml`): gitleaks secret scan, all 12
  Python test suites, Bandit static security audit, and Cypress E2E against a
  freshly booted console.
- **Issue templates** (bug report + feature request) and a
  **CODE_OF_CONDUCT.md**.

## [v2.4.2] — 2026-08-06

### Changed
- **Engine status moved to the top-right corner**: the dashboard's bulky
  Engine card (uptime/heartbeat/gateway KV dump) is gone — the dashboard now
  shows the stat tiles cleanly. Engine state lives in a compact pill in the
  top bar (green/red dot + "engine running · N in-flight"), live on every
  view via the existing 5s poll. The sidebar ENGINE panel stays as the
  control surface (Start/Stop).

## [v2.4.1] — 2026-08-06

### Fixed
- **Removed the unrequested sidebar SYSTEM STATUS card and NAVIGATION
  caption** (added in v2.3.1 to fill the dead zone — the user did not ask
  for them). The navigation now sits directly under the brand (no gap) and
  absorbs the middle space, keeping the engine block pinned at the bottom.
- **Engine area made proper**: the ENGINE panel is now a clean card
  (border, radius, panel background) with equal-width Start/Stop buttons;
  the footer is a tidy layout — signed-in user row on top, then a compact
  controls row (theme · access token · live status).

## [v2.4.0] — 2026-08-06

### Added
- **GitHub issues discovery source** (roadmap: external task intake). Set
  `LOOPER_GH_ISSUES_REPO` and the outer engine turns open issues in that repo
  into tasks each heartbeat — stable `gh-<number>` ids dedupe in the state
  DB, pull requests are ignored, and a broken source never stalls the
  heartbeat (per-source try/except + `asyncio.to_thread` for the blocking
  fetch). Config: `LOOPER_GH_ISSUES_PROJECT` / `LOOPER_GH_ISSUES_LOOP` /
  `LOOPER_GH_ISSUES_TOKEN` (falls back to `GITHUB_TOKEN`).
- **Patch-based edits**: the harness accepts ```edit:path blocks
  (`### REPLACE` / `### WITH`) for surgical changes to existing files —
  large files no longer need full re-emission. Non-matching snippets are
  surfaced as edit failures (traced for the fix loop), never silently
  dropped; worker instructions document the format.
- **Workspace line-ending convention**: files are stored with LF endings
  regardless of OS so snapshots show the model exactly what is on disk and
  ```edit: matching is stable on Windows (with a CRLF fallback for legacy
  files).

### Changed
- Daemon discovery is now a chained source list (queue always last); each
  source runs in a thread and is failure-isolated.
- New `tests/test_discover.py`; `test_harness` gained edit-block coverage
  (apply, multi-edit, non-match surfaced, missing file, unsafe path).

### Fixed
- `write_files`/`apply_edits` mixed-line-ending corruption on Windows
  (read with `newline=""` + write `newline="\n"`).

Verified: 12/12 `python -m tests.<suite>` suites, node --check, live API
probe of the GitHub source (issue #1 is a Dependabot PR — correctly ignored).

## [v2.3.1] — 2026-08-06

### Fixed
- **Sidebar dead zone removed**: the bottom-anchored navigation left a large
  empty gap between the logo and the first icon. A compact SYSTEM STATUS card
  (engine state + in-flight/waiting/published counts, live) now sits under
  the brand, and the docked navigation carries a "NAVIGATION" caption — the
  layout reads as intentional and professional.
- **Sidebar overflow on short screens**: the full sidebar (brand + status +
  7 nav items + engine + user row) could exceed 100vh and clip the user row;
  the nav zone now absorbs the middle space and scrolls internally, keeping
  brand/status pinned on top and engine/user visible at the bottom.

## [v2.3.0] — 2026-08-06

### Added
- **Sign-in page fronts the console** (username + password):
  - A branded sign-in page at `/login` — gradient background, the Looper
    mark, username/password fields, show-error handling, loading state,
    theme toggle, password-manager-friendly. Unauthenticated visits to `/`
    bounce here; every `/api/*` call requires a session.
  - Sessions: signed HMAC cookie (12h, httponly, samesite=lax) issued by
    `POST /api/auth/login`; `/api/auth/me`, `/api/auth/logout`.
  - Credentials: `LOOPER_USERNAME` / `LOOPER_PASSWORD` in `.env`; without
    them a random password is generated on first start and written to
    `data/.admin-password` (gitignored). `LOOPER_SECRET` persists the
    cookie-signing secret; `LOOPER_AUTH_DISABLED=1` restores the
    zero-friction local-dev mode.
  - The old `WEB_AUTH_TOKEN` bearer gate still works for programmatic
    clients (Authorization header or `?token=` on the WebSocket), and the
    WebSocket feed now also accepts the session cookie.
  - Console sidebar: signed-in operator row (👤 username + Sign out).
  - Regression guard: with only password auth configured (no bearer token),
    the gate stays enforced — the old "unset token = open" semantics cannot
    leak through.

### Changed
- `test_webapp_auth` reworked to cover the full session flow (login,
  wrong credentials, me, logout, token compat, WS, password-only mode);
  other webapp suites opt out via `LOOPER_AUTH_DISABLED=1`.
- Cypress: global sign-in hook (real login endpoint) + a dedicated
  `auth.cy.js` spec driving the login PAGE end-to-end (redirect, wrong
  credentials, sign-in, sign-out) — 19 tests across 7 specs.

## [v2.2.2] — 2026-08-06

### Changed
- **Logo rotation slowed**: 3s → 6s per turn — calm, smooth motion.
- **Sidebar icons moved to the bottom** of the sidebar (above the engine
  panel), per the layout preference.
- **CEO voice is back to JARVIS**: default voice is `en-GB-RyanNeural`
  (Iron-Man style, calm British) with the conversational pacing kept.
- **ChatGPT-style voice orb**: the waveform is replaced by a glowing,
  breathing sphere with orbiting dots (the "dotted globe") that animates
  while the CEO speaks AND while the mic is listening — the whole
  conversation feels alive.
- **CEO responses faster**: the CEO agent now runs on the flash tier
  (deepseek-v4-flash) instead of pro — removes the slow pro round-trips;
  typing reveal is quicker too. (The ~4s backend floor is OpenRouter
  free-tier latency while credits are exhausted; a funded key or a fresh
  DeepSeek key restores ~1s round-trips.)

## [v2.2.1] — 2026-08-06

### Changed
- **Looper logo redesigned** — "the loop that runs itself": a designed vector
  mark replacing the Unicode ⟳ glyph. A perfect gradient ring (the pipeline,
  always stationary) with a crisp vector loop-arrow inside (the iteration)
  that rotates while the engine runs and rests at 12 o'clock when stopped.
  Favicon updated to match the same mark.

## [v2.2.0] — 2026-08-06

UI overhaul round (6 items from the user's screenshot review).

### Added
- **Knowledge Graph overhaul**: color legend in the side panel; every Brain
  stat and Relation is clickable; selecting one smoothly highlights the
  matching nodes/connections (others dim) with a clear-highlight control;
  edges are smooth continuous curves with arrowheads, hover tooltips, and
  the physics stays gently alive instead of freezing.
- **Live Pipeline follows the selected loop**: the New Task form now shows a
  live pipeline panel under the loop diagram — tasks actually running the
  SELECTED loop, auto-refreshing every 2s and re-rendering immediately on
  selection change. Task-modal live views are loop-aware (loop tag + parallel
  subtask lanes).
- **CEO conversational mode**: replies type out as if composing; speech is
  sentence-by-sentence with natural pauses (warm default voice
  en-US-JennyNeural, slower rate); a voice-conversation mode re-arms the mic
  after each reply for hands-free turn-taking; animated waveform indicator;
  interrupting the CEO stops it mid-sentence; the persona prompt now demands
  conversational, human-sounding replies (no bullet dumps).

### Changed
- **Looper icon**: perfect circle with a stationary gradient ring; only the
  inner ⟳ arrow rotates while the engine runs.
- **Sidebar nav**: more spacing between icons (gap 4→8px, item padding up).
- **Launch Preview fixed**: opened a broken `/preview/<id>` URL in a popup
  (404 + popup-blocked). Now opens the real served output
  (`/preview/<id>/index.html`) inside a modal iframe.

Verified in real Chrome (CDP) + Cypress 15/15 + 11/11 suites.

## [v2.1.5] — 2026-08-06

Pipeline de-blocker: task #10000003 was stuck in `verifying` for ~10 cycles;
the leader could not resolve it because the toolchain kept regenerating the
failure. Root causes found and fixed backend-side:

### Fixed
- **Deliverable gate demanded `<canvas>` for every HTML task** — a loose
  "html" keyword in the description triggered the GAME gate ("build the game
  on a canvas") on plain website tasks, so verification failed instantly no
  matter what the worker produced. The canvas requirement now applies only
  to game tasks (`playable`/`canvas`/" game"); browser/web tasks require a
  top-level index.html with in-page `<script>`.
- **Verify gate recursed into vendored/artifact trees** — a hallucinated
  `Python/` stdlib copy inside the workspace made `compileall` fail on
  3.14-only syntax under the 3.11 interpreter. Both the project gate and
  the default gate now run `compileall -x` excluding
  `Python|python|site-packages|node_modules|__pycache__|build|dist`.
- **Workspace pollution was permanent** — worker output accumulates forever
  (`write_files` only writes, never removes), so garbage files from broken
  cycles poisoned every retry. The polluted workspace was wiped; the worker
  rebuilt clean (index.html/style.css/script.js only).
- **Truncated model output was written as complete** — `finish_reason:
  "length"` (the free-tier fallback hits the 8000-token cap) silently shipped
  cut-off files. The gateway now exposes `last_finish_reason`; the worker
  retries up to 3× with a "emit smaller files" directive and fails the task
  honestly instead of looping forever.
- **Fix-prompt context flooding** — `snapshot()` now excludes vendored trees
  (Python/, site-packages, build, dist, …), so fix/review prompts stay small.

Task #10000003: verifying → PASS → securing (0 findings) → reviewing →
awaiting_approval (user gate). All 11 suites green.

## [v2.1.4] — 2026-08-06

Second CodeRabbit review pass (6f35913..HEAD) + engine animation.

### Added
- **Looper logo arrow rotates while the engine runs**: the ⟳ arrow inside
  the brand mark spins smoothly (3s per turn, linear) while the engine is
  running and stands still when it stops — toggled by the engine state
  refresh. Verified live (CDP): `logoSpin` active on running,
  `animationName: none` on stop, resumes on start.

### Fixed
- **Stale modal-fill race** (`modalSeq` guard): opening task/drilldown A,
  then B, no longer lets A's slow fetches clobber B's modal — the wrong
  task could previously be approved/deleted.
- **Leaked 2s poller**: closing a modal mid-fetch no longer leaves it
  polling a hidden modal forever (visibility check before start + in the
  interval).
- **`Store.answer` now performs the WHOLE transition in one UPDATE** —
  status→pending, attempts reset, verify_commands reset to '[]' (fresh
  project defaults on resume) — closing the window where the daemon could
  claim the task with stale verify commands between the old two commits.
- **Gateway client**: 402 (exhausted credits) added to the permanent
  no-retry set; error messages report the true attempt count; a non-JSON
  proxy response (`ValueError`) is retried/wrapped like any other error.
- **Leader chat persists the user's message BEFORE the gateway call** —
  an unreachable model no longer swallows the bubble from the thread.
- **Status dropdown reflects multi-status drilldown filters** (first
  member shown instead of falsely "All statuses"); modal error states keep
  the close button.
- **tests/test_config.py hard-sets LOOP_CONFIG_DIR** and reads litellm.yaml
  from the same config dir the app uses (no twin-tree drift).

## [v2.1.3] — 2026-08-06

CodeRabbit-grade review follow-up (3-reviewer fan-out). All actionable
findings addressed; a new offline regression-guard suite locks the config.

### Added

- **`tests/test_config.py` — offline config regression guards** (would have
  caught the max_tokens-16000, timeout-drift and retry-schema incidents):
  agent `max_tokens <= 8192`; every gateway per-model timeout and the global
  `request_timeout` fit inside the client `timeout_s`; `retry_policy` keys
  are `<Exception>Retries` style; the default-stack first fallback differs
  from the primary upstream. 11 Python suites now.

### Fixed

- **Task modal opens instantly** (`showTask`): the modal now opens with a
  loading state and is filled once the detail fetches land, instead of
  freezing the UI behind ~7 sequential fetches (review finding).
- **Answer endpoint made atomic** (`Store.answer`): a user answer applies
  via `UPDATE ... WHERE status='needs_input'` — duplicate/concurrent answers
  lose cleanly (409 "already resumed") instead of being applied twice.
- **Leader-chat resume reordered**: the answer is applied to the task BEFORE
  the model reply is requested, so a gateway outage can no longer swallow
  the user's answer and leave the task parked forever.
- **Gateway client retry hygiene**: permanent 4xx (bad key, unknown model,
  invalid payload) are no longer retried (fail in seconds); transient errors
  retry with exponential backoff + jitter; `complete()` now traces
  `finish_reason` so truncated model output is visible.
- **Timeout ownership split**: gateway `TimeoutErrorRetries: 0` (fallbacks
  cover dead providers), client `timeout_s: 420` > per-model `300` so one
  fallback hop fits, client `max_retries: 1` with backoff.
- **`deploy/docker-compose*.yml` forward the primary keys** — the documented
  `--force-recreate` recovery previously booted the gateway without
  `OPENROUTER_API_KEY`/`DEEPSEEK_API_KEY`, instantly recreating the outage.
- **Frontend hygiene**: `renderLoopDiagram` escapes operator-editable labels
  and guards prototype-chain keys; loop option values escaped; tile
  drilldown status filters match the server's groupings exactly (waiting =
  pending/awaiting_approval/approved/needs_input, failed = failed/blocked);
  dashboard fetches the needs-attention list once instead of twice; the
  status filter resets when navigating to the dashboard (no stale drilldown
  view); WS-driven re-renders skip while the New Task form has focus (no
  more typing wiped by a status event).
- Docs corrected: timeout numbers (300/420) and suite counts (11 Python
  modules + Cypress) match the repo.

## [v2.1.2] — 2026-08-06

Real E2E tests + CodeRabbit-grade review round. Cypress exposed a genuine
SPA bug (WS backfill re-render storm) and the review fan-out caught a
silently-ignored LiteLLM retry schema.

### Added

- **Cypress E2E suite** (`cypress/`, `npm run test:e2e`): 6 specs / 15 tests
  against the live console — dashboard drilldowns + banner filters, tasks
  (loop diagrams, task modal, published-files collapse, status filters),
  monitor charts, knowledge graph, models registry, and a real CEO chat
  round-trip asserting an assistant-message INCREASE (not mere presence, so
  a hung CEO fails the test). Vendored `apexcharts.min.js` locally
  (offline-capable, matches the vendored vis-network).

### Fixed

- **WS backfill re-render storm** (found by Cypress flakiness): the server
  replays the last 50 bus records on every WS connect, and the client
  treated replayed `task.status` events as live changes → view re-render
  every few seconds (forms reset, mid-interaction clicks lost, modal opens
  stalled). The client now ignores `task.status` within 2s of connect.
- **LiteLLM `retry_policy` silently ignored** (CodeRabbit fan-out finding):
  this LiteLLM version's `RetryPolicy` uses `<Exception>Retries` fields; the
  nested per-exception map parsed as a no-op. Corrected schema, and retries
  lowered to 1 — credit/balance errors (402/429) and invalid keys are
  permanent, and 4 retries × a dead fallback chain turned fast failures into
  4-minute hangs.
- **Fallback chains now degrade gracefully**: the default stack falls back
  OpenRouter → `hy3-worker` (OpenRouter `:free`, zero credits needed) instead
  of walking dead paid providers (no-credits OpenAI, invalid Groq, 404
  Gemini) — verified: a 4096-token pro request that would hang now answers
  via the fallback in ~3s.
- **Leader/worker `max_tokens` 16000 → 8000**: DeepSeek V4 caps output at
  8192 tokens; 16000 was rejected by the gateway, killing plan/build calls.
- **Monitor chart CDN race**: `drawMonitorCharts` polled briefly for the
  async CDN script before falling back; now unnecessary (vendored) but kept
  as belt-and-braces.
- Console restart now loads `platform.yaml` `timeout_s: 360` (webapp) above
  the gateway's 300s per-model timeouts so gateway errors surface first.

### Ops note (credits)

The OpenRouter account's credit balance is nearly exhausted — large
`deepseek-v4-pro` requests return `402 Payment Required`. Small requests and
the cheaper `deepseek-v4-flash` still fit; the free-tier fallback keeps the
platform working. Top up at https://openrouter.ai/settings/credits (or drop
a valid `DEEPSEEK_API_KEY` into `.env` and recreate the gateway) to restore
full V4 Pro quality.

## [v2.1.1] — 2026-08-06

Incident fix: the platform said green but nothing answered. The DeepSeek V4
stack routed to a stale/invalid `DEEPSEEK_API_KEY` and LiteLLM's 900s timeout
made every CEO/leader call hang for minutes.

### Fixed

- **CEO chat / leader calls hanging**: DeepSeek V4 models (and the
  `assistant-leader` / `deepseek-leader` aliases) now route through
  **OpenRouter** (valid container key) with explicit per-model timeouts
  (120–180s) and a global `request_timeout: 300`; the webapp's gateway
  `timeout_s` is 120 so a dead upstream fails fast. Swap-back to direct
  DeepSeek is documented in the `config/litellm.yaml` header.
- **Execution-loop diagram never appeared**: `renderLoopDiagram` referenced
  an undefined `LOOPS` map (ReferenceError right after unhiding the panel);
  it now resolves the definition from `state.loops`.
- **Dashboard banners went to the wrong place**: "Open tasks" and "Review"
  now pre-filter the Tasks view to `needs_input` / `awaiting_approval`
  instead of opening the full list.
- **Tasks status dropdown was missing statuses**: `needs_input`, `checkout`
  and `publishing` were absent, so an applied filter could display as
  "All statuses".
- **Stale browser cache**: app.js cache-buster bumped to `?v=20260806c`.
- Console restarted on a fresh process (was up 5h through the broken-gateway
  era); all fixes browser-verified via CDP, 11 Python suites green.

## [v2.1.0] — 2026-08-06

Enterprise-grade console refactor: consolidated modules, an execution-loop
selector with animated flow diagrams, JARVIS-style voice for the CEO agent,
a pinned stable address, and the DeepSeek V4 model stack.

### Added

- **Execution-loop registry** (`loopeng/loops.py`): five orchestrations —
  `linear` (the legacy pipeline, unchanged and still the default),
  `plan_review` (approval gate before build), `swarm` (parallel workers that
  merge), `supervisor` (reflection feedback loop), `progressive`
  (milestone-by-milestone). The chosen loop is persisted per task (new
  `loop` column + migration) and threaded into the leader's plan directive —
  the verify-gate + approval safety contract holds for every strategy.
- **Loop selector UI**: the Tasks "New Task" card has a "Please choose…"
  execution-loop dropdown; picking a loop reveals an animated flow diagram
  (staggered pulsing stage dots, sliding arrows, glowing gates, breathing
  supervisor feedback loop — pure CSS keyframes, no library).
- **CEO agent voice** (`webapp/voice.py`): JARVIS-style spoken replies via
  `edge-tts` (default `en-GB-RyanNeural`, no cloud key), and speech-to-text
  through the gateway's OpenAI-compatible `/audio/transcriptions` endpoint.
  The CEO chat gains a mic + speak UI; clean degradation when TTS/STT is
  unavailable.
- **Cancel in-flight task**: a 🛑 Cancel button on any running task, backed
  by a cancel endpoint that rejects re-cancellation (409) and records a
  terminal `Cancelled by user.` result.
- New suites: `tests/test_loops`, `tests/test_voice`; `edge-tts` added to
  `requirements.txt`.

### Changed

- **DeepSeek V4 stack**: tier aliases in `loopeng/providers.py`
  (`CEO_LEADER_ALIAS` / `LEADER_ALIAS` / `REVIEWER_ALIAS` →
  `deepseek-v4-pro`; `SUBAGENT_ALIAS` → `deepseek-v4-flash`);
  `config/litellm.yaml` rewritten around V4 with fallbacks; project YAMLs
  pinned `leader: deepseek-v4-pro` / `worker: deepseek-v4-flash`;
  `platform.yaml` reviewer model defaulted to V4 Pro.
- **Console UX overhaul** (Material-UI-Soft-inspired theme, violet dropped):
  Live Feed, Memory, Assistant modules and the standalone New Task page
  removed; Models and Providers consolidated into a single Models view
  (execution-loop cards + model registry + provider cards); dashboard stat
  cards now drill down to the filtered task list on click; published-files
  list collapsed in the task row.
- **Stable address**: the console binds `127.0.0.1:8080` by default
  (`WEB_HOST`/`WEB_PORT` envs), with launchers `start-console.sh` /
  `start-console.cmd` (LAN `0.0.0.0:8080`) and `show-ip.cmd` (prints the
  current LAN IP). LAN DHCP changes — not the localhost URL — were the
  "changing IP" the console showed.
- Knowledge-graph canvas given a fixed pixel height so vis.js renders
  reliably (flex min-height containers collapse to 0 at creation).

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
