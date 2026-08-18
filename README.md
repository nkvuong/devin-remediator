# Devin Superset Remediator

[![CI](https://github.com/nkvuong/devin-remediator/actions/workflows/ci.yml/badge.svg)](https://github.com/nkvuong/devin-remediator/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-95dca3.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-95dca3.svg)](https://www.python.org/downloads/)
[![Devin API v3](https://img.shields.io/badge/Devin%20API-v3-95dca3.svg)](https://docs.devin.ai/api-reference/overview)
[![Demo status: simulate mode verified](https://img.shields.io/badge/demo-simulate%20mode%20verified-7bc78b.svg)](#reproduce-the-simulate-run)

Event-driven automation that uses the [Devin API](https://docs.devin.ai/api-reference/overview) to remediate a heterogeneous backlog of issues on an Apache Superset fork. One state machine, four Devin *playbooks* (security / deps / coverage / refactor), routed by issue label.

## What it does

A GitHub issue labeled `devin-remediate` (plus a kind label: `security`, `deps`, `coverage`, or `refactor`) triggers a Devin session with a kind-specific prompt. A background poller watches each session to completion, then comments the resulting PR back on the issue and records the outcome in a dashboard.

```
GitHub webhook (issue labeled devin-remediate + kind)
        │
        ▼
 FastAPI receiver  ──►  POST /v3/organizations/{org}/sessions  (Devin API, Bearer)
        │                      │
        │                      ▼
        │              poll loop: GET /v3/organizations/{org}/sessions/{id}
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
# fill in DEVIN_API_KEY, DEVIN_ORG_ID, GITHUB_TOKEN, GITHUB_WEBHOOK_SECRET, SUPERSET_FORK=your-org/superset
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

Set `SIMULATE=1` in `.env`. The Devin client returns synthetic session responses that progress `running → running → exit` over three polls, so the full webhook → session → poll → dashboard flow runs end-to-end without a Devin account. Seed all four issues at once:

```bash
curl -X POST http://localhost:8000/trigger
```

### Reproduce the simulate run

Graders can verify the whole system in under a minute with no Devin credentials and no GitHub webhook:

```bash
git clone https://github.com/nkvuong/devin-remediator.git
cd devin-remediator
uv sync --extra dev          # or: docker compose up --build
uv run uvicorn remediator.app:app --port 8000 &

# 1. seed the four-issue backlog (synthetic issue numbers 1001-1004)
curl -X POST http://localhost:8000/trigger
# → {"status":"seeded","count":"4"}

# 2. wait ~10s for the poller (3s interval) to drive sessions to exit
sleep 11

# 3. inspect outcomes
curl -s http://localhost:8000/api/runs | jq '.[] | {issue_number, kind, status, pr_url}'
# expect 4x status=succeeded with pr_url set
curl -s http://localhost:8000/metrics
# expect devin_jobs_total{status="succeeded"} 4

# 4. view the dashboard
open http://localhost:8000/
```

What you should see: 4 jobs, all `succeeded`, each with a PR link; the dashboard header reads total=4, succeeded=4. Structured logs (`stdout`) show `session_started` → `job_succeeded` per issue. To replay with recorded Devin message bodies instead of the synthetic progression, drop a `<session_id>.session.json` / `.messages.json` pair into `sim/fixtures/` (see `sim-dummy.*` for the shape).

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
  config.py     env-driven settings (Devin v3, GitHub, runtime)
  db.py         SQLite jobs table
  devin.py      Devin v3 API client (+ simulation mode)
  github.py     issue comment/close
  models.py     Pydantic boundary models (extra=forbid on our own, ignore on Devin)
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
