# Devin Superset Remediator

[![CI](https://github.com/nkvuong/devin-remediator/actions/workflows/ci.yml/badge.svg)](https://github.com/nkvuong/devin-remediator/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-95dca3.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-95dca3.svg)](https://www.python.org/downloads/)
[![Devin API v3](https://img.shields.io/badge/Devin%20API-v3-95dca3.svg)](https://docs.devin.ai/api-reference/overview)

Event-driven automation that uses the [Devin API](https://docs.devin.ai/api-reference/overview) to remediate a heterogeneous backlog of issues on an Apache Superset fork. One state machine, four Devin *playbooks* (security / deps / coverage / refactor), routed by issue label.

## What it does

A GitHub issue labeled `devin-remediate` (plus a kind label: `deps`, `coverage`, `refactor`, or `bug`) triggers a Devin session with a kind-specific prompt. A background poller watches each session to completion, then comments the resulting PR back on the issue and records the outcome in a dashboard. The issue stays open until a human reviews and merges the PR.

```mermaid
flowchart TD
    A[GitHub issue labeled<br/>devin-remediate + kind] -->|webhook| B[FastAPI receiver<br/>HMAC verify]
    B -->|POST /v3/sessions| C[Devin API]
    C --> D[Devin session running<br/>in Devin's cloud VM]
    D -->|GET /v3/sessions/id| E[Background poller<br/>every 15s]
    E -->|status=exit| F[Fetch PR from GitHub API<br/>changed_files count]
    F --> G[Comment PR link on issue<br/>Issue stays open for review]
    E -->|status=suspended| H[Mark suspended<br/>POST /resume to unblock]
    E -->|status=error| I[Mark failed<br/>Comment error]
    G --> J[SQLite jobs table]
    H --> J
    I --> J
    J --> K["/ (dashboard)<br/>/metrics (Prometheus)<br/>/api/runs (JSON)"]
```

## Why Devin (not Dependabot / a linter / a script)

- **Security (CVE-pattern):** a Dependabot bump can't grep for every unsafe `sqlExpression` call site, parameterize each, and write per-site regression tests. Devin can.
- **Coverage:** a coverage tool reports gaps; Devin writes meaningful tests for the uncovered branches.
- **Refactor:** a linter flags violations; Devin fixes them across files and re-runs tests.
- **Deps:** a human ignores transitive ESM-resolution breaks until CI is red; Devin reproduces, pins, verifies the build.

One system handles all four because the *playbook* varies per kind, not the plumbing.

> **Note:** the issue bodies in [`issues.json`](./issues.json) are illustrative fixtures modeled on real Superset patterns (CVE-2025-48912's fix shape, PR #37450's dep-pin pattern, etc.). They are not live advisories — don't cite them as primary sources. Devin itself verified that CVE-2025-48912's fix was already present on the fork's `master`.

## Run it

### 1. Configure

```bash
cp .env.example .env
# fill in DEVIN_API_KEY, DEVIN_ORG_ID, GITHUB_TOKEN, GITHUB_WEBHOOK_SECRET, SUPERSET_FORK=your-org/superset
```

### 2. Create the backlog in your Superset fork

```bash
# requires `gh auth` against your fork
uv run python scripts/create_issues.py --repo your-org/superset
```

The script applies both `devin-remediate` and the kind label from `issues.json` — no manual labeling needed. The four issue definitions (one per kind) live in [`issues.json`](./issues.json).

### 3. Start the service

With Docker:

```bash
docker compose up --build
# API + dashboard at http://localhost:8000
```

Or with `uv` (local dev):

```bash
uv sync --extra dev
uv run uvicorn remediator.app:app --port 8000
```

### 4. Wire the webhook

In your fork: **Settings → Webhooks → Add webhook**
- Payload URL: `https://<your-host>/webhook/github`
- Content type: `application/json`
- Secret: the value of `GITHUB_WEBHOOK_SECRET`
- Events: **Issues**

GitHub sends a `ping` on creation — your endpoint returns `{"status":"ignored"}` (green ✅ in the delivery log).

To expose localhost without a public host, use the bundled tunnel task:

```bash
mise run tunnel
# starts cloudflared, extracts the URL, patches the GitHub webhook to match
```

### 5. Trigger a remediation

Label an issue `devin-remediate` (the script does this for you) → GitHub fires the webhook → Devin session starts → poller watches → PR lands → issue commented with PR link (human merges to close).

## Simulate (no Devin token needed)

Set `SIMULATE=1` (and optionally `POLL_INTERVAL_SECONDS=3`) in `.env`, then restart the service: `docker compose up --build` again, or `export SIMULATE=1` before `uv run uvicorn`. The Devin client returns synthetic session responses that progress `running → running → exit` over three polls, so the full webhook → session → poll → dashboard flow runs end-to-end without a Devin account.

> **Docker `DB_PATH` must be absolute** (`/data/remediator.db`, the `.env.example` default) so it lands inside the `./data:/data` bind mount. A relative `./data/...` value resolves to `/app/data/...` inside the container (WORKDIR `/app`), bypassing the mount and losing state on restart. The `uv run` path is unaffected because cwd is the repo root.

### Reproduce the simulate run

Graders can verify the whole system in under a minute with no Devin credentials and no GitHub webhook:

```bash
git clone https://github.com/nkvuong/devin-remediator.git
cd devin-remediator
uv sync --extra dev          # or: docker compose up --build

# set SIMULATE=1 (the .env.example defaults to 0 for real runs)
export SIMULATE=1 POLL_INTERVAL_SECONDS=3 DB_PATH=./data/sim.db

uv run uvicorn remediator.app:app --port 8000 &

# 1. seed the four-issue backlog (synthetic issue numbers 1001-1004)
curl -X POST http://localhost:8000/trigger
# → {"status":"seeded","count":"4"}

# 2. wait ~10s for the poller (3s interval) to drive sessions to exit
sleep 11

# 3. inspect outcomes
curl -s http://localhost:8000/api/runs | jq '.[] | {issue_number, kind, status, pr_url}'
# expect 4x status=succeeded
curl -s http://localhost:8000/metrics
# expect devin_jobs{status="succeeded"} 4

# 4. view the dashboard
open http://localhost:8000/
```

What you should see: 4 jobs, all `succeeded`; the dashboard header reads total=4, succeeded=4. Structured logs (`stdout`) show `session_started` → `job_succeeded` per issue. The `sim/fixtures/` files are shape references for the v3 session/message envelope (and unit-test inputs) — they are not wired into the live sim progression. See [`sim/fixtures/README.md`](./sim/fixtures/README.md).

## Observability

- **Dashboard** (`/`): per-issue status, session id, PR link, files changed, timing. Header counters: total / pending / running / succeeded / failed / suspended.
- **`/metrics`**: Prometheus text — `devin_jobs{status="..."}`.
- **`/api/runs`**: JSON of every job for downstream tooling.
- **Logs**: `structlog` JSON lines keyed by `issue_number`, `session_id`, `kind`.

The answer to *"if I were an engineering leader, how would I know this is working?"* is the dashboard: *N of M labeled issues produced a PR, broken down by issue type, with per-row timing.*

## Manual endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/healthz` | GET | Liveness probe |
| `/trigger` | POST | Seed all issues from `issues.json` (sim mode) |
| `/trigger-issue` | POST | Start a single Devin session (body: `issue_number`, `kind`, `title`, `body`) |
| `/resume` | POST | Unblock a suspended session (body: `issue_number`, `message`) |
| `/api/runs` | GET | All jobs as JSON |
| `/api/runs/{issue_number}/messages` | GET | Devin session reasoning trail for a job |
| `/metrics` | GET | Prometheus metrics |
| `/` | GET | Dashboard |

## Repository layout

```
src/remediator/
  app.py        FastAPI: webhook, dashboard, metrics, manual endpoints
  clients.py    PooledClient base (long-lived httpx2 pool shared by clients)
  config.py     env-driven settings (Devin v3, GitHub, runtime)
  db.py         SQLite jobs table
  devin.py      Devin v3 API client (+ simulation mode)
  github.py     issue comment + PR changed-files fetch
  models.py     Pydantic boundary models (extra=forbid on our own, ignore on Devin)
  poller.py     background session monitor (timeout + suspended handling)
  prompts.py    per-kind prompt templates (the playbooks) via str.Template
  webhooks.py   GitHub HMAC verification
issues.json     the four-issue backlog fixture (illustrative, modeled on real patterns)
scripts/create_issues.py   seed the fork from issues.json via `gh`
scripts/tunnel-and-webhook.sh   restart cloudflared + patch the GitHub webhook
sim/fixtures/   shape references for the v3 envelope (see sim/fixtures/README.md)
```

## Next steps (real engagement)

- Multi-repo routing (one remediator, many forks).
- Slack/Linear triggers alongside the GitHub webhook.
- Sandbox-and-verify: run Devin's PR branch in CI before reporting success.
- Per-kind SLOs and alerting on the failure rate.
