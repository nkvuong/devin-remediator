from __future__ import annotations

import asyncio

import aiosqlite
import structlog

from remediator.config import Settings
from remediator.db import finish_job, running_jobs
from remediator.devin import DevinClient
from remediator.github import GitHubClient
from remediator.models import SessionStatus

log = structlog.get_logger()


def _classify(status: SessionStatus) -> str:
    """Map Devin v3 session status to a job outcome.

    v3 statuses: running, exit, error, suspended.
    """
    match status.status:
        case "exit":
            return "succeeded"
        case "error":
            return "failed"
        case "suspended":
            return "suspended"
        case _:
            return "running"


async def _finalize(
    db: aiosqlite.Connection,
    gh: GitHubClient,
    *,
    issue_number: int,
    outcome: str,
    status: SessionStatus,
) -> None:
    pr_url = status.url
    await finish_job(
        db,
        issue_number=issue_number,
        status=outcome,
        pr_url=pr_url,
        tests_pass=(outcome == "succeeded"),
    )
    if outcome == "succeeded":
        body = f"Devin finished remediation.\n\nPR: {pr_url or '(see session)'}"
        await gh.comment_on_issue(issue_number, body)
        log.info("job_succeeded", issue_number=issue_number, pr_url=pr_url)
    elif outcome == "suspended":
        await gh.comment_on_issue(
            issue_number, "Devin is suspended and awaiting input. See the session URL."
        )
        log.warning("job_suspended", issue_number=issue_number)
    else:
        await gh.comment_on_issue(
            issue_number, f"Devin session ended with status `{status.status}`."
        )
        log.warning("job_failed", issue_number=issue_number, status=status.status)


async def poll_once(
    db: aiosqlite.Connection, devin: DevinClient, gh: GitHubClient, settings: Settings
) -> None:
    jobs = await running_jobs(db)
    for row in jobs:
        session_id = row["session_id"]
        issue_number = row["issue_number"]
        try:
            status = await devin.get_session(session_id)
        except Exception as exc:
            log.exception("poll_error", issue_number=issue_number, error=str(exc))
            continue
        outcome = _classify(status)
        if outcome == "running":
            continue
        await _finalize(db, gh, issue_number=issue_number, outcome=outcome, status=status)


async def run_poller(
    db: aiosqlite.Connection, devin: DevinClient, gh: GitHubClient, settings: Settings
) -> None:
    log.info("poller_started", interval=settings.poll_interval_seconds, simulate=settings.simulate)
    while True:
        try:
            await poll_once(db, devin, gh, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("poller_loop_error")
        await asyncio.sleep(settings.poll_interval_seconds)
