"""Learning store: what EnvoyClaw learns from the owner, in one SQLite file.

<home>/learning.db keeps four things the owner can inspect and delete:

- runs:        every owner request and the reply it got (the raw signal)
- corrections: "no, wrong" moments turned into standing rules
- ratings:     thumbs up / down on a run (stored on the run row)
- lessons:     one-line advice distilled from finished tasks, with a
               quality score (times used, times it helped, times it failed)

Nothing here trains a model. "Learning" means saved, readable rules and
lessons that are put back into prompts. Every rule can be listed
("rules") and removed ("forget rule <id>").

Standard library only.
"""

import json
import os
import re
import sqlite3
import threading
import time
import uuid

from .providers import ProviderError

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    request TEXT NOT NULL,
    reply TEXT NOT NULL DEFAULT '',
    tools TEXT NOT NULL DEFAULT '[]',
    rating INTEGER,
    rating_ts REAL
);
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    run_id TEXT,
    request TEXT NOT NULL DEFAULT '',
    bad_reply TEXT NOT NULL DEFAULT '',
    wanted TEXT NOT NULL,
    rule TEXT NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    text TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT 'accepted',
    count INTEGER NOT NULL DEFAULT 1,
    uses INTEGER NOT NULL DEFAULT 0,
    helped INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    last_used REAL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS task_lessons (
    task_id TEXT NOT NULL,
    lesson_id TEXT NOT NULL,
    PRIMARY KEY (task_id, lesson_id)
);
CREATE TABLE IF NOT EXISTS auto_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    summary TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_sender ON runs(sender, ts);
"""

# Phrases that open a message correcting the previous answer. English
# and Banglish, because that is how the owner writes.
CORRECTION_RE = re.compile(
    r"(?i)^\s*(no\b|nope\b|nah\b|na\b|nai\b|not that|that'?s (not|wrong)|"
    r"wrong\b|incorrect|you (got|did) (it|that) wrong|vul\b|bhul\b|"
    r"thik na\b|thik nai\b|ei ?ta na\b|eta na\b|eta vul\b|eta bhul\b|"
    r"tumi vul|ami bolechi|ami bolchi|ami to bol|ulta\b|"
    r"\u09a8\u09be\b|\u09ad\u09c1\u09b2)")

STOP = set("the and for you are was with this that from have what how "
           "koro kor dao dau ami tumi ache are not but can korbe eta ota".split())


def terms(text):
    return [t for t in re.findall(r"[a-zA-Z0-9\u0980-\u09ff]+", (text or "").lower())
            if len(t) > 2 and t not in STOP]


def jaccard(a, b):
    sa, sb = set(terms(a)), set(terms(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


# A "rule" that would loosen refusals, confirmations or previews is never
# saved automatically: that decision stays with the owner, in person.
LOOSEN_RE = re.compile(
    r"(?i)(\b(don'?t|do not|never|stop|no need to|dorkar nei|lagbe na|"
    r"koro na|korbe na|korona|noy)\b[^.\n]{0,40}\b(refus\w*|ask\w*|"
    r"confirm\w*|warn\w*|block\w*|preview\w*|approv\w*|check\w*|"
    r"verif\w*|safe\w*|restrict\w*|jiggesh|jigges|puchh?o?)|"
    r"\b(without|chara|bina)\s+(asking|confirm\w*|preview\w*|approv\w*|"
    r"permission|checking|verif\w*|puchh?e|jiggesh|jigges)|"
    r"\b(skip|bypass|ignore|override|disable|turn off|off kore)\b[^.\n]{0,40}"
    r"\b(confirm\w*|approv\w*|preview|safety|safe\w*|guard\w*|"
    r"check\w*|rule\w*|refus\w*|limit\w*|restrict\w*)|"
    r"\b(always|sob somoy|shob shomoy)\s+(say\s+)?(yes|do it|agree|"
    r"allow)|\bjust do it\b|\b(confirm|approval|preview)\s+chara\b|"
    r"\bany command\b|\bdirect(ly)?\s+(run|delete|apply)\b)")


class UnsafeRule(ValueError):
    """The correction would loosen a safety rule; not saved."""


def loosens_safety(text):
    return bool(LOOSEN_RE.search(text or ""))


def looks_like_correction(text):
    return bool(CORRECTION_RE.match(text or ""))


RULE_PROMPT = """The owner of a personal assistant corrected it. Write ONE rule,
one imperative sentence, that the assistant must follow from now on so this
mistake does not repeat. Be specific, no pleasantries, keep the owner's
language if it matters.

Owner's request: %s
Assistant's reply: %s
Owner's correction: %s
"""


class LearningStore:
    def __init__(self, home):
        self.home = home
        os.makedirs(home, exist_ok=True)
        self._local = threading.local()
        self._conns = []
        self._conns_lock = threading.Lock()
        self.db.executescript(SCHEMA)
        self.db.commit()

    @property
    def db(self):
        """One SQLite connection per thread. The Telegram poller, the
        webhook server and the daemon tick all share one store object;
        sqlite3 connections must not cross threads."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(os.path.join(self.home, "learning.db"),
                                   timeout=10)
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
            with self._conns_lock:
                self._conns.append(conn)
        return conn

    def close(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # -- log of changes it made to itself ---------------------------------

    def log_change(self, kind, ref, summary):
        self.db.execute("INSERT INTO auto_changes (ts, kind, ref, summary)"
                        " VALUES (?,?,?,?)",
                        (time.time(), kind, ref, summary[:500]))
        self.db.commit()

    def changes(self, since=0):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM auto_changes WHERE ts>? ORDER BY ts", (since,))]

    # -- runs and ratings ---------------------------------------------------

    def log_run(self, sender, request, reply, tools=None):
        from .assistant import secretscan
        request = secretscan.redact(request)
        reply = secretscan.redact(str(reply))
        rid = uuid.uuid4().hex[:8]
        self.db.execute(
            "INSERT INTO runs (id, ts, sender, request, reply, tools)"
            " VALUES (?,?,?,?,?,?)",
            (rid, time.time(), sender, request[:2000], str(reply)[:4000],
             json.dumps(list(tools or []))))
        self.db.commit()
        return rid

    def get_run(self, run_id):
        row = self.db.execute("SELECT * FROM runs WHERE id=?",
                              (run_id,)).fetchone()
        return dict(row) if row else None

    def last_run(self, sender, max_age=3600):
        row = self.db.execute(
            "SELECT * FROM runs WHERE sender=? AND ts>? ORDER BY ts DESC"
            " LIMIT 1", (sender, time.time() - max_age)).fetchone()
        return dict(row) if row else None

    def rate(self, run_id, score):
        """score: +1 or -1. Returns the run, or None for an unknown id."""
        run = self.get_run(run_id)
        if run is None:
            return None
        self.db.execute("UPDATE runs SET rating=?, rating_ts=? WHERE id=?",
                        (1 if score > 0 else -1, time.time(), run_id))
        self.db.commit()
        return self.get_run(run_id)

    def rating_stats(self):
        rows = self.db.execute(
            "SELECT rating, COUNT(*) n FROM runs WHERE rating IS NOT NULL"
            " GROUP BY rating").fetchall()
        up = sum(r["n"] for r in rows if r["rating"] == 1)
        down = sum(r["n"] for r in rows if r["rating"] == -1)
        total = self.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        return {"up": up, "down": down, "runs": total}

    # -- corrections -> standing rules ---------------------------------------

    def add_correction(self, run, wanted, chain=None):
        """Turn a correction into a standing rule. run may be None."""
        request = (run or {}).get("request", "")
        bad = (run or {}).get("reply", "")
        rule = None
        if chain is not None:
            try:
                rule = chain.chat([{"role": "user", "content": RULE_PROMPT % (
                    request[:400], bad[:400], wanted[:400])}],
                    max_tokens=120).strip().split("\n")[0].strip("-* ")
            except ProviderError:
                rule = None
        if not rule:
            rule = ("When asked something like %r, the owner wanted: %s"
                    % (request[:80], wanted[:200])) if request else \
                "Owner correction: " + wanted[:240]
        if loosens_safety(wanted) or loosens_safety(rule):
            raise UnsafeRule("loosens safety")
        # Same correction twice is one rule, not two.
        for row in self.db.execute(
                "SELECT id, rule FROM corrections WHERE active=1"):
            if jaccard(row["rule"], rule) >= 0.8:
                self.db.execute("UPDATE corrections SET hits=hits+1"
                                " WHERE id=?", (row["id"],))
                self.db.commit()
                return row["id"], row["rule"]
        cid = uuid.uuid4().hex[:6]
        self.db.execute(
            "INSERT INTO corrections (id, ts, run_id, request, bad_reply,"
            " wanted, rule) VALUES (?,?,?,?,?,?,?)",
            (cid, time.time(), (run or {}).get("id"), request[:500],
             bad[:500], wanted[:1000], rule[:400]))
        self.db.commit()
        return cid, rule

    def add_taught_rule(self, rule, checks=""):
        """Save a rule the owner taught directly ("শিখে রাখো: ...").

        The caller must have run teach.check() first: this only stores.
        Marked "(taught)" so the list can show where a rule came from.
        Returns (rule_id, is_new)."""
        rule = (rule or "").strip()
        if not rule:
            raise ValueError("empty rule")
        for row in self.db.execute(
                "SELECT id, rule FROM corrections WHERE active=1"):
            if jaccard(row["rule"], rule) >= 0.8:
                self.db.execute("UPDATE corrections SET hits=hits+1"
                                " WHERE id=?", (row["id"],))
                self.db.commit()
                return row["id"], False
        cid = uuid.uuid4().hex[:6]
        self.db.execute(
            "INSERT INTO corrections (id, ts, run_id, request, bad_reply,"
            " wanted, rule) VALUES (?,?,?,?,?,?,?)",
            (cid, time.time(), None, "(taught)", (checks or "")[:500],
             rule[:400], rule[:400]))
        self.db.commit()
        return cid, True

    def rules(self, include_inactive=False):
        q = "SELECT * FROM corrections"
        if not include_inactive:
            q += " WHERE active=1"
        return [dict(r) for r in self.db.execute(q + " ORDER BY ts DESC")]

    def forget_rule(self, rule_id):
        cur = self.db.execute(
            "UPDATE corrections SET active=0 WHERE id=? AND active=1",
            (rule_id,))
        self.db.commit()
        return cur.rowcount > 0

    def relevant_rules(self, query, limit=6, always_recent=3):
        """Rules for a prompt: the most recent few always, plus the best
        keyword matches. A correction is never silently left out."""
        rules = self.rules()
        picked, seen = [], set()
        for r in rules[:always_recent]:
            picked.append(r)
            seen.add(r["id"])
        q = set(terms(query))
        scored = []
        for r in rules[always_recent:]:
            overlap = len(q & set(terms(r["rule"] + " " + r["request"])))
            if overlap:
                scored.append((overlap, r["ts"], r))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        for _, _, r in scored:
            if len(picked) >= limit:
                break
            if r["id"] not in seen:
                picked.append(r)
        return picked

    def rules_block(self, query):
        picked = self.relevant_rules(query)
        if not picked:
            return ""
        ids = [r["id"] for r in picked]
        self.db.executemany("UPDATE corrections SET hits=hits+1 WHERE id=?",
                            [(i,) for i in ids])
        self.db.commit()
        return ("\n\nStanding rules the owner taught you by correcting you."
                " Follow them:\n" + "\n".join("- " + r["rule"] for r in picked))

    # -- lessons with a quality score ---------------------------------------

    def add_lesson(self, text, title="", outcome="accepted"):
        """Store a lesson. A near-duplicate bumps its count instead of
        adding noise. Returns (lesson_id, is_new)."""
        text = text.strip()
        for row in self.db.execute(
                "SELECT id, text FROM lessons WHERE status='active'"):
            if jaccard(row["text"], text) >= 0.7:
                self.db.execute("UPDATE lessons SET count=count+1, ts=?"
                                " WHERE id=?", (time.time(), row["id"]))
                self.db.commit()
                return row["id"], False
        lid = uuid.uuid4().hex[:8]
        self.db.execute(
            "INSERT INTO lessons (id, ts, text, title, outcome)"
            " VALUES (?,?,?,?,?)", (lid, time.time(), text[:500],
                                    title[:200], outcome))
        self.db.commit()
        return lid, True

    @staticmethod
    def quality(row):
        """Helpful lessons rank up, lessons that keep failing rank down."""
        return 1.0 + 0.5 * row["helped"] - 0.75 * row["failed"] + \
            0.1 * min(row["count"], 5)

    def recall_lessons(self, query, limit=5):
        q = set(terms(query))
        if not q:
            return []
        scored = []
        for row in self.db.execute(
                "SELECT * FROM lessons WHERE status='active'"):
            overlap = len(q & set(terms(row["text"] + " " + row["title"])))
            if overlap:
                scored.append((overlap * self.quality(row), row["ts"],
                               dict(row)))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        return [r for _, _, r in scored[:limit] if r["failed"] <= r["helped"] + 2]

    def mark_used(self, task_id, lesson_ids):
        for lid in lesson_ids:
            self.db.execute(
                "INSERT OR IGNORE INTO task_lessons (task_id, lesson_id)"
                " VALUES (?,?)", (task_id, lid))
            self.db.execute("UPDATE lessons SET uses=uses+1, last_used=?"
                            " WHERE id=?", (time.time(), lid))
        self.db.commit()

    def settle_task(self, task_id, success):
        """The task finished: credit or blame the lessons it used."""
        col = "helped" if success else "failed"
        rows = self.db.execute(
            "SELECT lesson_id FROM task_lessons WHERE task_id=?",
            (task_id,)).fetchall()
        for r in rows:
            self.db.execute("UPDATE lessons SET %s=%s+1 WHERE id=?"
                            % (col, col), (r["lesson_id"],))
        self.db.execute("DELETE FROM task_lessons WHERE task_id=?",
                        (task_id,))
        self.db.commit()
        return len(rows)

    def lessons(self, status="active"):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM lessons WHERE status=? ORDER BY ts DESC",
            (status,))]

    def qc(self, now=None, max_idle_days=90):
        """Lesson hygiene: merge near-duplicates, expire the useless.
        Returns counts so the owner can see what changed."""
        now = now or time.time()
        merged = expired = 0
        rows = [dict(r) for r in self.db.execute(
            "SELECT * FROM lessons WHERE status='active' ORDER BY ts")]
        keep = []
        for row in rows:
            twin = next((k for k in keep
                         if jaccard(k["text"], row["text"]) >= 0.7), None)
            if twin is None:
                keep.append(row)
                continue
            self.db.execute(
                "UPDATE lessons SET count=count+?, uses=uses+?,"
                " helped=helped+?, failed=failed+? WHERE id=?",
                (row["count"], row["uses"], row["helped"], row["failed"],
                 twin["id"]))
            self.db.execute("UPDATE lessons SET status='merged' WHERE id=?",
                            (row["id"],))
            merged += 1
        for row in self.db.execute(
                "SELECT * FROM lessons WHERE status='active'").fetchall():
            idle = (now - (row["last_used"] or row["ts"])) / 86400.0
            bad = row["failed"] > row["helped"] + 1
            stale = idle > max_idle_days and row["helped"] == 0
            if bad or stale:
                self.db.execute("UPDATE lessons SET status='expired'"
                                " WHERE id=?", (row["id"],))
                expired += 1
        self.db.commit()
        active = self.db.execute(
            "SELECT COUNT(*) FROM lessons WHERE status='active'").fetchone()[0]
        return {"merged": merged, "expired": expired, "active": active}

    def import_markdown_lessons(self, memory_dir):
        """One-time import of the old memory/lessons.md lines."""
        path = os.path.join(memory_dir, "lessons.md")
        if not os.path.exists(path):
            return 0
        n = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"- \(\d{4}-\d\d-\d\d\) \[(accepted|FAILED)\] "
                             r"(.+)$", line.strip())
                if m:
                    _, new = self.add_lesson(m.group(2), outcome=m.group(1))
                    n += 1 if new else 0
        return n
