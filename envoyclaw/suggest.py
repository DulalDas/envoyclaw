"""Proactive suggestions: notice a habit, offer to automate it, wait for yes.

If the owner makes (nearly) the same request on 3 or more different
days, EnvoyClaw offers ONE suggestion ("run this every Monday?"). At
most one offer per 24 hours. Only his "yes" creates a scheduled job; a
"no" is remembered and that habit is never offered again. The job's
prompt starts with RUN: so the daemon runs it through the brain and
sends him the answer.

Standard library only.
"""

import hashlib
import re
import time
import uuid

from .learning import jaccard

SCHEMA = """
CREATE TABLE IF NOT EXISTS suggestions (
    id TEXT PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    request TEXT NOT NULL,
    cron TEXT NOT NULL,
    when_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    offered_ts REAL,
    created_ts REAL NOT NULL
);
"""

YES = re.compile(r"(?i)^\s*(yes|y|yeah|yep|ok|okay|ha+n?|hae|haa|koro|kor|"
                 r"korun|kore dao|kore dau|do it|sure)\b")
NO = re.compile(r"(?i)^\s*(no|nope|na|nah|dorkar nei|lagbe na|thak)\b")

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
        "Sunday"]


def init(store):
    store.db.executescript(SCHEMA)
    store.db.commit()


def detect(store, now=None, window_days=30):
    """Find repeated tool-using requests. Returns candidate dicts."""
    now = now or time.time()
    init(store)
    rows = store.db.execute(
        "SELECT request, ts, tools FROM runs WHERE ts>? AND tools!='[]'"
        " ORDER BY ts", (now - window_days * 86400,)).fetchall()
    groups = []
    for r in rows:
        for g in groups:
            if jaccard(g["request"], r["request"]) >= 0.6:
                g["times"].append(r["ts"])
                break
        else:
            groups.append({"request": r["request"], "times": [r["ts"]]})
    out = []
    for g in groups:
        days = sorted(set(time.strftime("%Y-%m-%d", time.localtime(t))
                          for t in g["times"]))
        if len(days) < 3:
            continue
        wd = [time.localtime(t).tm_wday for t in g["times"]]
        gaps = [b - a for a, b in zip(g["times"], g["times"][1:])
                if b - a > 3600]
        mean_gap = (sum(gaps) / len(gaps) / 86400.0) if gaps else 0
        if mean_gap and mean_gap <= 1.6:
            cron, when = "0 9 * * *", "every day at 9:00"
        elif mean_gap and 5 <= mean_gap <= 9:
            common = max(set(wd), key=wd.count)
            cron = "0 9 * * %d" % ((common + 1) % 7)
            when = "every %s at 9:00" % DAYS[common]
        else:
            continue
        key = hashlib.sha1(re.sub(r"\W+", " ", g["request"].lower())
                           .encode()).hexdigest()[:12]
        out.append({"key": key, "request": g["request"], "cron": cron,
                    "when": when, "days": len(days)})
    return out


def next_offer(store, now=None):
    """The one suggestion to offer now, or None. Marks it offered."""
    now = now or time.time()
    init(store)
    recent = store.db.execute(
        "SELECT 1 FROM suggestions WHERE offered_ts>?",
        (now - 86400,)).fetchone()
    if recent:
        return None
    for c in detect(store, now):
        row = store.db.execute("SELECT status FROM suggestions WHERE key=?",
                               (c["key"],)).fetchone()
        if row:
            continue  # offered, accepted or declined before
        sid = uuid.uuid4().hex[:6]
        store.db.execute(
            "INSERT INTO suggestions (id, key, request, cron, when_text,"
            " status, offered_ts, created_ts) VALUES (?,?,?,?,?,?,?,?)",
            (sid, c["key"], c["request"], c["cron"], c["when"], "offered",
             now, now))
        store.db.commit()
        return {"id": sid, "text": (
            "I noticed you asked \"%s\" on %d different days. Want me to "
            "run it %s and send you the result? (yes / no)" % (
                c["request"][:80], c["days"], c["when"]))}
    return None


def pending_offer(store, now=None, max_age=48 * 3600):
    now = now or time.time()
    init(store)
    row = store.db.execute(
        "SELECT * FROM suggestions WHERE status='offered' AND offered_ts>?"
        " ORDER BY offered_ts DESC LIMIT 1", (now - max_age,)).fetchone()
    return dict(row) if row else None


def answer(store, scheduler, text, now=None):
    """Handle yes/no for the pending offer. Returns reply text, or None
    when there is no offer or the text is neither yes nor no."""
    offer = pending_offer(store, now)
    if offer is None:
        return None
    if YES.match(text):
        scheduler.add_cron("suggested", offer["cron"],
                           "RUN: " + offer["request"])
        store.db.execute("UPDATE suggestions SET status='accepted' WHERE id=?",
                         (offer["id"],))
        store.db.commit()
        return "Done. I will run it %s and send you the result." % \
            offer["when_text"]
    if NO.match(text):
        store.db.execute("UPDATE suggestions SET status='declined' WHERE id=?",
                         (offer["id"],))
        store.db.commit()
        return "Okay, I will not suggest that again."
    return None
