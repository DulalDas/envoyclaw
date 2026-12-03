"""The scheduler: reminders, cron jobs and heartbeats that survive
reboots. This is what powers "remind me tomorrow at 8" and proactive
check-ins.

Three job kinds, all persisted in <home>/jobs.db:
  - once:      fire at one wall-clock time (a reminder)
  - cron:      fire whenever a 5-field cron expression matches
               (minute hour day-of-month month day-of-week)
  - heartbeat: fire every N seconds IF its condition holds. The
               condition is a shell command: exit 0 means "worth
               firing". A heartbeat that always fires is just a timer;
               the condition is what makes check-ins proactive instead
               of noisy.

The master calls due() on each tick and turns fired jobs into ledger
tasks (or owner messages), then marks them. Cron matching is computed
against the last tick, so jobs that were scheduled while the daemon
was down fire once on catch-up instead of being silently lost.

Standard library only.
"""

import os
import sqlite3
import subprocess
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,          -- once | cron | heartbeat
    spec TEXT NOT NULL,          -- epoch | cron expr | interval seconds
    condition TEXT,              -- heartbeat: shell command, exit 0 = fire
    prompt TEXT NOT NULL,        -- what the master should do when it fires
    last_check REAL NOT NULL,    -- scheduler high-water mark
    created_at REAL NOT NULL
);
"""


def _parse_field(field, lo, hi):
    """Parse one cron field into a set of allowed ints."""
    out = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part in ("*", ""):
            start, end = lo, hi
        elif "-" in part:
            start, end = (int(x) for x in part.split("-", 1))
        else:
            start = end = int(part)
        out.update(range(start, end + 1, step))
    return {v for v in out if lo <= v <= hi}


def cron_matches(expr, tm):
    """True when a 5-field cron expression matches struct_time tm."""
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression needs 5 fields: %r" % expr)
    minute = _parse_field(fields[0], 0, 59)
    hour = _parse_field(fields[1], 0, 23)
    dom = _parse_field(fields[2], 1, 31)
    month = _parse_field(fields[3], 1, 12)
    dow = _parse_field(fields[4], 0, 6)  # 0 = Monday (struct_time)
    return (tm.tm_min in minute and tm.tm_hour in hour
            and tm.tm_mday in dom and tm.tm_mon in month
            and tm.tm_wday in dow)


class Scheduler:
    def __init__(self, home):
        self.db = sqlite3.connect(os.path.join(home, "jobs.db"))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self):
        self.db.close()

    def add_once(self, name, run_at, prompt):
        return self._add(name, "once", str(float(run_at)), None, prompt)

    def add_cron(self, name, expr, prompt):
        cron_matches(expr, time.localtime())  # validate now
        return self._add(name, "cron", expr, None, prompt)

    def add_heartbeat(self, name, interval_seconds, prompt, condition=None):
        return self._add(name, "heartbeat", str(int(interval_seconds)),
                         condition, prompt)

    def _add(self, name, kind, spec, condition, prompt):
        job_id = uuid.uuid4().hex[:10]
        now = time.time()
        self.db.execute(
            "INSERT INTO jobs (id, name, kind, spec, condition, prompt,"
            " last_check, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (job_id, name, kind, spec, condition, prompt, now, now))
        self.db.commit()
        return job_id

    def due(self, now=None):
        """Jobs that should fire right now. Advances the high-water mark."""
        now = now or time.time()
        fired = []
        rows = self.db.execute("SELECT * FROM jobs").fetchall()
        for row in rows:
            job = dict(row)
            last = job["last_check"]
            if job["kind"] == "once":
                if float(job["spec"]) <= now:
                    fired.append(job)
                    self.db.execute("DELETE FROM jobs WHERE id=?",
                                    (job["id"],))
            elif job["kind"] == "cron":
                if self._cron_due_between(job["spec"], last, now):
                    fired.append(job)
                    self.db.execute(
                        "UPDATE jobs SET last_check=? WHERE id=?",
                        (now, job["id"]))
                else:
                    self.db.execute(
                        "UPDATE jobs SET last_check=? WHERE id=?",
                        (now, job["id"]))
            elif job["kind"] == "heartbeat":
                if now - last >= int(job["spec"]):
                    cond = job["condition"]
                    if not cond or self._condition_holds(cond):
                        fired.append(job)
                    self.db.execute(
                        "UPDATE jobs SET last_check=? WHERE id=?",
                        (now, job["id"]))
        self.db.commit()
        return fired

    def list_jobs(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM jobs ORDER BY created_at")]

    def remove(self, job_id):
        cur = self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        self.db.commit()
        return cur.rowcount == 1

    # -- internals -------------------------------------------------------

    @staticmethod
    def _cron_due_between(expr, last, now):
        """Any minute boundary in (last, now] where the cron matches.

        Scans at most the last 7 days; a longer gap still fires once
        (catch-up), which is the behavior a reminder wants.
        """
        start = max(last, now - 7 * 86400)
        t = int(start) - (int(start) % 60) + 60
        end = int(now)
        steps = 0
        while t <= end and steps < 7 * 24 * 60:
            if cron_matches(expr, time.localtime(t)):
                return True
            t += 60
            steps += 1
        return False

    @staticmethod
    def _condition_holds(command):
        try:
            return subprocess.run(
                command, shell=True, timeout=30,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
