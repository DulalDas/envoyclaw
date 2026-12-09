"""The Envoy master agent.

The master owns the ledger and the owner's attention. Its loop:
  1. recover()   - a crash never strands work
  2. reverify()  - re-run proofs on everything in VERIFYING
  3. dispatch()  - spawn worker subprocesses for runnable tasks,
                   up to max_workers at a time
  4. report()    - a one-paragraph state summary for the owner

plan() turns an owner's goal into dependency-ordered tasks using the
configured model; with no model configured it files one task verbatim,
which keeps every code path testable offline.

Standard library only.
"""

import json
import os
import subprocess
import sys

from . import selfeval
from .config import load_config
from .learn import Learner
from .ledger import DONE, PENDING, VERIFYING, Ledger
from .providers import ProviderChain, ProviderError, chat_kind
from .verify import run_proof

DECOMPOSE_PROMPT = """You divide a goal into concrete tasks for worker agents.
Reply with ONE JSON array, nothing else:
[{"title": "...", "instructions": "...", "depends_on": [0-based indexes of tasks that must finish first]}]
Keep it lean: 1-6 tasks, each independently verifiable by a shell command.

Goal: %s
"""


class Master:
    def __init__(self, home, chain=None):
        self.home = home
        self.ledger = Ledger(os.path.join(home, "ledger.db"))
        self.config = load_config(home)
        if chain is None:
            chain = ProviderChain.from_config(self.config.get("providers", []),
                                         home=home)
        self.chain = chain

    def close(self):
        self.ledger.close()

    def _learner(self):
        try:
            return Learner(self.home, chain=self.chain)
        except Exception:
            return None

    def plan(self, goal):
        """Decompose a goal into ledger tasks. Returns task ids."""
        try:
            reply = chat_kind(
                self.chain, "plan",
                [{"role": "user", "content": DECOMPOSE_PROMPT % goal}])
            items = self._parse_array(reply)
        except (ProviderError, ValueError, KeyError):
            items = [{"title": goal[:80], "instructions": goal,
                      "depends_on": []}]
        ids = []
        for item in items:
            deps = [ids[i] for i in item.get("depends_on", [])
                    if isinstance(i, int) and 0 <= i < len(ids)]
            ids.append(self.ledger.add_task(
                item.get("title", goal[:80]),
                instructions=item.get("instructions", goal),
                depends_on=deps))
        return ids

    @staticmethod
    def _parse_array(text):
        text = text.strip()
        if text.startswith("```"):
            text = "\n".join(l for l in text.split("\n")
                             if not l.strip().startswith("```"))
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end <= start:
            raise ValueError("no JSON array in reply")
        return json.loads(text[start:end + 1])

    def reverify(self):
        """Re-run proofs for submitted results; accept or reject."""
        outcomes = []
        for task in self.ledger.list_tasks(VERIFYING):
            proof = json.loads(task["proof"] or "{}")
            workspace = os.path.join(self.home, "workspace", task["id"])
            os.makedirs(workspace, exist_ok=True)
            ok, report = run_proof(proof, workspace)
            learner = self._learner()
            if ok:
                note = ""
                if self.config.get("self_eval", True):
                    try:
                        note = selfeval.check(
                            self.chain, task["title"] + " " +
                            task["instructions"], report,
                            task["result"] or "", use_model=False)
                    except Exception:
                        note = ""
                self.ledger.accept(task["id"], notes="proof re-run passed")
                if note:
                    self.ledger._event(task["id"], "selfeval_doubt", note)
                    self.ledger.db.commit()
                if learner is not None:
                    learner.finish(dict(self.ledger.get(task["id"])))
            else:
                self.ledger.reject(task["id"],
                                   "proof re-run failed: " + report[-1500:])
                after = self.ledger.get(task["id"])
                if learner is not None and after["status"] == "failed":
                    learner.finish(dict(after))
            outcomes.append((task["id"], ok))
        return outcomes

    def dispatch(self):
        """Spawn worker subprocesses for runnable tasks."""
        max_workers = int(self.config.get("max_workers", 3))
        running = len(self.ledger.list_tasks("running"))
        spawned = []
        while running < max_workers:
            task = self.ledger.claim("master")
            if task is None:
                break
            # Hand the task back as pending and let the worker claim it
            # by id, so the lease belongs to the worker process.
            self.ledger.db.execute(
                "UPDATE tasks SET status=?, worker=NULL, lease_until=NULL,"
                " attempts=attempts-1 WHERE id=?", (PENDING, task["id"]))
            self.ledger.db.commit()
            subprocess.Popen(
                [sys.executable, "-m", "envoyclaw.worker", task["id"],
                 "--home", self.home],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            spawned.append(task["id"])
            running += 1
        return spawned

    def step(self):
        """One full master cycle."""
        self.ledger.recover()
        outcomes = self.reverify()
        spawned = self.dispatch()
        return {"verified": outcomes, "spawned": spawned}

    def report(self):
        counts = self.ledger.summary()
        lines = ["Envoy report:"]
        lines.append("  pending %d | running %d | verifying %d | done %d"
                     " | failed %d" % (counts[PENDING], counts["running"],
                                       counts[VERIFYING], counts[DONE],
                                       counts["failed"]))
        blocked = self.ledger.blocked()
        if blocked:
            lines.append("  %d task(s) blocked on dependencies" % len(blocked))
        recent = self.ledger.events(limit=5)
        for e in recent:
            lines.append("  - %s %s: %s" % (e["kind"], e["task_id"] or "-",
                                            e["detail"][:80]))
        return "\n".join(lines)
