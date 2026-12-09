"""Prompt self-tuning, with a test and the owner's approval.

The router prompt has a slot for "learned routing hints", a small text
file at <home>/prompt_overrides/router_hints.md. The system may PROPOSE
new hint lines from evidence (answers he rated down, rules he taught,
suite cases that fail). A proposal is tested before he sees it:

    replay the regression suite with the old hints, then with the new;
    evalsuite.gate() must show no passing case breaks.

He then sees the exact lines to add and approves or rejects them. The
previous hints are kept so `revert tuning` undoes the change. Nothing is
applied without approval unless config sets auto_apply_tuning AND the
suite has at least 5 cases that pass.

Standard library only.
"""

import json
import os
import re
import time
import uuid

from . import evalsuite
from .providers import ProviderError

HINT_PROMPT = """You tune the routing prompt of a personal assistant. It picks tools
(research, browse, operate, shot, audit, seo, competitors, gsc, gh, edit)
for the owner's messages. Below are cases where it did badly. Write AT
MOST 3 short routing hints, one line each, starting with "- ", that
would fix them. Generic and checkable, no names of private people.

Evidence:
%s
"""

MAX_LINES = 12


def hints_path(home):
    return os.path.join(home, "prompt_overrides", "router_hints.md")


def load_hints(home):
    try:
        with open(hints_path(home), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _dir(home):
    d = os.path.join(home, "tuning")
    os.makedirs(d, exist_ok=True)
    return d


def _meta_path(home, pid):
    return os.path.join(_dir(home), pid + ".json")


def _save(home, meta):
    with open(_meta_path(home, meta["id"]), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)


def _merge(old, new_lines):
    lines = [l for l in old.splitlines() if l.strip()]
    for l in new_lines:
        if l.strip() and l.strip() not in lines:
            lines.append(l.strip())
    return "\n".join(lines[-MAX_LINES:])


def evidence(store, suite):
    items = []
    for r in store.db.execute(
            "SELECT request, tools FROM runs WHERE rating=-1"
            " ORDER BY ts DESC LIMIT 8"):
        items.append("rated down: %r (tools used: %s)" % (
            r["request"][:120], r["tools"]))
    for r in store.db.execute(
            "SELECT request, wanted FROM corrections WHERE active=1"
            " AND request!='' ORDER BY ts DESC LIMIT 5"):
        items.append("corrected: %r -> owner wanted: %s" % (
            r["request"][:100], r["wanted"][:120]))
    return items


def propose(home, store, suite, chain, cfg):
    """Draft, test and file a hint proposal. Returns the meta dict, or
    None when there is no evidence or no usable model output."""
    items = evidence(store, suite)
    if not items or chain is None:
        return None
    try:
        reply = chain.chat([{"role": "user",
                             "content": HINT_PROMPT % "\n".join(items)}],
                           max_tokens=250)
    except ProviderError:
        return None
    new = [l.strip() for l in reply.splitlines()
           if l.strip().startswith("- ") and len(l.strip()) > 8][:3]
    if not new:
        return None
    old = load_hints(home)
    merged = _merge(old, new)
    if merged == old:
        return None
    base_cfg = dict(cfg, router_hints=old)
    new_cfg = dict(cfg, router_hints=merged)
    before = evalsuite.replay(suite, chain, base_cfg, limit=15)
    after = evalsuite.replay(suite, chain, new_cfg, limit=15)
    if before["total"]:
        ok, why = evalsuite.gate(before, after)
    else:
        ok, why = True, "no regression cases yet, untested"
    pid = uuid.uuid4().hex[:6]
    meta = {"id": pid, "created": time.time(), "added": new,
            "merged": merged, "old": old,
            "status": "proof_passed" if ok else "proof_failed",
            "proof": why, "tested_cases": before["total"]}
    _save(home, meta)
    if ok and cfg.get("auto_apply_tuning"):
        applied, _ = apply(home, pid, cfg=cfg)
        if applied:
            meta = get(home, pid)
            store.log_change("tuning", pid, "router hints added: " +
                             " | ".join(new)[:300])
    return meta


def get(home, pid):
    try:
        with open(_meta_path(home, pid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def proposals(home):
    out = []
    for name in sorted(os.listdir(_dir(home))):
        if name.endswith(".json"):
            m = get(home, name[:-5])
            if m:
                out.append(m)
    return out


def apply(home, pid, owner_approved=False, cfg=None):
    meta = get(home, pid)
    if meta is None:
        return False, "no such proposal"
    if meta["status"] == "applied":
        return False, "already applied"
    if meta["status"] != "proof_passed":
        return False, "its test did not pass (%s)" % meta["proof"]
    auto = bool((cfg or {}).get("auto_apply_tuning")) and \
        meta.get("tested_cases", 0) >= 5
    if not (owner_approved or auto):
        return False, "awaiting owner approval"
    path = hints_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            prev = f.read()
        with open(path + ".prev", "w", encoding="utf-8") as f:
            f.write(prev)
    with open(path, "w", encoding="utf-8") as f:
        f.write(meta["merged"] + "\n")
    meta["status"] = "applied"
    _save(home, meta)
    return True, "applied"


def reject(home, pid):
    meta = get(home, pid)
    if meta is None or meta["status"] == "applied":
        return False
    meta["status"] = "rejected"
    _save(home, meta)
    return True


def revert(home):
    path = hints_path(home)
    prev = path + ".prev"
    if os.path.exists(prev):
        os.replace(prev, path)
        return True
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def format_proposal(meta):
    if meta["status"] == "applied":
        return ("Tuning %s applied automatically (test passed: %s).\n"
                "Added to the router prompt:\n%s\nUndo: revert tuning" % (
                    meta["id"], meta["proof"], "\n".join(meta["added"])))
    return ("Tuning %s [%s]\nAdds to the router prompt:\n%s\nTest: %s\n"
            "approve tuning %s | reject tuning %s" % (
                meta["id"], meta["status"], "\n".join(meta["added"]),
                meta["proof"], meta["id"], meta["id"]))
