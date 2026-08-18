from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import aiosqlite
import structlog
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import TypeAdapter

from remediator.config import settings
from remediator.db import (
    all_jobs,
    connect,
    get_job,
    mark_failed,
    reset_to_running,
    set_session,
    upsert_pending,
)
from remediator.devin import DevinClient
from remediator.github import GitHubClient
from remediator.models import (
    GitHubWebhookPayload,
    IssueFixture,
    ManualTriggerPayload,
    ResumePayload,
)
from remediator.poller import run_poller
from remediator.prompts import render_prompt
from remediator.webhooks import verify_github_signature

structlog.configure(processors=[structlog.processors.JSONRenderer()])
log = structlog.get_logger()

ISSUES_FIXTURE = Path(__file__).resolve().parent.parent.parent / "issues.json"
TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "templates"
_fixtures_adapter: TypeAdapter[list[IssueFixture]] = TypeAdapter(list[IssueFixture])

SIM_ISSUE_NUMBER_BASE = 1000

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
)


@dataclass
class AppState:
    """Shared resources owned by the lifespan, exposed via app.state."""

    db: aiosqlite.Connection
    devin: DevinClient
    gh: GitHubClient
    bg_tasks: set[asyncio.Task[None]]


def _state(request: Request) -> AppState:
    return request.app.state.remediator


def _spawn(state: AppState, coro: Coroutine[None, None, None]) -> asyncio.Task[None]:
    task = asyncio.create_task(coro)
    state.bg_tasks.add(task)
    task.add_done_callback(state.bg_tasks.discard)
    return task


@asynccontextmanager
async def lifespan(app: FastAPI):
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    db = await connect(settings.db_path)
    devin = DevinClient(settings)
    gh = GitHubClient(settings)
    await devin.start()
    await gh.start()
    state = AppState(db=db, devin=devin, gh=gh, bg_tasks=set())
    app.state.remediator = state
    poller_task = asyncio.create_task(run_poller(db, devin, gh, settings))
    log.info("startup", simulate=settings.simulate, fork=settings.superset_fork)
    try:
        yield
    finally:
        poller_task.cancel()
        for t in list(state.bg_tasks):
            t.cancel()
        await asyncio.gather(poller_task, return_exceptions=True)
        if state.bg_tasks:
            await asyncio.gather(*state.bg_tasks, return_exceptions=True)
        await devin.close()
        await gh.close()
        await db.close()


app = FastAPI(title="Devin Superset Remediator", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics(request: Request) -> str:
    state = _state(request)
    jobs = await all_jobs(state.db)
    counts = Counter(j["status"] for j in jobs)
    lines = [
        "# HELP devin_jobs Count of remediation jobs by status",
        "# TYPE devin_jobs gauge",
    ]
    for status, n in counts.items():
        lines.append(f'devin_jobs{{status="{status}"}} {n}')
    return "\n".join(lines) + "\n"


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> str:
    state = _state(request)
    jobs = await all_jobs(state.db)
    stats = _stats(jobs)
    tpl = _env.get_template("dashboard.html")
    return tpl.render(rows=jobs, stats=stats, fork=settings.superset_fork)


def _stats(jobs: list[aiosqlite.Row]) -> dict[str, int]:
    c: dict[str, int] = Counter(j["status"] for j in jobs)
    c["total"] = len(jobs)
    return c


@app.get("/api/runs", response_class=JSONResponse)
async def api_runs(request: Request) -> list[dict[str, object]]:
    state = _state(request)
    jobs = await all_jobs(state.db)
    return [dict(j) for j in jobs]


@app.post("/webhook/github")
async def github_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
    x_github_event: str | None = Header(default=None),
) -> dict[str, str]:
    state = _state(request)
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

    # For `labeled`, only act when the added label IS devin-remediate (avoids
    # re-entry when an unrelated label is added to an already-tracked issue).
    if payload.action == "labeled" and (
        payload.label is None or payload.label.name != "devin-remediate"
    ):
        return {"status": "ignored"}

    kind = next(
        (lbl for lbl in labels if lbl in {"security", "deps", "coverage", "refactor", "bug"}), None
    )
    if kind is None:
        return {"status": "ignored_no_kind"}

    created = await upsert_pending(state.db, issue_number=issue.number, kind=kind)
    if not created:
        return {"status": "duplicate"}

    _spawn(
        state,
        _start_session(
            state=state,
            issue_number=issue.number,
            kind=kind,
            title=issue.title,
            body=issue.body or "",
        ),
    )
    log.info("webhook_enqueued", issue_number=issue.number, kind=kind)
    return {"status": "enqueued", "issue": str(issue.number), "kind": kind}


@app.post("/trigger")
async def manual_trigger(request: Request) -> dict[str, str]:
    """Seed all issues from issues.json. Use the webhook or /trigger-issue for single issues."""
    state = _state(request)
    seeded = await _seed_from_fixture(state)
    return {"status": "seeded", "count": str(seeded)}


@app.post("/trigger-issue")
async def manual_trigger_issue(payload: ManualTriggerPayload, request: Request) -> dict[str, str]:
    state = _state(request)
    created = await upsert_pending(state.db, issue_number=payload.issue_number, kind=payload.kind)
    if not created:
        return {"status": "duplicate"}
    _spawn(
        state,
        _start_session(
            state=state,
            issue_number=payload.issue_number,
            kind=payload.kind,
            title=payload.title,
            body=payload.body,
        ),
    )
    return {"status": "enqueued", "issue": str(payload.issue_number), "kind": payload.kind}


@app.post("/resume")
async def resume_session(payload: ResumePayload, request: Request) -> dict[str, str]:
    """Unblock a suspended Devin session by sending a user message into it."""
    state = _state(request)
    job = await get_job(state.db, issue_number=payload.issue_number)
    if job is None:
        raise HTTPException(status_code=404, detail="issue not found")
    if not job["session_id"]:
        raise HTTPException(status_code=409, detail="no session to resume")
    await state.devin.send_message(job["session_id"], payload.message)
    await reset_to_running(state.db, issue_number=payload.issue_number)
    await state.gh.comment_on_issue(
        payload.issue_number, f"Resume message sent to Devin: {payload.message}"
    )
    log.info("session_resumed", issue_number=payload.issue_number, session_id=job["session_id"])
    return {"status": "resumed", "issue": str(payload.issue_number)}


@app.get("/api/runs/{issue_number}/messages", response_class=JSONResponse)
async def session_messages(issue_number: int, request: Request) -> list[dict[str, object]]:
    """Return Devin session messages for a job (the reasoning trail)."""
    state = _state(request)
    job = await get_job(state.db, issue_number=issue_number)
    if job is None:
        raise HTTPException(status_code=404, detail="issue not found")
    if not job["session_id"]:
        raise HTTPException(status_code=409, detail="no session")
    messages = await state.devin.get_messages(job["session_id"])
    return [m.model_dump() for m in messages]


async def _seed_from_fixture(state: AppState) -> int:
    fixtures = _fixtures_adapter.validate_python(json.loads(ISSUES_FIXTURE.read_text()))
    count = 0
    for i, item in enumerate(fixtures, start=1):
        issue_number = SIM_ISSUE_NUMBER_BASE + i
        if await upsert_pending(state.db, issue_number=issue_number, kind=item.kind):
            _spawn(
                state,
                _start_session(
                    state=state,
                    issue_number=issue_number,
                    kind=item.kind,
                    title=item.title,
                    body=item.body,
                ),
            )
            count += 1
    return count


async def _start_session(
    *, state: AppState, issue_number: int, kind: str, title: str, body: str
) -> None:
    try:
        prompt = render_prompt(
            kind,
            fork=settings.superset_fork,
            branch=settings.superset_default_branch,
            issue_number=issue_number,
            title=title,
            body=body,
        )
        session = await state.devin.create_session(prompt)
        await set_session(state.db, issue_number=issue_number, session_id=session.session_id)
        await state.gh.comment_on_issue(
            issue_number,
            f"Devin session started: {session.url or session.session_id} (kind: {kind}).",
        )
        log.info(
            "session_started", issue_number=issue_number, session_id=session.session_id, kind=kind
        )
    except Exception as exc:
        log.exception("session_start_failed", issue_number=issue_number, error=str(exc))
        await mark_failed(state.db, issue_number=issue_number, error=str(exc))
        await state.gh.comment_on_issue(issue_number, f"Failed to start Devin session: `{exc}`")
