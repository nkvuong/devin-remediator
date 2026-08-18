from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
import structlog
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import TypeAdapter

from remediator.config import settings
from remediator.db import all_jobs, connect, set_session, upsert_pending
from remediator.devin import DevinClient
from remediator.github import GitHubClient
from remediator.models import GitHubWebhookPayload, IssueFixture, ManualTriggerPayload
from remediator.poller import run_poller
from remediator.prompts import render_prompt
from remediator.webhooks import verify_github_signature

structlog.configure(processors=[structlog.processors.JSONRenderer()])
log = structlog.get_logger()

ISSUES_FIXTURE = Path(__file__).resolve().parent.parent.parent / "issues.json"
TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "templates"
_fixtures_adapter: TypeAdapter[list[IssueFixture]] = TypeAdapter(list[IssueFixture])

# Module-level shared state, initialized in lifespan.
db: aiosqlite.Connection
devin: DevinClient
gh: GitHubClient
# Hold strong refs to fire-and-forget tasks so the GC doesn't cancel them mid-flight.
_bg_tasks: set[asyncio.Task[None]] = set()


def _spawn(coro):
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, devin, gh
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    db = await connect(settings.db_path)
    devin = DevinClient(settings)
    gh = GitHubClient(settings)
    poller_task = asyncio.create_task(run_poller(db, devin, gh, settings))
    log.info("startup", simulate=settings.simulate, fork=settings.superset_fork)
    try:
        yield
    finally:
        poller_task.cancel()
        await db.close()


app = FastAPI(title="Devin Superset Remediator", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> str:
    jobs = await all_jobs(db)
    counts: dict[str, int] = {}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    lines = [
        "# HELP devin_jobs_total Count of remediation jobs by status",
        "# TYPE devin_jobs_total gauge",
    ]
    for status, n in counts.items():
        lines.append(f'devin_jobs_total{{status="{status}"}} {n}')
    lines.append(f'devin_jobs_total{{status="total"}} {len(jobs)}')
    return "\n".join(lines) + "\n"


@app.get("/", response_class=HTMLResponse)
async def dashboard() -> str:
    jobs = await all_jobs(db)
    tpl = (TEMPLATES_DIR / "dashboard.html").read_text()
    rows_html = []
    for j in jobs:
        rows_html.append(
            "<tr>"
            f"<td><a href='https://github.com/{settings.superset_fork}/issues/{j['issue_number']}'>#{j['issue_number']}</a></td>"
            f"<td><span class='kind'>{j['kind']}</span></td>"
            f"<td><span class='status {j['status']}'>{j['status']}</span></td>"
            f"<td>{j['session_id'] or '-'}</td>"
            f"<td>{_pr_link(j['pr_url'])}</td>"
            f"<td>{j['started_at'] or '-'}</td>"
            f"<td>{j['finished_at'] or '-'}</td>"
            "</tr>"
        )
    stats = _stats(jobs)
    return tpl.replace("{{ROWS}}", "\n".join(rows_html)).replace("{{STATS}}", stats)


def _pr_link(url: str | None) -> str:
    if not url:
        return "-"
    return f"<a href='{url}'>PR</a>"


def _stats(jobs: list[aiosqlite.Row]) -> str:
    total = len(jobs)
    succeeded = sum(1 for j in jobs if j["status"] == "succeeded")
    failed = sum(1 for j in jobs if j["status"] == "failed")
    running = sum(1 for j in jobs if j["status"] == "running")
    pending = sum(1 for j in jobs if j["status"] == "pending")
    suspended = sum(1 for j in jobs if j["status"] == "suspended")
    return (
        f"<div class='stats'>"
        f"<div><b>{total}</b><span>total</span></div>"
        f"<div><b>{pending}</b><span>pending</span></div>"
        f"<div><b>{running}</b><span>running</span></div>"
        f"<div class='ok'><b>{succeeded}</b><span>succeeded</span></div>"
        f"<div class='bad'><b>{failed}</b><span>failed</span></div>"
        f"<div><b>{suspended}</b><span>suspended</span></div>"
        f"</div>"
    )


@app.get("/api/runs", response_class=JSONResponse)
async def api_runs() -> list[dict[str, object]]:
    jobs = await all_jobs(db)
    return [dict(j) for j in jobs]


@app.post("/webhook/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
) -> dict[str, str]:
    body = await request.body()
    if not verify_github_signature(settings, body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="invalid signature")
    if x_github_event != "issues":
        return {"status": "ignored"}

    payload = GitHubWebhookPayload.model_validate(json.loads(body))
    issue = payload.issue
    labels = {label.name for label in issue.labels}
    if "devin-remediate" not in labels or payload.action not in {"labeled", "opened", "reopened"}:
        return {"status": "ignored"}

    kind = next(
        (lbl for lbl in labels if lbl in {"security", "deps", "coverage", "refactor"}), None
    )
    if kind is None:
        return {"status": "ignored_no_kind"}

    created = await upsert_pending(db, issue_number=issue.number, kind=kind)
    if not created:
        return {"status": "duplicate"}

    _spawn(
        _start_session(
            issue_number=issue.number, kind=kind, title=issue.title, body=issue.body or ""
        )
    )
    log.info("webhook_enqueued", issue_number=issue.number, kind=kind)
    return {"status": "enqueued", "issue": str(issue.number), "kind": kind}


@app.post("/trigger")
async def manual_trigger() -> dict[str, str]:
    """Seed all issues from issues.json. Use the webhook or /trigger-issue for single issues."""
    seeded = await _seed_from_fixture()
    return {"status": "seeded", "count": str(seeded)}


@app.post("/trigger-issue")
async def manual_trigger_issue(payload: ManualTriggerPayload) -> dict[str, str]:
    created = await upsert_pending(db, issue_number=payload.issue_number, kind=payload.kind)
    if not created:
        return {"status": "duplicate"}
    _spawn(
        _start_session(
            issue_number=payload.issue_number,
            kind=payload.kind,
            title=payload.title,
            body=payload.body,
        )
    )
    return {"status": "enqueued", "issue": str(payload.issue_number), "kind": payload.kind}


async def _seed_from_fixture() -> int:
    fixtures = _fixtures_adapter.validate_python(json.loads(ISSUES_FIXTURE.read_text()))
    count = 0
    for i, item in enumerate(fixtures, start=1):
        issue_number = 1000 + i  # synthetic issue numbers for sim
        if await upsert_pending(db, issue_number=issue_number, kind=item.kind):
            _spawn(
                _start_session(
                    issue_number=issue_number, kind=item.kind, title=item.title, body=item.body
                )
            )
            count += 1
    return count


async def _start_session(*, issue_number: int, kind: str, title: str, body: str) -> None:
    try:
        prompt = render_prompt(
            kind,
            fork=settings.superset_fork,
            branch=settings.superset_default_branch,
            issue_number=issue_number,
            title=title,
            body=body,
        )
        session = await devin.create_session(prompt)
        await set_session(db, issue_number=issue_number, session_id=session.session_id)
        await gh.comment_on_issue(
            issue_number,
            f"Devin session started: {session.url or session.session_id} (kind: {kind}).",
        )
        log.info(
            "session_started", issue_number=issue_number, session_id=session.session_id, kind=kind
        )
    except Exception as exc:
        log.exception("session_start_failed", issue_number=issue_number, error=str(exc))
