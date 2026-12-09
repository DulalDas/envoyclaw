"""The weekly self-review: what happened, what it learned, what it proposes.

One short message to the owner every 7 days, plain text, with the exact
words that approve or reject anything waiting on him.

Standard library only.
"""

import json
import os
import time

from . import autopsy, tuning
from .routing import ProviderStats

WEEK = 7 * 86400


def build(home, store, learner=None, now=None):
    now = now or time.time()
    since = now - WEEK
    db = store.db
    runs = db.execute("SELECT COUNT(*) FROM runs WHERE ts>?",
                      (since,)).fetchone()[0]
    up = db.execute("SELECT COUNT(*) FROM runs WHERE ts>? AND rating=1",
                    (since,)).fetchone()[0]
    down = db.execute("SELECT COUNT(*) FROM runs WHERE ts>? AND rating=-1",
                      (since,)).fetchone()[0]
    rules = db.execute("SELECT COUNT(*) FROM corrections WHERE ts>? AND "
                       "active=1", (since,)).fetchone()[0]
    lessons = db.execute("SELECT COUNT(*) FROM lessons WHERE status="
                         "'active'").fetchone()[0]
    tools = {}
    for r in db.execute("SELECT tools FROM runs WHERE ts>?", (since,)):
        for t in json.loads(r["tools"] or "[]"):
            tools[t] = tools.get(t, 0) + 1
    lines = ["Weekly review", "- %d request(s), thumbs %d up / %d down" % (
        runs, up, down),
        "- learned %d new rule(s); %d active lesson(s)" % (rules, lessons)]
    if tools:
        lines.append("- most used: " + ", ".join(
            "%s x%d" % kv for kv in sorted(tools.items(),
                                           key=lambda kv: -kv[1])[:4]))
    fails = [a for a in autopsy.list_autopsies(home, 20)]
    if fails:
        causes = {}
        for _, cause, _ in fails:
            causes[cause] = causes.get(cause, 0) + 1
        lines.append("- failed tasks by cause: " + ", ".join(
            "%s x%d" % kv for kv in causes.items()))
    try:
        week = ProviderStats(store).week_summary(now)
        for name, (ok, n) in sorted(week.items()):
            lines.append("- model %s: %d/%d calls ok" % (name, ok, n))
    except Exception:
        pass
    changes = store.changes(since)
    if changes:
        lines.append("Changes I made to myself this week:")
        lines += ["  * [%s] %s" % (c["kind"], c["summary"][:160])
                  for c in changes]
        lines.append("  (say 'revert tuning' or 'forget rule <id>' to undo)")
    waiting = []
    if learner is not None:
        for p in learner.proposals():
            if p["status"] in ("proof_passed", "awaiting_owner"):
                waiting.append("skill proposal %s (%s): approve proposal %s"
                               % (p["id"], p["skill"], p["id"]))
    for m in tuning.proposals(home):
        if m["status"] == "proof_passed":
            waiting.append("prompt tuning %s: approve tuning %s"
                           % (m["id"], m["id"]))
    if waiting:
        lines.append("Waiting for your OK:")
        lines += ["  * " + w for w in waiting]
    else:
        lines.append("Nothing waiting for your OK.")
    return "\n".join(lines)


def due(home, now=None):
    now = now or time.time()
    stamp = os.path.join(home, "weekly_review.ts")
    if not os.path.exists(stamp):
        # First run: start the clock, first review in a week.
        with open(stamp, "w") as f:
            f.write(str(now))
        return False
    with open(stamp) as f:
        return now - float(f.read() or 0) >= WEEK


def mark(home, now=None):
    with open(os.path.join(home, "weekly_review.ts"), "w") as f:
        f.write(str(now or time.time()))
