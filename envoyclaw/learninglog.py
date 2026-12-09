"""The public learning log: proof the learning is real, without private text.

Built only from counts and rates in learning.db: no request, reply, rule
or lesson text ever goes in. Safe to publish in the repo.

    python -m envoyclaw learning-log --out docs/learning-log.md

Standard library only.
"""

import time

from . import autopsy
from .routing import ProviderStats


def build(home, store, now=None):
    now = now or time.time()
    db = store.db
    one = lambda q, *a: db.execute(q, a).fetchone()[0]
    runs = one("SELECT COUNT(*) FROM runs")
    up = one("SELECT COUNT(*) FROM runs WHERE rating=1")
    down = one("SELECT COUNT(*) FROM runs WHERE rating=-1")
    rules = one("SELECT COUNT(*) FROM corrections WHERE active=1")
    lessons = one("SELECT COUNT(*) FROM lessons WHERE status='active'")
    merged = one("SELECT COUNT(*) FROM lessons WHERE status='merged'")
    expired = one("SELECT COUNT(*) FROM lessons WHERE status='expired'")
    helped = one("SELECT COALESCE(SUM(helped),0) FROM lessons")
    failed = one("SELECT COALESCE(SUM(failed),0) FROM lessons")
    try:
        cases = one("SELECT COUNT(*) FROM suite_cases")
    except Exception:
        cases = 0
    lines = ["# Learning log", "",
             "Generated %s by `python -m envoyclaw learning-log`. Counts and "
             "rates only; no private text." % time.strftime(
                 "%Y-%m-%d", time.localtime(now)), "",
             "| Signal | Value |", "|---|---|",
             "| Requests handled | %d |" % runs,
             "| Thumbs up / down | %d / %d |" % (up, down),
             "| Standing rules taught by corrections | %d |" % rules,
             "| Lessons active / merged / expired | %d / %d / %d |" % (
                 lessons, merged, expired),
             "| Lessons credited / blamed after tasks | %d / %d |" % (
                 helped, failed),
             "| Regression-suite cases | %d |" % cases, ""]
    if up + down:
        lines.append("Approval rate: %d%% of rated answers." % round(
            100.0 * up / (up + down)))
        lines.append("")
    try:
        week = ProviderStats(store).week_summary(now)
    except Exception:
        week = {}
    if week:
        lines += ["## Model reliability, last 7 days", "",
                  "| Provider | OK calls | Total |", "|---|---|---|"]
        for name, (ok, n) in sorted(week.items()):
            lines.append("| %s | %d | %d |" % (name, ok, n))
        lines.append("")
    causes = {}
    for _, cause, _ in autopsy.list_autopsies(home, 200):
        causes[cause] = causes.get(cause, 0) + 1
    if causes:
        lines += ["## Failed tasks by cause", ""]
        lines += ["- %s: %d" % kv for kv in sorted(causes.items())]
        lines.append("")
    return "\n".join(lines)
