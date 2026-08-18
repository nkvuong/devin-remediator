# Devin Superset Remediator

Event-driven automation that uses the [Devin API](https://docs.devin.ai/api-reference/overview) to remediate a heterogeneous backlog of issues on an Apache Superset fork. One state machine, four Devin *playbooks* (security / deps / coverage / refactor), routed by issue label.

## What it does

A GitHub issue labeled `devin-remediate` (plus a kind label: `security`, `deps`, `coverage`, or `refactor`) triggers a Devin session with a kind-specific prompt. A background poller watches each session to completion, then comments the resulting PR back on the issue and records the outcome in a dashboard.

```
GitHub webhook (issue labeled devin-remediate + kind)
        │
        ▼
 FastAPI receiver  ──►  POST /v1/sessions  (Devin API, Bearer token)
        │                      │
        │                      ▼
        │              poll loop: GET /v1/sessions/{id}
        │                      │
        ▼                      ▼
  SQLite jobs          comment PR link on issue + close
        │
        ▼
 /  (dashboard)   /metrics   /api/runs
```

## Why Devin (not Dependabot / a linter / a script)

- **Security (#CVE-2025-48912 pattern):** a Dependabot bump can't grep for every unsafe `sqlExpression` call site, parameterize each, and write per-site regression tests. Devin can.
- **Coverage:** a coverage tool reports gaps; Devin writes meaningful tests for the uncovered branches.
- **Refactor:** a linter flags violations; Devin fixes them across files and re-runs tests.
- **Deps:** a human ignores transitive ESM-resolution breaks until CI is red; Devin reproduces, pins, verifies the build.

One system handles all four because the *playbook* varies per kind, not the plumbing.

## Run it

### 1. Configure

```bash
cp .env.example .env
# fill in DEVIN_API_TOKEN, GITHUB_TOKEN, GITHUB_WEBHOOK_SECRET, SUPerset_FORK=your-org/superset
```

### 2. Create the backlog in your Superset fork

```bash
# requires `gh auth` against your fork
python scripts/create_issues.py --repo your-org/superset
# then label each issue with `devin-remediate` + the appropriate kind label
```

The issue definitions live in [`issues.json`](./issues.json) — four real Superset findings, one per kind.

### 3. Start the service

```bash
docker compose up --build
# API + dashboard at http://localhost:8000
```

### 4. Wire the webhook

In your fork: **Settings → Webhooks → Add webhook**
- Payload URL: `https://<your-host>/webhook/github`
- Content type: `application/json`
- Secret: the value of `GITHUB_WEBHOOK_SECRET`
- Events: **Issues**

Label an issue `devin-remediate` (+ `security`/`deps`/`coverage`/`refactor`) and watch the dashboard.

## Simulate (no Devin token needed)

Set `SIMULATE=1` in `.env`. The Devin client returns recorded/synthetic session responses from `sim/fixtures/`, so the full webhook → session → poll → dashboard flow runs end-to-end without a Devin account. Seed all four issues at once:

```bash
curl -X POST http://localhost:8000/trigger
```

## Observability

- **Dashboard** (`/`): per-issue status, session id, PR link, files changed, timing. Header counters: total / pending / running / succeeded / failed.
- **`/metrics`**: Prometheus text — `devin_jobs_total{status="..."}`.
- **`/api/runs`**: JSON of every job for downstream tooling.
- **Logs**: `structlog` JSON lines keyed by `issue_number`, `session_id`, `kind`.

The answer to *"if I were an engineering leader, how would I know this is working?"* is the dashboard header + the per-kind success column: *N of M labeled issues produced a passing PR within median X minutes, broken down by issue type.*

## Repository layout

```
src/remediator/
  app.py        FastAPI: webhook, dashboard, metrics, manual trigger
  config.py     env-driven settings
  db.py         SQLite jobs table
  devin.py      Devin API client (+ simulation mode)
  github.py     issue comment/close
  poller.py     background session monitor
  prompts.py    per-kind prompt templates (the playbooks)
  webhooks.py   GitHub HMAC verification
issues.json     the four-issue backlog fixture
scripts/create_issues.py   seed the fork from issues.json via `gh`
sim/fixtures/   recorded Devin responses for simulation mode
```

## Next steps (real engagement)

- Multi-repo routing (one remediator, many forks).
- Slack/Linear triggers alongside the GitHub webhook.
- Sandbox-and-verify: run Devin's PR branch in CI before reporting success.
- Per-kind SLOs and alerting on the failure rate.
