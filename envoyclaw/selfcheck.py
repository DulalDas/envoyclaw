"""Self-update safety: check the new code before trusting it.

Two layers, both run when the daemon starts:

1. smoke(): deterministic, no model. Import every module, load the config,
   open every database. A failure here makes the daemon exit non-zero, so
   the deploy script's "is the service active" check fails and it rolls
   back to the previous commit by itself (see docs/DEPLOY.md).

2. regression(): only when the code version changed since the last good
   run. Replays the regression suite and compares it with the saved
   baseline (suite_baseline.json). Cases that passed before and fail now
   are reported to the owner. The model is an outside service, so this
   layer only WARNS; it never rolls back on its own, because a rate-limited
   model would look like a regression.

Standard library only.
"""

import importlib
import json
import os
import pkgutil
import subprocess
import time

from . import __version__, evalsuite
from .learning import LearningStore


def code_id(root=None):
    """Version plus git commit when available, e.g. 0.7.0+9547ca9."""
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        sha = subprocess.run(
            ["git", "-C", root, "rev-parse", "--short", "HEAD"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
            text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = ""
    return __version__ + ("+" + sha if sha else "")


def smoke(home):
    """Returns a list of problems (empty means healthy)."""
    import envoyclaw
    problems = []
    for mod in pkgutil.walk_packages(envoyclaw.__path__, "envoyclaw."):
        if mod.name.endswith("__main__"):
            continue
        try:
            importlib.import_module(mod.name)
        except Exception as e:
            problems.append("import %s: %s" % (mod.name, type(e).__name__))
    try:
        from .config import load_config
        load_config(home)
    except Exception as e:
        problems.append("config: %s" % type(e).__name__)
    try:
        from .ledger import Ledger
        Ledger(os.path.join(home, "ledger.db")).close()
        LearningStore(home).close()
    except Exception as e:
        problems.append("database: %s" % type(e).__name__)
    return problems


def _baseline_path(home):
    return os.path.join(home, "suite_baseline.json")


def regression(home, chain, cfg, now=None, force=False):
    """Compare the suite with the baseline. Returns a dict:
    {"checked": bool, "broke": [requests], "code": id}."""
    cid = code_id()
    path = _baseline_path(home)
    base = {}
    if os.path.exists(path):
        try:
            with open(path) as f:
                base = json.load(f)
        except ValueError:
            base = {}
    if base.get("code") == cid and not force:
        return {"checked": False, "broke": [], "code": cid}
    store = LearningStore(home)
    try:
        suite = evalsuite.Suite(store)
        rep = evalsuite.replay(suite, chain, cfg, limit=15)
    finally:
        store.close()
    now_ok = {c["request"]: c["ok"] for c in rep["cases"]}
    was_ok = base.get("cases", {})
    broke = [r for r, ok in now_ok.items() if was_ok.get(r) and not ok]
    if not broke:
        with open(path, "w") as f:
            json.dump({"code": cid, "ts": now or time.time(),
                       "cases": now_ok}, f)
    return {"checked": True, "broke": broke, "code": cid,
            "passed": rep["passed"], "total": rep["total"]}
