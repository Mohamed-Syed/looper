# Looper — Continuation File (self-contained handoff prompt)

> **Latest commit:** v2.4.2 — `0e84386` on `main` (== origin/main, worktree clean).
> Paste this file's content as the opening prompt of the next session to resume
> with full context. Authoritative docs: `docs/ENTERPRISE_PLAN_AUTONOMOUS_AI.md`
> (Section 9 = where we left off, Section 13 = implementation log) and
> `CHANGELOG.md` (Keep a Changelog + SemVer).

## Mission
Keep the Looper autonomous-coding platform (github.com/Mohamed-Syed/looper)
all-green and provable: 12 Python test suites, Cypress E2E, node --check, and
real-Chrome verification of every UI change. Push to `main` after each round
(the user's standing rule: docs current, worktree clean, HEAD == origin/main).

## Where we are (2026-08-06)
The console is production-grade local. Task #10000003 (the original stuck-task
demand) completed the FULL autonomous loop (plan → build → verify PASS →
secure 0 findings → review → user approval → publish) with zero hand-holding.
All 7 queued tasks are published; the queue is empty. The GitHub-issues
discovery source is enabled (LOOPER_GH_ISSUES_REPO=Mohamed-Syed/looper in
.env); repo issue #1 is a Dependabot PR and is correctly ignored — when real
issues are opened, the engine imports them as `gh-<n>` tasks automatically.

## Recent rounds (v2.3.0 → v2.4.2, full detail in plan §13)
- **v2.3.0 auth** — sign-in page fronts the console (username + password ON by
  default; LOOPER_USERNAME/LOOPER_PASSWORD/LOOPER_SECRET; random password
  persisted to gitignored file if unset; LOOPER_AUTH_DISABLED=1 escape hatch;
  legacy bearer token still accepted). Session cookie `looper_session` (signed
  3-part). Fixed a real bug: an UNSET bearer token used to open the gate —
  the token branch now requires a configured token.
- **v2.3.1** — killed the sidebar dead zone (nav now directly under the brand;
  absorbs middle space, scrolls on short screens; engine block pinned).
- **v2.4.0** — roadmap items 3+4: GitHubIssuesSource (stable `gh-<n>` ids,
  PRs skipped, asyncio.to_thread + per-source failure isolation) and
  ```edit:path blocks (### REPLACE / ### WITH, exact-match, failures surfaced,
  LF line endings + CRLF fallback). New tests/test_discover.py.
- **v2.4.1** — removed the unrequested SYSTEM STATUS card + NAVIGATION caption
  (user: "I didn't told you to add this, why did you add? remove that");
  ENGINE panel is a proper card; footer = user row + compact controls row.
- **v2.4.2** — dashboard's bulky Engine card removed ("feels messy"); engine
  status is a compact pill in the topbar top-right (dot + "engine running · N
  in-flight", 5 s poll); sidebar ENGINE panel stays as the Start/Stop control.

## Credentials & environment (NEVER print values; .env is gitignored)
- Sign-in: username `admin`, password in .env (`LOOPER_PASSWORD`) — first
  start may have generated one to data/.admin-password.
- LiteLLM gateway = docker container `looper-gateway` :4000; config is
  BIND-MOUNTED from repo `config/` → edit `config/litellm.yaml` then
  `docker restart looper-gateway`; container's BAKED keys are the valid ones
  (host .env keys are stale). OpenRouter credits are EXHAUSTED (402) —
  `:free` routes carry the workload; the CEO alias is the flash tier
  (deepseek-v4-flash) for snappy replies; ~4.2 s floor is free-tier latency.
- Engine is IN-MEMORY: after every console restart, `POST /api/engine/start`
  (with a session cookie) — GET /api/engine/status is NOT a route.

## Canonical commands
- Python suites (NEVER bare pytest — data/outputs recursion):
  `python -m tests.<suite>` for the 12 modules (test_approval_modes, test_ceo,
  test_config, test_discover, test_harness, test_loops, test_pipeline,
  test_repo_pipeline, test_security, test_voice, test_webapp, test_webapp_auth).
- Cypress: `npx cypress run --browser chrome` (7 specs / 19 tests incl.
  auth.cy.js; every spec signs in via the real login endpoint in
  cypress/support/e2e.js).
- `node --check webapp/static/app.js` after any app.js edit.
- Windows/MSYS quirks: curl `-o /dev/null` exits 23 (write real files);
  hidden console via `powershell Start-Process -WindowStyle Hidden`; CDP needs
  NATIVE CHROME_PATH; scratch files live in a TEMP SUBDIR (hermes-verify-*),
  deleted after — 0 strays in TEMP root (test_security globs it).
- CDP browser verification: `scripts` of the Constellation repo
  (C:\Users\USERNAME\Claude\Code\constellation\scripts\cdp-browser.mjs),
  flow = array of {"act":"goto"|"sleep"|"eval"}. vision_analyze is UNAVAILABLE
  — evidence = CDP innerText/console, never screenshots.
- Cache-buster: bump `app.js?v=` in index.html after every app.js change
  (current: v=20260806p).

## Console UX preferences (user-locked, do not regress)
- CEO voice MUST be JARVIS-style en-GB-RyanNeural (edge-tts, conversational
  rate/pitch) — "standard TTS" was rejected. CEO replies snappy (flash tier).
- ChatGPT-style dotted-globe orb during voice (speaking AND listening).
- Nav icons at the bottom of the sidebar; logo loop-arrow spins slow (6 s).
- Every summary/stat card must drill down (clickable). UI judged by FEEL in a
  real browser, one finding at a time, each fix committed before the next;
  rejects "it should work" without proof — verify in a live browser (CDP).
- Do NOT add unrequested elements (a status card added to fill a gap was
  ordered removed). Prefer moving/cleaning over inventing.

## Test/verification status (as of v2.4.2)
- 12/12 Python suites green (incl. test_discover); Cypress 19/19; node --check
  clean; console healthy (healthz 200); engine running; TEMP root 0 strays.
- KNOWN DETECTOR GAP: the turn-boundary verification gate re-lists deleted
  temp artifacts forever and doesn't recognize `python -m tests.<suite>` /
  node Cypress as canonical — treat "No canonical test/lint/build command was
  detected" as a detector limitation. Evidence policy: one fresh consolidated
  ad-hoc script per round in a temp subdir (hermes-verify-*), run, deleted.
  GitHub Actions CI (12 suites + Cypress on push) offered as the permanent fix
  — user has NOT green-lit it yet; don't add it unasked.

## Next candidates (user's call; nothing queued in the platform)
1. GitHub Actions CI workflow (proposed, awaiting go-ahead) — makes the
   verification gate permanently satisfied.
2. Paid/frontier leader (Claude/GPT/Gemini) — one config line; needs user keys.
3. Phase 1 cloud (GCP GPU) — deferred; needs connector + project ID + cost
   approval.
4. Notion discovery adapter — same seam as GitHubIssuesSource.
5. Continue the UI polish loop on user screenshots (current active thread).
