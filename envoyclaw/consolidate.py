"""Nightly memory consolidation.

Once a day (the daemon calls it with the lesson pass):
1. Summarize the day's owner requests and outcomes into a few bullets in
   memory/journal.md. With a model: a short summary. Without: counts and
   the tool mix, so the journal never has holes.
2. Remove exact-duplicate note lines from memory files.
3. Run lesson quality control.

It only ever appends to the journal and drops exact duplicates; it never
rewrites or deletes a note the owner wrote.

Standard library only.
"""

import json
import os
import time

from .memory import Memory
from .providers import ProviderError

SUMMARY_PROMPT = """Summarize this day of an assistant's work for its owner's long-term
memory: at most 5 short bullets, facts and decisions only (what was asked,
what worked, what he corrected), no pleasantries.

%s
"""


def day_digest(store, since):
    runs = store.db.execute(
        "SELECT request, reply, tools, rating FROM runs WHERE ts>=?"
        " ORDER BY ts", (since,)).fetchall()
    lines, tools = [], {}
    for r in runs:
        for t in json.loads(r["tools"] or "[]"):
            tools[t] = tools.get(t, 0) + 1
        mark = {1: " [thumbs up]", -1: " [thumbs down]"}.get(r["rating"], "")
        lines.append("- asked: %s%s" % (r["request"][:100], mark))
    return runs, lines, tools


def run(home, store, chain=None, now=None):
    now = now or time.time()
    stamp = os.path.join(home, "consolidate.ts")
    since = now - 86400
    runs, lines, tools = day_digest(store, since)
    summary = None
    if runs:
        if chain is not None:
            try:
                summary = chain.chat([{"role": "user", "content":
                                       SUMMARY_PROMPT % "\n".join(lines[:40])}],
                                     max_tokens=300).strip()
            except ProviderError:
                summary = None
        if not summary:
            mix = ", ".join("%s x%d" % kv for kv in sorted(tools.items()))
            summary = "%d request(s). Tools used: %s." % (
                len(runs), mix or "none")
        Memory(home).remember("journal", summary.replace("\n", " "))
    removed = Memory(home).dedupe()
    qc = store.qc(now)
    with open(stamp, "w") as f:
        f.write(str(now))
    return {"runs": len(runs), "journal": bool(runs), "dupes_removed": removed,
            "lessons": qc}
