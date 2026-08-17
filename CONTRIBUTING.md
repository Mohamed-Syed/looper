# Contributing

Thanks for your interest. This document covers local setup, the conventions the
codebase follows, and how to extend the three things people most often want to
extend: models, projects and notification channels.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Offline end-to-end test — mock models, no tokens, no network. Must pass.
python -m tests.test_pipeline
```

Optional, for the full security gate and containerised stack:

```bash
pip install bandit semgrep
# Docker for deploy/docker-compose.yml
```

## Before opening a pull request

```bash
python -m tests.test_pipeline                 # end-to-end pipeline test
python -m tests.test_repo_pipeline            # repo-backed pipeline (local git)
python -m tests.test_security                 # security regression suite
python -m compileall -q loopeng cli.py tests  # syntax
bandit -c bandit.yaml -r loopeng cli.py scripts   # application code: expect 0 findings
```

`tests/test_security.py` encodes properties that must never regress (path
traversal, token redaction, the credential-host allow-list). If you touch
`harness/files.py`, `repo.py` or `integrations/`, run it and add a case.

Please also confirm you have not added: a vendor SDK dependency, a hardcoded
model name, real credentials, or anything under `data/`.

## Conventions

- **No vendor SDKs.** Runtime dependencies are `httpx` and `PyYAML`. All model
  access goes through `loopeng/gateway/`. A PR that imports `openai` or
  `anthropic` into the app will be asked to route through the gateway instead.
- **No hardcoded models.** Model identity belongs in `config/litellm.yaml` and is
  referenced by alias.
- **Dependency injection.** Agents receive a `Gateway` and a model alias; state
  receives a path. Avoid module-level globals so components stay testable.
- **Fail closed on gates.** If the security scanner errors, treat it as a finding
  — never as a pass.
- **Never lose a milestone.** Notifier implementations must fall back to console
  on failure rather than raising.
- Standard library style, type hints on public functions, comments explain *why*
  rather than *what*.

## How to add a model

Add an entry to `config/litellm.yaml`:

```yaml
model_list:
  - model_name: my-new-leader          # the alias agents reference
    litellm_params:
      model: provider/model-id
      api_key: os.environ/MY_PROVIDER_KEY
```

Optionally add it to a fallback chain under `router_settings.fallbacks`, then
reference the alias from a project. **No code change is required** — if one is,
that is a bug in the abstraction.

## How to add a project

Copy any file in `config/projects/`:

```yaml
id: project4
name: "Project 4"
leader: gpt-leader
worker: qwen-coder-local
worker_concurrency: 3
verify:
  - "pytest -q"
require_approval: true
```

There is no registry to update and no limit on the number of projects.

## How to add a notification channel

1. Implement `Notifier` from `loopeng/notify/base.py` (one method: `send`).
2. Fall back to `ConsoleNotifier` on transport failure.
3. Register it in `loopeng/notify/factory.py`.
4. Document its configuration keys in `config/platform.yaml` and `.env.example`.

## Adding a discovery source

`loopeng/discover.py` defines `DiscoverySource`. Implementations return claimed
tasks — schedules, webhooks and issue trackers all fit here. Note that
autonomous task *generation* is intentionally off by default; keep new sources
opt-in so the engine cannot run away.

## Project layout

```
cli.py                        entry point
config/                       all configuration — models, platform, projects
loopeng/
  daemon.py                   outer engine (heartbeat, discovery, dispatch)
  loop.py                     inner pipeline (TaskRunner)
  gateway/                    provider-agnostic model access
  agents/                     leader, worker, security
  harness/                    executor, file I/O, verification
  notify/                     notification channels
  integrations/github.py      GitHub PR creation (Milestone B)
  repo.py                     git checkout/commit/push for repo-backed projects
  state.py memory.py discover.py observability.py config.py models.py
scripts/
  run_real.py                 drive one task against a live model (greenfield)
  run_real_repo.py            drive one task against a live model + real repo
tests/
  test_pipeline.py            offline end-to-end test (greenfield)
  test_repo_pipeline.py       offline end-to-end test (repo-backed, real local git)
  test_security.py            security regression suite
deploy/                       Dockerfile, compose, systemd unit
docs/                         architecture and design record
```

## Security

Please report vulnerabilities privately through the repository's Security tab
rather than a public issue. See [`SECURITY.md`](SECURITY.md) for the threat
model and scope.

## License

Contributions are accepted under the [MIT License](LICENSE).
