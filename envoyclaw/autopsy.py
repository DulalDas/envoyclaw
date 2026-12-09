"""Failure autopsy: why did this task fail, in one honest paragraph.

When a task runs out of attempts, EnvoyClaw reads its ledger events and
work log, classifies the root cause with plain rules (no model needed),
writes <home>/autopsies/<task>.md and files a ledger event. The cause
class feeds the lesson, so the next similar task gets real advice.

Causes: safety_block, no_plan (model/provider), timeout, missing_tool,
rate_limit, network, bad_proof, command_failed, unknown.

Standard library only.
"""

import os
import re
import time

RULES = [
    ("safety_block", re.compile(r"REFUSED "),
     "A command was blocked by the safety filter. Rephrase the task to use "
     "allowed commands or ask the owner."),
    ("rate_limit", re.compile(r"HTTP 429|rate.?limit|quota", re.I),
     "A provider or site rate-limited the work. Retry later or fall back to "
     "another provider."),
    ("no_plan", re.compile(r"could not make a plan|all providers failed|"
                           r"no providers configured|malformed response", re.I),
     "The model chain did not return a usable plan. Check provider keys and "
     "the fallback chain."),
    ("timeout", re.compile(r"timed out", re.I),
     "A command or proof ran past its timeout. Split the task into smaller "
     "steps."),
    ("missing_tool", re.compile(r"command not found|No such file or directory"
                                r"|ModuleNotFoundError", re.I),
     "A needed program or file was missing. Install it or change the plan to "
     "use what exists."),
    ("network", re.compile(r"Temporary failure in name resolution|"
                           r"Connection refused|Network is unreachable|"
                           r"Could not resolve host", re.I),
     "The network call failed. Check connectivity before blaming the plan."),
    ("bad_proof", re.compile(r"proof re-run failed|proof has no commands",
                             re.I),
     "The work ran but its proof did not pass. The proof may be wrong or the "
     "result incomplete; make the proof check the real output."),
    ("command_failed", re.compile(r"\(exit [1-9]\d*\)"),
     "A plan command exited non-zero. Read its output before retrying."),
]


def classify(text):
    for cause, rx, advice in RULES:
        m = rx.search(text)
        if m:
            start = max(0, m.start() - 120)
            return cause, text[start:m.end() + 160].strip(), advice
    return "unknown", text[-300:].strip(), \
        "No known pattern. Read the events and decide by hand."


def autopsy(home, ledger, task):
    """Write the report for a failed task. Returns the report dict."""
    tid = task["id"]
    events = ledger.events(task_id=tid, limit=30)
    blob = "\n".join("[%s] %s" % (e["kind"], e["detail"])
                     for e in reversed(events))
    blob += "\n" + (task.get("result") or "")
    cause, evidence, advice = classify(blob)
    rep = {"task_id": tid, "title": task["title"], "cause": cause,
           "evidence": evidence, "advice": advice,
           "attempts": task.get("attempts")}
    d = os.path.join(home, "autopsies")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, tid + ".md"), "w", encoding="utf-8") as f:
        f.write("# Autopsy: %s\n\n- task: %s\n- when: %s\n- attempts: %s\n"
                "- cause: **%s**\n\n## Evidence\n\n```\n%s\n```\n\n"
                "## Advice\n\n%s\n" % (
                    task["title"], tid, time.strftime("%Y-%m-%d %H:%M"),
                    task.get("attempts"), cause, evidence[-800:], advice))
    ledger._event(tid, "autopsy", "%s: %s" % (cause, advice))
    ledger.db.commit()
    return rep


def list_autopsies(home, limit=10):
    d = os.path.join(home, "autopsies")
    if not os.path.isdir(d):
        return []
    out = []
    for name in sorted(os.listdir(d), reverse=True)[:limit]:
        with open(os.path.join(d, name), encoding="utf-8") as f:
            head = f.read(400)
        m = re.search(r"cause: \*\*(\w+)\*\*", head)
        t = re.search(r"# Autopsy: (.+)", head)
        out.append((name[:-3], m.group(1) if m else "?",
                    t.group(1) if t else ""))
    return out
