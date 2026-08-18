from __future__ import annotations

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    issue_number    INTEGER NOT NULL,
    kind            TEXT NOT NULL,
    session_id      TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    pr_url          TEXT,
    files_changed   INTEGER,
    error           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    started_at      TEXT,
    finished_at     TEXT,
    PRIMARY KEY (issue_number)
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_kind ON jobs(kind);
"""


async def connect(path: str) -> aiosqlite.Connection:
    db = await aiosqlite.connect(path)
    db.row_factory = aiosqlite.Row
    await db.executescript(SCHEMA)
    await db.commit()
    return db


async def upsert_pending(db: aiosqlite.Connection, *, issue_number: int, kind: str) -> bool:
    """Insert a pending job if absent. Returns True if newly created."""
    cur = await db.execute(
        "INSERT OR IGNORE INTO jobs (issue_number, kind, status) VALUES (?, ?, 'pending')",
        (issue_number, kind),
    )
    await db.commit()
    return cur.rowcount > 0


async def set_session(db: aiosqlite.Connection, *, issue_number: int, session_id: str) -> None:
    await db.execute(
        "UPDATE jobs SET session_id=?, status='running', started_at=datetime('now') WHERE issue_number=?",
        (session_id, issue_number),
    )
    await db.commit()


async def get_job(db: aiosqlite.Connection, *, issue_number: int) -> aiosqlite.Row | None:
    async with db.execute("SELECT * FROM jobs WHERE issue_number=?", (issue_number,)) as cur:
        return await cur.fetchone()


async def reset_to_running(db: aiosqlite.Connection, *, issue_number: int) -> None:
    """Resume a suspended job: clear all outcome fields and restart the clock."""
    await db.execute(
        """UPDATE jobs
           SET status='running', started_at=datetime('now'),
               finished_at=NULL, error=NULL, pr_url=NULL, files_changed=NULL
           WHERE issue_number=?""",
        (issue_number,),
    )
    await db.commit()


async def mark_failed(db: aiosqlite.Connection, *, issue_number: int, error: str) -> None:
    """Transition a pending/running job to failed without a Devin terminal event."""
    await db.execute(
        """UPDATE jobs
           SET status='failed', error=?, finished_at=datetime('now')
           WHERE issue_number=?""",
        (error, issue_number),
    )
    await db.commit()


async def mark_suspended(db: aiosqlite.Connection, *, issue_number: int) -> None:
    """Transition a running job to suspended (non-terminal — no finished_at)."""
    await db.execute(
        "UPDATE jobs SET status='suspended', error=NULL WHERE issue_number=?",
        (issue_number,),
    )
    await db.commit()


async def finish_job(
    db: aiosqlite.Connection,
    *,
    issue_number: int,
    status: str,
    pr_url: str | None = None,
    files_changed: int | None = None,
    error: str | None = None,
) -> None:
    await db.execute(
        """UPDATE jobs
           SET status=?, pr_url=?, files_changed=?, error=?,
               finished_at=datetime('now')
           WHERE issue_number=?""",
        (
            status,
            pr_url,
            files_changed,
            error,
            issue_number,
        ),
    )
    await db.commit()


async def running_jobs(db: aiosqlite.Connection) -> list[aiosqlite.Row]:
    async with db.execute(
        "SELECT * FROM jobs WHERE status='running' AND session_id IS NOT NULL"
    ) as cur:
        return await cur.fetchall()


async def all_jobs(db: aiosqlite.Connection) -> list[aiosqlite.Row]:
    async with db.execute("SELECT * FROM jobs ORDER BY created_at DESC") as cur:
        return await cur.fetchall()
