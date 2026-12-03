"""The brain: routes one owner message to the right part of EnvoyClaw
and produces the reply text. Pure functions where possible so every
route is testable offline; the channel layer only does I/O.

Commands the brain understands:
  status                        -> master report
  remember ...                  -> memory store
  what do you remember about X  -> memory recall
  remind me ...                 -> scheduler (once)
  every <cron> do ...           -> scheduler (cron)   [advanced]
  jobs                          -> list scheduled jobs
  cancel job <id>               -> remove a job
  research X / look up X        -> sourced web research
  summarize <url>               -> fetch + model summary
  tasks                         -> open task list
  proposals                     -> self-improvement proposals pending
  approve proposal <id>         -> apply a proof-passed skill change
  anything else                 -> a goal: planned into tasks and worked on
"""

import re

from ..config import load_config
from ..learn import Learner
from ..master import Master
from ..memory import Memory
from ..scheduler import Scheduler
from .reminders import parse_reminder
from .research import fetch_excerpt, research


class Brain:
    def __init__(self, home, chain=None):
        self.home = home
        self.chain = chain
        self.memory = Memory(home)

    def handle(self, sender, text):
        """Return the reply for one inbound owner message."""
        text = (text or "").strip()
        low = text.lower()

        if low in ("status", "report"):
            master = Master(self.home, chain=self.chain)
            out = master.report()
            master.close()
            return out

        if low.startswith("remember "):
            note = text[len("remember "):].strip()
            if not note:
                return "Remember what?"
            topic, _, body = note.partition(":")
            if body:
                self.memory.remember(topic.strip(), body.strip())
            else:
                self.memory.remember("notes", note)
            return "Noted."

        if low.startswith(("what do you remember", "recall")):
            hits = self.memory.recall(text)
            return "\n".join(hits) if hits else "Nothing stored about that."

        if low.startswith("remind me"):
            run_at, note = parse_reminder(text)
            if run_at is None:
                return note  # the parser's honest refusal
            sched = Scheduler(self.home)
            sched.add_once("reminder", run_at, "REMINDER: " + note)
            sched.close()
            import time as _t
            when = _t.strftime("%a %d %b %Y, %H:%M", _t.localtime(run_at))
            return "Reminder set for %s: %s" % (when, note)

        if low == "jobs":
            sched = Scheduler(self.home)
            jobs = sched.list_jobs()
            sched.close()
            if not jobs:
                return "No scheduled jobs."
            return "\n".join("%s  %-9s %s" % (j["id"], j["kind"],
                                              j["prompt"][:60])
                             for j in jobs)

        if low.startswith("cancel job "):
            job_id = text.split()[-1]
            sched = Scheduler(self.home)
            ok = sched.remove(job_id)
            sched.close()
            return "Job cancelled." if ok else "No job with that id."

        if low.startswith(("research ", "look up ")):
            query = text.split(None, 1)[1]
            try:
                answer, sources = research(query, chain=self.chain)
            except IOError as e:
                return "Research could not run: %s" % e
            out = answer
            if sources:
                out += "\n\nSources:\n" + "\n".join(
                    "- " + s for s in sources)
            return out

        m = re.match(r"(?i)summari[sz]e\s+(https?://\S+)", text)
        if m:
            url = m.group(1)
            excerpt = fetch_excerpt(url)
            if not excerpt:
                return "Could not fetch that page."
            if self.chain is None:
                return excerpt[:1500]
            summary = self.chain.chat([{
                "role": "user",
                "content": "Summarize this page in 5 bullet points,"
                           " keeping names and numbers exact:\n\n"
                           + excerpt}])
            return summary + "\n\nSource: " + url

        if low == "tasks":
            master = Master(self.home, chain=self.chain)
            tasks = [t for t in master.ledger.list_tasks()
                     if t["status"] not in ("done", "cancelled")]
            master.close()
            if not tasks:
                return "No open tasks."
            return "\n".join("%s  %-10s %s" % (t["id"], t["status"],
                                               t["title"][:50])
                             for t in tasks)

        if low == "proposals":
            learner = Learner(self.home, chain=self.chain)
            props = learner.proposals()
            if not props:
                return "No self-improvement proposals."
            return "\n".join("%s  %-15s %s: %s" % (
                p["id"], p["status"], p["skill"], p["reason"][:50])
                for p in props)

        if low.startswith("approve proposal "):
            pid = text.split()[-1]
            learner = Learner(self.home, chain=self.chain)
            import os
            skills_dir = os.path.join(self.home, "skills")
            ok, why = learner.apply_proposal(pid, skills_dir,
                                             owner_approved=True)
            return ("Proposal applied." if ok
                    else "Not applied: " + why)

        # Default: a goal for the master to plan and dispatch.
        master = Master(self.home, chain=self.chain)
        ids = master.plan(text)
        spawned = master.step()["spawned"]
        master.close()
        return ("On it. Planned %d task(s), %d worker(s) started. "
                "Ask 'status' any time." % (len(ids), len(spawned)))


def is_owner(cfg, sender):
    """Owner allowlist: only configured numbers may talk to the Envoy."""
    owners = cfg.get("owner_numbers", [])
    norm = sender.lstrip("+")
    return any(norm == o.lstrip("+") for o in owners)
