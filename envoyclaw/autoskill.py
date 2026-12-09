"""Auto skill creation: a job done three times becomes a skill proposal.

Scans accepted tasks. When 3 or more have similar titles it drafts a
SKILL.md from what actually worked (the shell commands in their work
logs), files it through the existing proposal flow (proof commands, then
owner approval with `approve proposal <id>`), and remembers the cluster
so it is proposed once.

Standard library only.
"""

import hashlib
import os
import re

from .learning import jaccard, terms
from .providers import ProviderError

MIN_CLUSTER = 3

SEEN_SCHEMA = """
CREATE TABLE IF NOT EXISTS autoskill_seen (key TEXT PRIMARY KEY, ts REAL);
"""

DRAFT_PROMPT = """Write a SKILL.md for an agent, for a job that was done successfully
%d times. Format: first line "---", then "name: <short-kebab-name>", then
"description: <one line: when to use it>", then "---", then a short
Markdown body with numbered steps, the useful commands, and a "How to
prove it worked" section. Be concrete, under 40 lines.

Task titles: %s
Commands that worked last time:
%s
"""


def slug(titles):
    words = []
    for t in titles:
        for w in terms(t):
            if w not in words:
                words.append(w)
    return "-".join(words[:3]) or "task"


def clusters(tasks):
    out = []
    for t in tasks:
        for c in out:
            if jaccard(c[0]["title"], t["title"]) >= 0.5:
                c.append(t)
                break
        else:
            out.append([t])
    return [c for c in out if len(c) >= MIN_CLUSTER]


def worked_commands(ledger, task_id):
    cmds = []
    for e in ledger.events(task_id=task_id, limit=20):
        if e["kind"] == "worklog":
            cmds += re.findall(r"^\$ (.+?) \(exit 0\)", e["detail"], re.M)
    return cmds


def fallback_body(name, titles, cmds, n):
    steps = "\n".join("%d. `%s`" % (i + 1, c) for i, c in
                      enumerate(cmds[:8])) or "1. (no commands recorded)"
    return ("---\nname: %s\ndescription: %s\n---\n# %s\n\nDone %d times "
            "successfully.\n\n## Steps\n\n%s\n\n## How to prove it worked\n\n"
            "Check the real output of the last step, not just the exit "
            "code.\n" % (name, titles[0][:90], name, n, steps))


def scan(home, ledger, learner, chain=None):
    """Propose a skill for each new cluster. Returns proposal ids."""
    from .ledger import DONE
    db = learner.store.db
    db.executescript(SEEN_SCHEMA)
    done = ledger.list_tasks(DONE)
    made = []
    for cluster in clusters(done):
        key = hashlib.sha1(slug([t["title"] for t in cluster])
                           .encode()).hexdigest()[:12]
        if db.execute("SELECT 1 FROM autoskill_seen WHERE key=?",
                      (key,)).fetchone():
            continue
        name = slug([t["title"] for t in cluster])
        titles = [t["title"] for t in cluster]
        cmds = worked_commands(ledger, cluster[-1]["id"])
        body = None
        if chain is not None:
            try:
                body = chain.chat([{"role": "user", "content": DRAFT_PROMPT % (
                    len(cluster), "; ".join(titles[:5]),
                    "\n".join(cmds[:10]) or "(none recorded)")}],
                    max_tokens=700).strip()
            except ProviderError:
                body = None
        if not body or not body.startswith("---") or "name:" not in body:
            body = fallback_body(name, titles, cmds, len(cluster))
        pid = learner.propose_skill_change(
            name, body, "auto-drafted: %d similar tasks succeeded" %
            len(cluster),
            ["grep -q '^name: ' SKILL.md.new",
             "grep -q '^description: ' SKILL.md.new",
             "test $(wc -c < SKILL.md.new) -gt 80"])
        passed = learner.review_proposal(pid)
        if passed:
            # apply_proposal applies by itself only when the config opts in
            # (auto_apply_skill_changes); otherwise it waits for approval.
            ok, why = learner.apply_proposal(
                pid, os.path.join(home, "skills"))
            if ok:
                learner.store.log_change(
                    "skill", pid, "new skill '%s' applied (%s)" % (
                        name, "proof passed, %d similar tasks" % len(cluster)))
        db.execute("INSERT INTO autoskill_seen (key, ts) VALUES (?, ?)",
                   (key, __import__("time").time()))
        db.commit()
        made.append(pid)
    return made
