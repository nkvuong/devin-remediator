from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import aiosqlite
import structlog

from remediator.config import Settings
from remediator.db import finish_job, mark_failed, mark_suspended, running_jobs
from remediator.devin import DevinClient
from remediator.github import GitHubClient
from remediator.models import SessionStatus

log = structlog.get_logger()


def _classify(status: SessionStatus) -> str:
    """Map Devin v3 session status to a job outcome.

    v3 statuses: running, exit, error, suspended.
    status_detail may reveal "waiting_for_user" — if Devin has opened a PR
    and is waiting, the work is effectively done; treat as succeeded so the
    poller doesn't hang on a session that will never auto-exit.
    """
    match status.status:
        case "exit":
            return "succeeded"
        case "error":
            return "failed"
        case "suspended":
            return "suspended"
        case _:
            # Devin is "running" but waiting for user input with a PR open —
            # the remediation is complete, Devin just won't auto-exit.
            if status.status_detail == "waiting_for_user" and status.pull_requests:
                return "succeeded"
            return "running"


def _pr_ref(status: SessionStatus) -> tuple[str | None, int | None]:
    """Return (pr_url, pr_number) from the session's first PR, if any.

    Falls back to (None, None) — never to the Devin session URL, which is
    not a PR and would render as a misleading "PR" link on the dashboard.
    """
    if status.pull_requests:
        pr = status.pull_requests[0]
        return pr.pr_url, pr.pr_number
    return None, None


def _is_timed_out(started_at: str | None, timeout_seconds: int) -> bool:
    if not started_at or timeout_seconds <= 0:
        return False
    # SQLite datetime('now') is UTC naive; parse accordingly.
    started = datetime.fromisoformat(started_at).replace(tzinfo=UTC)
    age = (datetime.now(tz=UTC) - started).total_seconds()
    return age > timeout_seconds


async def _finalize(
    db: aiosqlite.Connection,
    gh: GitHubClient,
    *,
    issue_number: int,
    outcome: str,
    status: SessionStatus,
) -> None:
    # Suspended is non-terminal: no finished_at, no outcome fields, stays pollable.
    if outcome == "suspended":
        await mark_suspended(db, issue_number=issue_number)
        await gh.comment_on_issue(
            issue_number,
            "Devin is suspended and awaiting input. See the session URL, "
            "or POST /resume with a message to unblock it.",
        )
        log.warning("job_suspended", issue_number=issue_number)
        return

    pr_url, pr_number = _pr_ref(status)
    # Fetch the real changed-file count from GitHub when a PR exists.
    files_changed: int | None = None
    if pr_number is not None:
        files_changed = await gh.get_pr_changed_files(pr_number)
    await finish_job(
        db,
        issue_number=issue_number,
        status=outcome,
        pr_url=pr_url,
        files_changed=files_changed,
    )
    if outcome == "succeeded":
        body = f"Devin finished remediation.\n\nPR: {pr_url or '(see session)'}"
        await gh.comment_on_issue(issue_number, body)
        await gh.close_issue(issue_number)
        log.info(
            "job_succeeded", issue_number=issue_number, pr_url=pr_url, files_changed=files_changed
        )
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
        # Fetch status FIRST so a session that already exited is classified
        # correctly even if started_at exceeds the timeout.
        try:
            status = await devin.get_session(session_id)
        except Exception as exc:
            log.exception("poll_error", issue_number=issue_number, error=str(exc))
            continue
        outcome = _classify(status)
        # Only apply the timeout if Devin still reports the session as running.
        # Re-fetch once before marking failed — the session may have exited
        # between the snapshot and the timeout check (closes the race window).
        if outcome == "running" and _is_timed_out(
            row["started_at"], settings.session_timeout_seconds
        ):
            try:
                status = await devin.get_session(session_id)
                outcome = _classify(status)
            except Exception as exc:
                log.exception("timeout_refetch_failed", issue_number=issue_number, error=str(exc))
            if outcome == "running":
                await mark_failed(db, issue_number=issue_number, error="session timed out")
                await gh.comment_on_issue(
                    issue_number, "Devin session timed out and was marked failed."
                )
                log.warning("job_timeout", issue_number=issue_number, session_id=session_id)
                continue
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
