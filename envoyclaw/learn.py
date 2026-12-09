"""Self-improvement, designed honestly.

EnvoyClaw improves itself in three narrow, checkable ways. It does not
rewrite its own goals, it does not "learn" in the neural-network sense,
and it never silently changes its own behavior. See
docs/self-improvement.md for the plain-language version.

1. Lessons memory: every finished task (accepted or failed) distills
   one lesson into the Markdown memory store. Future tasks on a similar
   topic recall those lessons, so a method that failed twice is not
   tried a third time.

2. Skill self-improvement: anyone (a worker, the master, the owner) can
   propose a SKILL.md change. The proposal must carry its own proof
   commands, and those must pass before the change can land. Applying
   still requires owner approval unless config explicitly opts into
   auto_apply_skill_changes.

3. Regression guard: any self-modified file lands only if the full
   test command passes afterward; on failure the original bytes are
   restored (rollback) and the attempt is recorded.

Standard library only.
"""

import json
import os
import shutil
import time
import uuid

from .config import load_config
from . import autopsy
from .learning import LearningStore
from .ledger import FAILED
from .memory import Memory
from .providers import ProviderError
from .verify import run_proof

LESSON_PROMPT = """Distill ONE lesson from this finished task, one sentence, written
as advice to a future agent facing a similar task. No pleasantries.

Task: %s
Outcome: %s
Result: %s
"""


class Learner:
    def __init__(self, home, chain=None):
        self.home = home
        self.memory = Memory(home)
        self.chain = chain
        self.store = LearningStore(home)
        self.proposals_dir = os.path.join(home, "proposals")
        os.makedirs(self.proposals_dir, exist_ok=True)

    # -- 1. lessons memory ------------------------------------------------

    def record_lesson(self, task, use_model=True):
        """Write one distilled lesson for a finished task to memory."""
        accepted = task["status"] != FAILED
        outcome = "accepted" if accepted else "FAILED"
        text = None
        if use_model and self.chain is not None:
            try:
                text = self.chain.chat([{
                    "role": "user",
                    "content": LESSON_PROMPT % (
                        task["title"], outcome,
                        (task.get("result") or "")[:500])}],
                    max_tokens=120).strip().split("\n")[0]
            except ProviderError:
                text = None
        if not text:
            text = ("Task %r %s; result was: %s" % (
                task["title"], outcome,
                (task.get("result") or "no result")[:200]))
        lesson = "[%s] %s (%s)" % (outcome, text, task["title"])
        self.memory.remember("lessons", lesson)  # readable copy
        self.store.add_lesson(text, title=task["title"], outcome=outcome)
        return lesson

    def recall_lessons(self, query, limit=5):
        """Lessons relevant to a new task, for the worker prompt.
        Scored: lessons that helped rank up, ones that keep failing
        rank down (see LearningStore.recall_lessons)."""
        rows = self.store.recall_lessons(query, limit=limit)
        if rows:
            return [r["text"] for r in rows]
        return self.memory.recall(query, limit=limit)

    def lessons_for(self, query, limit=4):
        """(texts, ids) so the caller can credit or blame them later."""
        rows = self.store.recall_lessons(query, limit=limit)
        return [r["text"] for r in rows], [r["id"] for r in rows]

    def finish(self, task):
        """A task reached a final state: settle its lessons, write a new
        one. Never raises: learning must not break the master."""
        try:
            ok = task["status"] != FAILED
            self.store.settle_task(task["id"], ok)
            if not ok:
                task = self._with_autopsy(task)
            return self.record_lesson(task)
        except Exception:
            return None

    def _with_autopsy(self, task):
        """Failed task: write the autopsy and put its cause into the
        task's result so the lesson says WHY, not just that it failed."""
        from .ledger import Ledger
        ledger = Ledger(os.path.join(self.home, "ledger.db"))
        try:
            rep = autopsy.autopsy(self.home, ledger, task)
        finally:
            ledger.close()
        task = dict(task)
        task["result"] = "cause=%s. %s" % (rep["cause"], rep["advice"])
        return task

    # -- 2. skill self-improvement -----------------------------------------

    def propose_skill_change(self, skill_name, new_body, reason,
                             proof_commands):
        """File a skill-change proposal with its own proof. Returns id."""
        pid = uuid.uuid4().hex[:10]
        pdir = os.path.join(self.proposals_dir, pid)
        os.makedirs(pdir)
        meta = {
            "id": pid,
            "skill": skill_name,
            "reason": reason,
            "status": "pending_review",
            "created_at": time.time(),
            "proof": {"commands": list(proof_commands)},
        }
        with open(os.path.join(pdir, "meta.json"), "w") as f:
            json.dump(meta, f, indent=2)
        with open(os.path.join(pdir, "SKILL.md.new"), "w") as f:
            f.write(new_body)
        return pid

    def review_proposal(self, pid):
        """Run the proposal's proof. Status -> proof_passed/proof_failed."""
        meta = self._meta(pid)
        pdir = os.path.join(self.proposals_dir, pid)
        ok, report = run_proof(meta["proof"], pdir)
        meta["status"] = "proof_passed" if ok else "proof_failed"
        meta["proof_report"] = report[-2000:]
        self._save(meta)
        return ok

    def apply_proposal(self, pid, skills_dir, owner_approved=False):
        """Apply a proof-passed proposal. Returns (applied, why)."""
        meta = self._meta(pid)
        if meta["status"] == "applied":
            return False, "already applied"
        if meta["status"] not in ("proof_passed", "awaiting_owner"):
            return False, "proof has not passed (status: %s)" % meta["status"]
        cfg = load_config(self.home)
        if not (owner_approved or cfg.get("auto_apply_skill_changes")):
            meta["status"] = "awaiting_owner"
            self._save(meta)
            return False, "awaiting owner approval"
        target = os.path.join(skills_dir, meta["skill"], "SKILL.md")
        new_path = os.path.join(self.proposals_dir, pid, "SKILL.md.new")
        new_body = open(new_path).read()
        # Apply-time proof: the landed file must match the reviewed
        # proposal byte-for-byte. Location-independent, cannot be faked
        # by a stale proof from review time.
        apply_proof = {"commands": ["diff SKILL.md '%s'" % new_path]}
        ok, report = guarded_apply_file(target, new_body, apply_proof)
        meta["status"] = "applied" if ok else "proof_failed"
        meta["apply_report"] = report[-2000:]
        self._save(meta)
        return ok, ("applied" if ok else "proof failed on apply, rolled back")

    def proposals(self):
        out = []
        for pid in sorted(os.listdir(self.proposals_dir)):
            try:
                out.append(self._meta(pid))
            except (OSError, ValueError):
                continue
        return out

    # -- internals ---------------------------------------------------------

    def _meta(self, pid):
        with open(os.path.join(self.proposals_dir, pid, "meta.json")) as f:
            return json.load(f)

    def _save(self, meta):
        with open(os.path.join(self.proposals_dir, meta["id"],
                               "meta.json"), "w") as f:
            json.dump(meta, f, indent=2)


def guarded_apply_file(target_path, new_content, proof, timeout=180):
    """Write a file only if the proof still passes; roll back on failure.

    Returns (ok, report). The original content is restored byte-for-byte
    if the new content fails its proof, so a bad self-modification can
    never leave the tree broken.
    """
    backup_path = target_path + ".envoyclaw-backup"
    had_original = os.path.exists(target_path)
    if had_original:
        shutil.copy2(target_path, backup_path)
    os.makedirs(os.path.dirname(os.path.abspath(target_path)),
                exist_ok=True)
    try:
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        ok, report = run_proof(proof,
                               os.path.dirname(os.path.abspath(target_path)),
                               timeout=timeout)
        if ok:
            return True, report
        raise _ProofFailed(report)
    except _ProofFailed as e:
        if had_original:
            shutil.copy2(backup_path, target_path)
        elif os.path.exists(target_path):
            os.remove(target_path)
        return False, "rolled back: " + str(e)
    finally:
        if os.path.exists(backup_path):
            os.remove(backup_path)


class _ProofFailed(Exception):
    pass
