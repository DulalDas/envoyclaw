"""The Ledger: EnvoyClaw's durable task engine.

One SQLite file is the single source of truth for all work:
tasks, their dependencies, every state transition, and the proof each
worker produced. The Envoy master agent trusts the ledger, not memory:
after a crash or a reboot, ``recover()`` puts interrupted work back on
the queue and nothing is lost.

Standard library only.
"""

import json
import os
import sqlite3
import time
import uuid

# Task states. A task moves forward through them; "failed" and
# "cancelled" are terminal, "done" is terminal until a human reopens.
PENDING = "pending"          # ready to be picked up once deps are done
RUNNING = "running"          # a worker holds the lease
VERIFYING = "verifying"      # result submitted, proof being re-checked
DONE = "done"                # proof passed, accepted by the master
FAILED = "failed"            # ran out of attempts
CANCELLED = "cancelled"      # cancelled by the owner/master

TERMINAL = (DONE, FAILED, CANCELLED)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    priority INTEGER NOT NULL DEFAULT 0,
    depends_on TEXT NOT NULL DEFAULT '[]',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    worker TEXT,
    lease_until REAL,
    result TEXT,
    proof TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    task_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);
"""


def _new_id():
    """Time-sortable short id: unixtime prefix + random suffix."""
    return "%x-%s" % (int(time.time()), uuid.uuid4().hex[:8])


class Ledger:
    """Durable task queue with dependencies, retries and audit events."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self):
        self.db.close()

    # -- writing ---------------------------------------------------------

    def add_task(self, title, instructions="", depends_on=None, priority=0,
                 max_attempts=3):
        now = time.time()
        task_id = _new_id()
        deps = list(depends_on or [])
        self.db.execute(
            "INSERT INTO tasks (id, title, instructions, priority, depends_on,"
            " max_attempts, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (task_id, title, instructions, priority, json.dumps(deps),
             max_attempts, now, now))
        self._event(task_id, "created", "title=%r deps=%s" % (title, deps))
        self.db.commit()
        return task_id

    def claim(self, worker, lease_seconds=900):
        """Atomically claim the highest-priority runnable task for a worker.

        A task is runnable when it is pending and every task in
        ``depends_on`` is done. Returns the task dict or None.
        """
        rows = self.db.execute(
            "SELECT * FROM tasks WHERE status=? ORDER BY priority DESC,"
            " created_at ASC", (PENDING,)).fetchall()
        done = set(self._done_ids())
        for row in rows:
            deps = json.loads(row["depends_on"])
            if all(d in done for d in deps):
                now = time.time()
                cur = self.db.execute(
                    "UPDATE tasks SET status=?, worker=?, lease_until=?,"
                    " attempts=attempts+1, updated_at=?"
                    " WHERE id=? AND status=?",
                    (RUNNING, worker, now + lease_seconds, now, row["id"],
                     PENDING))
                if cur.rowcount == 1:
                    self._event(row["id"], "claimed",
                                "worker=%s attempt=%d" % (worker,
                                                          row["attempts"] + 1))
                    self.db.commit()
                    return self.get(row["id"])
        return None

    def claim_id(self, task_id, worker, lease_seconds=900):
        """Claim one specific pending task (used when the master assigns
        a task to a spawned worker process)."""
        now = time.time()
        cur = self.db.execute(
            "UPDATE tasks SET status=?, worker=?, lease_until=?,"
            " attempts=attempts+1, updated_at=?"
            " WHERE id=? AND status=?",
            (RUNNING, worker, now + lease_seconds, now, task_id, PENDING))
        if cur.rowcount != 1:
            self.db.commit()
            return None
        self._event(task_id, "claimed", "worker=%s (assigned)" % worker)
        self.db.commit()
        return self.get(task_id)

    def submit_result(self, task_id, result, proof):
        """Worker reports a result plus machine-checkable proof.

        The task moves to VERIFYING; nothing is 'done' until the proof
        is re-run and passes. Proof is a JSON object:
        {"commands": ["python -m unittest ..."], "notes": "..."}.
        """
        task = self.get(task_id)
        if task is None or task["status"] != RUNNING:
            return False
        self.db.execute(
            "UPDATE tasks SET status=?, result=?, proof=?, updated_at=?"
            " WHERE id=?",
            (VERIFYING, result, json.dumps(proof), time.time(), task_id))
        self._event(task_id, "submitted",
                    "%d proof command(s)" % len(proof.get("commands", [])))
        self.db.commit()
        return True

    def accept(self, task_id, notes=""):
        """Verification passed: the task is done and unblocks dependents."""
        return self._transition(task_id, (VERIFYING,), DONE,
                                "accepted " + notes)

    def reject(self, task_id, reason=""):
        """Verification failed. Retry while attempts remain, else fail."""
        task = self.get(task_id)
        if task is None or task["status"] not in (VERIFYING, RUNNING):
            return False
        if task["attempts"] < task["max_attempts"]:
            self.db.execute(
                "UPDATE tasks SET status=?, worker=NULL, lease_until=NULL,"
                " updated_at=? WHERE id=?",
                (PENDING, time.time(), task_id))
            self._event(task_id, "rejected", "retrying: " + reason)
        else:
            self.db.execute(
                "UPDATE tasks SET status=?, updated_at=? WHERE id=?",
                (FAILED, time.time(), task_id))
            self._event(task_id, "failed", "out of attempts: " + reason)
        self.db.commit()
        return True

    def cancel(self, task_id, reason=""):
        task = self.get(task_id)
        if task is None or task["status"] in TERMINAL:
            return False
        return self._transition(task_id, (PENDING, RUNNING, VERIFYING),
                                CANCELLED, "cancelled " + reason)

    def recover(self):
        """Crash recovery: expired running leases go back to pending.

        Call once at startup. A worker that died mid-task never strands
        work; its task becomes claimable again.
        """
        now = time.time()
        cur = self.db.execute(
            "UPDATE tasks SET status=?, worker=NULL, lease_until=NULL,"
            " updated_at=? WHERE status=? AND (lease_until IS NULL OR"
            " lease_until < ?)", (PENDING, now, RUNNING, now))
        n = cur.rowcount
        if n:
            self._event(None, "recovered", "%d task(s) returned to queue" % n)
        # VERIFYING tasks keep their submitted result; the master
        # re-runs their proof on the next pass, so they are safe as-is.
        self.db.commit()
        return n

    # -- reading ---------------------------------------------------------

    def get(self, task_id):
        row = self.db.execute("SELECT * FROM tasks WHERE id=?",
                              (task_id,)).fetchone()
        return dict(row) if row else None

    def list_tasks(self, status=None):
        if status:
            rows = self.db.execute(
                "SELECT * FROM tasks WHERE status=? ORDER BY created_at",
                (status,)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM tasks ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def summary(self):
        counts = {s: 0 for s in (PENDING, RUNNING, VERIFYING, DONE, FAILED,
                                 CANCELLED)}
        for row in self.db.execute(
                "SELECT status, COUNT(*) c FROM tasks GROUP BY status"):
            counts[row["status"]] = row["c"]
        return counts

    def events(self, task_id=None, limit=50):
        if task_id:
            rows = self.db.execute(
                "SELECT * FROM events WHERE task_id=? ORDER BY id DESC"
                " LIMIT ?", (task_id, limit)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def blocked(self):
        """Pending tasks whose dependencies are not all done yet."""
        done = set(self._done_ids())
        out = []
        for t in self.list_tasks(PENDING):
            deps = json.loads(t["depends_on"])
            missing = [d for d in deps if d not in done]
            if missing:
                out.append((t, missing))
        return out

    # -- internals --------------------------------------------------------

    def _done_ids(self):
        return [r["id"] for r in self.db.execute(
            "SELECT id FROM tasks WHERE status=?", (DONE,))]

    def _transition(self, task_id, from_states, to, event_detail):
        task = self.get(task_id)
        if task is None or task["status"] not in from_states:
            return False
        self.db.execute(
            "UPDATE tasks SET status=?, updated_at=? WHERE id=?",
            (to, time.time(), task_id))
        self._event(task_id, to, event_detail)
        self.db.commit()
        return True

    def _event(self, task_id, kind, detail):
        self.db.execute(
            "INSERT INTO events (ts, task_id, kind, detail) VALUES (?,?,?,?)",
            (time.time(), task_id, kind, detail))
