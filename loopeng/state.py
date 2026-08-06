"""State — durable spine of the loop (SQLite queue + STATE.md).

Tasks are tagged with a `project_id` so the three isolated projects share one
queue table but never share work. Answers the loop-engineering memory
questions: what's current, what was tried, what awaits review.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .models import Task

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    project_id      TEXT NOT NULL,
    description     TEXT NOT NULL,
    verify_commands TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    result          TEXT NOT NULL DEFAULT '',
    activity        TEXT NOT NULL DEFAULT '',
    stage           TEXT NOT NULL DEFAULT '',
    agent           TEXT NOT NULL DEFAULT '',
    thinking        TEXT NOT NULL DEFAULT '',
    question        TEXT NOT NULL DEFAULT '',
    loop            TEXT NOT NULL DEFAULT 'linear',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
"""


class Store:
    """Thin SQLite-backed task store, bound to a database path."""

    def __init__(self, db_path: Path):
        self._db_path = db_path

    @contextmanager
    def _db(self):
        conn = sqlite3.connect(self._db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self._db() as conn:
            conn.executescript(_SCHEMA)
        self._migrate()

    def add(self, task: Task) -> None:
        """Insert a task, allocating a sequential `#1000XXXX` id.

        Ids are ticket-style and monotonic rather than uuid hex so the user can
        read and quote them. The counter lives in `meta` and is bumped inside
        the same transaction as the INSERT, so concurrent submits cannot
        collide. A caller-supplied real id (e.g. a rerun copying an existing
        task) is preserved; only placeholder `#TMP...` ids are replaced.
        """
        now = time.time()
        with self._db() as conn:
            if task.id.startswith("#TMP") or not task.id:  # placeholder only
                task.id = self._next_id(conn)
            conn.execute(
                "INSERT INTO tasks (id, project_id, description, verify_commands,"
                " status, attempts, result, activity, stage, agent, thinking,"
                " question, loop, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task.id, task.project_id, task.description,
                 json.dumps(task.verify_commands), task.status, task.attempts,
                 task.result, task.activity, task.stage, task.agent,
                 task.thinking, task.question, task.loop, now, now),
            )

    @staticmethod
    def _next_id(conn) -> str:
        """Allocate the next `#1000XXXX` id inside the caller's transaction."""
        conn.execute("CREATE TABLE IF NOT EXISTS meta "
                     "(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = conn.execute(
            "SELECT value FROM meta WHERE key='task_seq'").fetchone()
        seq = int(row["value"]) if row else 10000000
        seq += 1
        conn.execute("INSERT INTO meta (key, value) VALUES ('task_seq', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (str(seq),))
        # Stored WITHOUT the leading '#': the id travels in URL paths
        # (/api/tasks/{id}, /preview/{id}/...) and a literal '#' is a fragment
        # delimiter, so the server would never receive it. The '#' is a
        # DISPLAY concern — see Task.display_id / _task_dict("display_id").
        return str(seq)

    def _migrate(self) -> None:
        """Add columns introduced after the initial schema without dropping data."""
        with self._db() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
            for col in ("activity", "stage", "agent", "thinking", "question",
                        "loop"):
                if col not in cols:
                    conn.execute(
                        f"ALTER TABLE tasks ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            # Seed the id counter above any pre-existing sequential ids so a
            # database created before this change keeps allocating upward
            # instead of colliding with an id that is already taken.
            conn.execute("CREATE TABLE IF NOT EXISTS meta "
                         "(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            if not conn.execute(
                    "SELECT 1 FROM meta WHERE key='task_seq'").fetchone():
                top = 10000000
                for r in conn.execute("SELECT id FROM tasks"):
                    raw = str(r[0]).lstrip("#")
                    if raw.isdigit():
                        top = max(top, int(raw))
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES ('task_seq', ?)",
                    (str(top),))

    def claim_pending(self, limit: int) -> list[Task]:
        """Atomically move up to `limit` pending tasks to 'planning'."""
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = 'pending'"
                " ORDER BY created_at LIMIT ?", (limit,)).fetchall()
            tasks = [Task.from_row(r) for r in rows]
            for t in tasks:
                conn.execute(
                    "UPDATE tasks SET status='planning', updated_at=? WHERE id=?",
                    (time.time(), t.id))
                t.status = "planning"
        return tasks

    def update(self, task: Task) -> None:
        """Persist the whole mutable task row.

        `description` and `verify_commands` are included deliberately: the web
        console's PATCH /api/tasks/{id} edits a task's brief before a rerun, and
        an update that skipped these columns made that edit a silent no-op —
        the API returned the mutated in-memory object while the DB kept the old
        brief, so the leader re-planned from the stale description.
        """
        with self._db() as conn:
            conn.execute(
                "UPDATE tasks SET description=?, verify_commands=?, status=?,"
                " attempts=?, result=?, activity=?, stage=?, agent=?,"
                " thinking=?, question=?, loop=?, updated_at=? WHERE id=?",
                (task.description, json.dumps(task.verify_commands),
                 task.status, task.attempts, task.result, task.activity,
                 task.stage, task.agent, task.thinking, task.question,
                 task.loop, time.time(), task.id))

    def answer(self, task_id: str, description: str, activity: str) -> bool:
        """Atomically apply a user answer: succeeds only while the task is
        still parked in `needs_input`. The ENTIRE transition is one UPDATE —
        status flips OUT of needs_input to pending, attempts reset, result
        cleared, and verify_commands reset to '[]' (so the resume run falls
        back to the project's CURRENT verify list, exactly like requeue()
        does) — leaving no window where the daemon could claim the task with
        stale verify commands. A duplicate/concurrent answer finds
        status != needs_input and loses cleanly (rowcount 0 -> 409)."""
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE tasks SET description=?, question='', result='',"
                " status='pending', attempts=0, verify_commands='[]',"
                " activity=?, updated_at=? WHERE id=? AND status='needs_input'",
                (description, activity, time.time(), task_id))
            return cur.rowcount > 0

    def get(self, task_id: str) -> Task | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return Task.from_row(row) if row else None

    def delete(self, task_id: str) -> bool:
        """Remove a task from the queue entirely. Returns True if a row went."""
        with self._db() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        return cur.rowcount > 0

    def requeue(self, task_id: str, refresh_verify: bool = True) -> bool:
        """Reset a terminal task back to 'pending' so the daemon runs it again.

        `refresh_verify` (default True) also clears the task's captured
        `verify_commands`, so the rerun falls back to the project's CURRENT
        `verify:` list (`loop.py` does `task.verify_commands or
        project.verify`). Without this, "run again" replays whatever commands
        were captured at the ORIGINAL submit time — including ones that have
        since been tightened or fixed in the project config, silently
        defeating the update. Pass `refresh_verify=False` to keep the task's
        original commands verbatim instead.
        """
        with self._db() as conn:
            if refresh_verify:
                cur = conn.execute(
                    "UPDATE tasks SET status='pending', attempts=0, result='',"
                    " activity='', verify_commands='[]', updated_at=? WHERE id=?",
                    (time.time(), task_id))
            else:
                cur = conn.execute(
                    "UPDATE tasks SET status='pending', attempts=0, result='',"
                    " activity='', updated_at=? WHERE id=?",
                    (time.time(), task_id))
        return cur.rowcount > 0

    def all(self) -> list[Task]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
        return [Task.from_row(r) for r in rows]

    def counts(self) -> dict[str, int]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def claim_approved(self, limit: int) -> list[Task]:
        """Atomically move user-approved tasks to 'publishing'."""
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status = 'approved'"
                " ORDER BY updated_at LIMIT ?", (limit,)).fetchall()
            tasks = [Task.from_row(r) for r in rows]
            for t in tasks:
                conn.execute(
                    "UPDATE tasks SET status='publishing', updated_at=? WHERE id=?",
                    (time.time(), t.id))
                t.status = "publishing"
        return tasks

    def recover_stuck(self) -> int:
        """Requeue tasks that died mid-flight in a previous run.

        Paused states (awaiting_approval / approved) are preserved — they are
        waiting on the user, not stuck.
        """
        with self._db() as conn:
            cur = conn.execute(
                "UPDATE tasks SET status='pending', updated_at=?"
                " WHERE status NOT IN ('pending','published','failed','blocked',"
                "'awaiting_approval','approved')",
                (time.time(),))
        return cur.rowcount

    def write_state_md(self, path: Path) -> None:
        lines = ["# Loop state", "",
                 f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}", "", "## Counts"]
        for status, n in sorted(self.counts().items()):
            lines.append(f"- {status}: {n}")
        lines += ["", "## Recent tasks", ""]
        for t in self.all()[:25]:
            head = (t.result or "").strip().splitlines()
            summary = head[0][:100] if head else ""
            lines.append(
                f"- `{t.id}` [{t.project_id}/{t.status}] "
                f"{t.description[:70]} — {summary}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
