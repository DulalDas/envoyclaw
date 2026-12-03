"""The verification harness: proof before trust.

A worker never gets to say "done". It submits a result plus proof:
shell commands that demonstrate the result (tests passing, a file
existing with the right content, an endpoint answering). The Envoy
master re-runs every proof command itself, in the task workspace,
with a timeout. Only when every command exits 0 does the ledger
mark the task done. This is what "agents can self-test" means here.

Standard library only.
"""

import os
import subprocess

DEFAULT_TIMEOUT = 120


def run_proof(proof, cwd, timeout=DEFAULT_TIMEOUT):
    """Re-run a submitted proof. Returns (ok, report_text).

    proof: {"commands": ["python -m unittest", ...]}
    Every command must exit 0. Empty command lists fail: a result
    with no proof is an unverified claim.
    """
    commands = proof.get("commands") or []
    if not commands:
        return False, "proof has no commands: nothing to verify"
    lines = []
    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd, shell=True, cwd=cwd, timeout=timeout,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True)
            out = (proc.stdout or "").strip()
            lines.append("$ %s\n(exit %d) %s" % (cmd, proc.returncode,
                                                  out[-2000:]))
            if proc.returncode != 0:
                return False, "\n".join(lines)
        except subprocess.TimeoutExpired:
            lines.append("$ %s\n(timed out after %ds)" % (cmd, timeout))
            return False, "\n".join(lines)
    return True, "\n".join(lines)


def verify_workspace(cwd, timeout=DEFAULT_TIMEOUT):
    """Convenience proof for code workspaces: run the test suite."""
    if os.path.isdir(os.path.join(cwd, "tests")):
        return run_proof({"commands": ["python3 -m unittest discover -s tests"]},
                         cwd, timeout)
    return False, "no tests/ directory to verify against"
