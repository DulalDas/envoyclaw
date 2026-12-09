"""Regression suite: replay the owner's good runs before trusting a change.

Every thumbs-up on a run that used tools becomes a test case: the
request and the tools the router picked. replay() asks the CURRENT
router prompt to plan the same requests and compares the tool choices.
Any change to a prompt, skill or router rule can be gated on it:

    before = replay(...); apply the change; after = replay(...)
    gate(before, after) -> (ok, reason)

It checks routing, which is deterministic enough to compare. It does
not grade prose. The suite lives in learning.db next to the lessons.

Standard library only.
"""

import json
import time
import uuid

from .assistant import router as router_mod
from .learning import LearningStore

SUITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS suite_cases (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    request TEXT NOT NULL,
    expect_tools TEXT NOT NULL,
    source_run TEXT
);
"""


class Suite:
    def __init__(self, store):
        self.store = store
        store.db.executescript(SUITE_SCHEMA)
        store.db.commit()

    def add(self, request, tools, source_run=None):
        """Add a case; an identical request replaces the old expectation."""
        tools = sorted(set(tools))
        if not tools:
            return None
        db = self.store.db
        row = db.execute("SELECT id FROM suite_cases WHERE request=?",
                         (request,)).fetchone()
        if row:
            db.execute("UPDATE suite_cases SET expect_tools=?, ts=?"
                       " WHERE id=?", (json.dumps(tools), time.time(),
                                       row["id"]))
            db.commit()
            return row["id"]
        cid = uuid.uuid4().hex[:6]
        db.execute("INSERT INTO suite_cases (id, ts, request, expect_tools,"
                   " source_run) VALUES (?,?,?,?,?)",
                   (cid, time.time(), request[:1500], json.dumps(tools),
                    source_run))
        db.commit()
        return cid

    def add_from_run(self, run):
        try:
            tools = json.loads(run.get("tools") or "[]")
        except ValueError:
            tools = []
        return self.add(run["request"], tools, run["id"])

    def cases(self, limit=25):
        return [dict(r) for r in self.store.db.execute(
            "SELECT * FROM suite_cases ORDER BY ts DESC LIMIT ?", (limit,))]

    def remove(self, case_id):
        cur = self.store.db.execute("DELETE FROM suite_cases WHERE id=?",
                                    (case_id,))
        self.store.db.commit()
        return cur.rowcount > 0


def replay(suite, chain, cfg, limit=25):
    """Plan every stored request with the current router and compare."""
    results = []
    for case in suite.cases(limit):
        want = sorted(json.loads(case["expect_tools"]))
        steps = router_mod.plan(chain, cfg, case["request"], [])
        got = sorted(set(t for t, _ in (steps or [])))
        results.append({"id": case["id"], "request": case["request"],
                        "want": want, "got": got, "ok": got == want})
    passed = sum(1 for r in results if r["ok"])
    return {"total": len(results), "passed": passed, "cases": results}


def gate(before, after, tolerance=0):
    """A change may land only if it does not break cases that passed."""
    broke = [a for a, b in zip(after["cases"], before["cases"])
             if b["ok"] and not a["ok"]]
    if len(broke) > tolerance:
        return False, "would break %d passing case(s): %s" % (
            len(broke), "; ".join(c["request"][:40] for c in broke[:3]))
    return True, "%d/%d cases pass (was %d/%d)" % (
        after["passed"], after["total"], before["passed"], before["total"])


def format_report(rep):
    if not rep["total"]:
        return "The suite is empty. Thumbs-up a tool-using answer to add a case."
    lines = ["Regression suite: %d/%d pass" % (rep["passed"], rep["total"])]
    for c in rep["cases"]:
        if not c["ok"]:
            lines.append("- FAIL %s: wanted %s, router chose %s"
                         % (c["request"][:50], c["want"], c["got"]))
    return "\n".join(lines)
