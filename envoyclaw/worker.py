"""The worker: one task, one shot, proof required.

The Envoy master spawns a worker as a subprocess for each task:
    python -m envoyclaw.worker TASK_ID --home HOME

The worker claims its task, asks the configured model for a plan
(commands to run plus proof commands that demonstrate success),
executes the plan inside the task's workspace, then submits the
result and proof to the ledger. It never marks anything done:
only the master's verification pass can do that.

Standard library only.
"""

import argparse
import json
import os
import subprocess
import sys

from .config import load_config
from .learn import Learner
from .ledger import Ledger
from .prefs import Prefs
from .providers import (ProviderChain, ProviderError, chat_kind,
                        parse_json_reply)
from .safety import check_command

PLAN_PROMPT = """You are a worker agent. You receive one task and must complete it
with shell commands inside a workspace directory, then prove it worked.

Reply with ONE JSON object and nothing else:
{
  "summary": "one sentence on what you did",
  "commands": ["shell commands to do the work, in order"],
  "proof_commands": ["shell commands that exit 0 only if the work is correct"]
}

Rules: commands run in the workspace with a timeout; prefer small,
checkable steps; proof must be real (run the tests, grep the output,
curl the endpoint), not an echo of the task text.

Task: %s

Instructions: %s
%s"""


def execute_plan(plan, cwd, timeout=120):
    """Run plan commands in order; stop at the first failure."""
    log = []
    for cmd in plan.get("commands", []):
        ok, reason = check_command(cmd)
        if not ok:
            log.append("REFUSED %s: %s" % (cmd, reason))
            return False, "\n".join(log)
        try:
            proc = subprocess.run(cmd, shell=True, cwd=cwd, timeout=timeout,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
            log.append("$ %s (exit %d)\n%s" % (cmd, proc.returncode,
                                               (proc.stdout or "")[-2000:]))
            if proc.returncode != 0:
                return False, "\n".join(log)
        except subprocess.TimeoutExpired:
            log.append("$ %s (timed out)" % cmd)
            return False, "\n".join(log)
    return True, "\n".join(log)


def _learn_if_final(learner, ledger, task_id):
    """Only a task that ran out of attempts yields a (failure) lesson."""
    if learner is None:
        return
    task = ledger.get(task_id)
    if task is not None and task["status"] == "failed":
        learner.finish(dict(task))


def run_task(home, task_id, chain=None):
    ledger = Ledger(os.path.join(home, "ledger.db"))
    worker_name = "worker-%s" % os.getpid()
    task = ledger.claim_id(task_id, worker_name)
    if task is None:
        ledger.close()
        return 1  # already claimed elsewhere
    workspace = os.path.join(home, "workspace", task_id)
    os.makedirs(workspace, exist_ok=True)

    if chain is None:
        chain = ProviderChain.from_config(
            load_config(home).get("providers", []), home=home)
    extra = ""
    learner = None
    try:
        learner = Learner(home, chain=chain)
        texts, ids = learner.lessons_for(task["title"] + " "
                                         + task["instructions"])
        learner.store.mark_used(task_id, ids)
        if texts:
            extra += ("\nLessons from past tasks (advice, may be wrong):\n"
                      + "\n".join("- " + t for t in texts) + "\n")
        extra += learner.store.rules_block(task["title"])
        extra += Prefs(learner.store).block()
    except Exception:
        extra = ""  # learning is a bonus, never a blocker
    try:
        reply = chat_kind(chain, "worker", [
            {"role": "user",
             "content": PLAN_PROMPT % (task["title"], task["instructions"],
                                       extra)}])
        plan = parse_json_reply(reply)
    except (ProviderError, ValueError, KeyError) as e:
        ledger.reject(task_id, "worker could not make a plan: %s" % e)
        _learn_if_final(learner, ledger, task_id)
        ledger.close()
        return 1

    ok, log = execute_plan(plan, workspace)
    if not ok:
        ledger.reject(task_id, "plan failed:\n" + log[-3000:])
        _learn_if_final(learner, ledger, task_id)
        ledger.close()
        return 1

    proof = {"commands": plan.get("proof_commands", []),
             "notes": plan.get("summary", "")}
    ledger.submit_result(task_id, plan.get("summary", ""), proof)
    ledger._event(task_id, "worklog", log[-3000:])
    ledger.db.commit()
    ledger.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="envoy-worker")
    p.add_argument("task_id")
    p.add_argument("--home", default=os.environ.get(
        "ENVOYCLAW_HOME", os.path.expanduser("~/.envoyclaw")))
    args = p.parse_args(argv)
    return run_task(args.home, args.task_id)


if __name__ == "__main__":
    sys.exit(main())
