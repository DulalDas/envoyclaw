"""Self-build loop: he asks for a feature in plain language, EnvoyClaw
writes the code and its tests in a scratch clone, runs the whole suite,
fixes its own failures, and only then shows him a summary and diff stat.
Nothing reaches main until he types `yes` (or `apply <id>`).

Flow:
  1. fresh clone of the repo under <home>/selfbuild/work, new branch
     envoyclaw/feat-<name>-<id> from origin/main
  2. the model picks files to read, then writes the full new content of
     up to 8 files (it must include tests under tests/)
  3. code guardrails, whatever the model wrote (see check_files and
     scan_diff): allowed folders only, protected safety files untouchable,
     no workflows, no non-stdlib imports, no removed approval gates, no
     shell-out or dynamic exec
  4. compileall + the full unittest suite, in a scrubbed environment (no
     API keys). Red = the model gets the failure and fixes it, up to 3
     rounds. Still red = stop, nothing is committed, he hears why.
  5. green = a local commit, a staged change id, and a preview. The branch
     is NOT pushed yet: nothing is public until he approves.
  6. approval (typed only; never from voice or language) rebases if main
     moved (and re-tests), then pushes to main. The repo's own CI then
     tests again and deploys only when green. `rollback <id>` pushes a
     revert commit, after its own test run.

Not a sandbox: generated code runs its tests as this service user with
the keys removed from the environment, but it can still read files that
user can read. That is why every change is previewed before it ships.

Standard library only.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from ..providers import ProviderError, chat_kind, parse_json_reply

DEFAULT_REPO = "https://github.com/DulalDas/envoyclaw.git"
ALLOWED_PREFIXES = ("envoyclaw/", "tests/", "docs/", "skills/")
ALLOWED_EXT = (".py", ".md", ".json", ".txt")
PROTECTED = ("envoyclaw/safety.py", "envoyclaw/assistant/selfbuild.py",
             "envoyclaw/assistant/editor.py",
             # the blocklist itself and the gates that apply it
             "envoyclaw/assistant/hostadmin.py",
             "envoyclaw/assistant/policy.py",
             "envoyclaw/assistant/guard.py",
             "envoyclaw/assistant/secretscan.py",
             "envoyclaw/assistant/skillsfolder.py")
GATE_TOKENS = ("VOICE_BLOCKED", "NEVER_FROM_LANGUAGE", "check_command",
               "has_pending", "can_rollback", "guard=", "writes=True",
               "is_owner", "enforce_address", "_check_public")
MAX_FILES, MAX_FILE_BYTES, MAX_READ_FILES = 8, 80000, 8
LONG_TIMEOUT = 300  # seconds, for a whole-file generation

FIX_ROUNDS = 3
TEST_TIMEOUT = 600
APPROVAL_WINDOW = 2 * 3600
STDLIB = set(getattr(sys, "stdlib_module_names", ())) or {
    "abc", "argparse", "base64", "collections", "contextlib", "copy",
    "csv", "datetime", "difflib", "email", "enum", "functools", "glob",
    "hashlib", "html", "http", "io", "itertools", "json", "logging",
    "math", "os", "pathlib", "posixpath", "random", "re", "shutil",
    "socket", "sqlite3", "ssl", "string", "struct", "subprocess", "sys",
    "tempfile", "textwrap", "threading", "time", "typing", "unittest",
    "urllib", "uuid", "zlib", "ipaddress", "signal", "statistics",
    "heapq", "bisect", "operator", "dataclasses", "traceback"}
BAD_ADDED = re.compile(r"\b(os\.system|eval\(|exec\(|__import__|pty\.|"
                       r"shell=True|os\.popen|ctypes|pickle\.loads)\b")


class BuildError(IOError):
    pass


class ReviewError(BuildError):
    """A staged-file policy check failed; never ask the model to repair it."""
    pass


def safe_name(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:24] or "x"


def check_path(path, prefixes=ALLOWED_PREFIXES):
    p = os.path.normpath(path.strip()).replace("\\", "/")
    if (p.startswith(("/", "..")) or "\x00" in p or p.startswith(".")
            or "/." in p):
        raise BuildError("এই path চলবে না: %s" % path)
    if not p.startswith(tuple(prefixes)):
        raise BuildError("%s আমার বদলানোর অনুমতি আছে এমন ফোল্ডারের বাইরে (%s)"
                         % (p, ", ".join(prefixes)))
    if not p.lower().endswith(ALLOWED_EXT):
        raise BuildError("%s: এই ধরনের ফাইল চলবে না" % p)
    if p in PROTECTED:
        raise BuildError("%s একটা সুরক্ষিত safety ফাইল; এটা আমি বদলাব না" % p)
    return p


def scan_diff(diff_text, new_files=()):
    """Reasons a generated diff is refused (empty list = fine)."""
    problems = []
    for ln in diff_text.splitlines():
        if ln.startswith("+++") or ln.startswith("---"):
            continue
        if ln.startswith("-"):
            for tok in GATE_TOKENS:
                if tok in ln:
                    problems.append("removes safety gate '%s'" % tok)
        elif ln.startswith("+"):
            code = ln[1:]
            m = re.match(r"\s*(?:from\s+([\w.]+)|import\s+([\w.]+))", code)
            if m:
                mod = m.group(1) or m.group(2)
                if mod and not mod.startswith(".") \
                        and mod.split(".")[0] not in STDLIB \
                        and mod.split(".")[0] != "envoyclaw":
                    problems.append("non-stdlib import '%s'" % mod)
            if BAD_ADDED.search(code):
                problems.append("dynamic exec / shell-out: %s"
                                % code.strip()[:60])
    return sorted(set(problems))


def scrubbed_env(workdir):
    keep = {k: v for k, v in os.environ.items()
            if k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")}
    keep["HOME"] = workdir
    keep["PYTHONDONTWRITEBYTECODE"] = "1"
    return keep


def _run(args, cwd, env=None, timeout=120):
    try:
        p = subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "%d সেকেন্ড পরে সময় শেষ" % timeout
    except OSError as e:
        return 127, "%s চালানো যায়নি: %s" % (args[0], e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?token|password|secret)"
               r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{12,}"),
)
MAX_STAGED_BYTES = 1_000_000


def review_staged_paths(paths):
    """Deterministic review gate for staged build output. Return reason or None."""
    for raw in paths:
        path = raw.replace("\\", "/")
        parts = path.split("/")
        if (not path.startswith(ALLOWED_PREFIXES) or any(
                part.startswith(".") for part in parts) or
                path.lower().endswith((".dmp", ".log", ".tmp")) or
                not path.lower().endswith(ALLOWED_EXT)):
            return "এতে local বা অনুমোদিত নয় এমন ফাইল আছে। পরিবর্তন থামানো হয়েছে।"
    return None


def review_staged_content(path, content):
    if len(content) > MAX_STAGED_BYTES:
        return "একটি ফাইলের আকার খুব বড়। পরিবর্তন থামানো হয়েছে।"
    if b"\x00" in content:
        return "একটি ফাইল binary বা local artifact মনে হচ্ছে। পরিবর্তন থামানো হয়েছে।"
    text = content.decode("utf-8", "replace")
    if any(pattern.search(text) for pattern in _SECRET_PATTERNS):
        return "ফাইলে গোপন key বা password-এর মতো লেখা আছে। পরিবর্তন থামানো হয়েছে।"
    return None


class Builder:
    def __init__(self, home, cfg=None, chain=None, run=None):
        self.home = home
        self.cfg = (cfg or {}).get("selfbuild", {})
        self.chain = chain
        self.run = run or _run
        self.dir = os.path.join(home, "selfbuild")
        self.work = os.path.join(self.dir, "work")
        self.repo = self.cfg.get("repo_url", DEFAULT_REPO)
        self.base_branch = self.cfg.get("base_branch", "main")
        self.prefixes = tuple(self.cfg.get("allowed_prefixes",
                                           ALLOWED_PREFIXES))
        self.test_cmd = self.cfg.get("test_cmd") or [
            sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        self.lock = threading.Lock()
        self.progress = None  # fn(stage) while a build runs
        os.makedirs(self.dir, exist_ok=True)

    # -- git plumbing ------------------------------------------------------
    def _git_env(self):
        """Token only from the environment, handed to git through an
        askpass helper so it never lands in a URL, a log or a file."""
        env = dict(os.environ)
        tok = os.environ.get("ENVOYCLAW_GITHUB_TOKEN", "")
        if tok:
            helper = os.path.join(self.dir, "askpass.sh")
            if not os.path.exists(helper):
                fd = os.open(helper, os.O_WRONLY | os.O_CREAT, 0o700)
                with os.fdopen(fd, "w") as f:
                    f.write('#!/bin/sh\ncase "$1" in *sername*) echo '
                            'x-access-token;; *) echo "$ENVOYCLAW_GITHUB_'
                            'TOKEN";; esac\n')
            env["GIT_ASKPASS"] = helper
            env["GIT_TERMINAL_PROMPT"] = "0"
        return env

    def git(self, *args, timeout=120, check=True):
        rc, out = self.run(["git", "-c", "user.name=EnvoyClaw", "-c",
                            "user.email=envoyclaw@users.noreply.github.com"]
                           + list(args), self.work, self._git_env(),
                           timeout)
        if check and rc != 0:
            raise BuildError("git %s failed: %s" % (args[0], out[-300:]))
        return out

    def prepare(self, branch):
        if os.path.isdir(os.path.join(self.work, ".git")):
            self.git("fetch", "origin", self.base_branch)
        else:
            os.makedirs(self.work, exist_ok=True)
            rc, out = self.run(["git", "clone", self.repo, self.work],
                               self.dir, self._git_env(), 300)
            if rc != 0:
                raise BuildError("clone হয়নি: %s" % out[-300:])
        self.git("checkout", "-q", "-f", "-B", branch,
                 "origin/" + self.base_branch)
        self.git("clean", "-fdq")
        return self.git("rev-parse", "HEAD").strip()

    def tracked(self):
        out = self.git("ls-files")
        return [p for p in out.splitlines()
                if p.startswith(self.prefixes) and p.endswith(ALLOWED_EXT)]

    # -- model steps -------------------------------------------------------
    @staticmethod
    def _parse(text):
        """Parse a model reply into a dict. Returns (data, problem):
        problem is a short kind ("empty", "prose, no JSON",
        "truncated JSON", "malformed JSON") when it cannot."""
        text = (text or "").strip()
        if not text:
            return None, "কোনো উত্তর আসেনি"
        try:
            data = parse_json_reply(text)
            if isinstance(data, dict):
                return data, None
        except ValueError:
            pass
        # Prose around JSON (or stray braces in the prose): try to
        # decode an object starting at each opening brace.
        dec = json.JSONDecoder()
        for m in re.finditer(r"\{", text):
            try:
                obj, _ = dec.raw_decode(text[m.start():])
            except ValueError:
                continue
            if isinstance(obj, dict) and ("files" in obj or "read" in obj
                                          or "summary" in obj):
                return obj, None
        if "{" not in text:
            return None, "JSON-এর বদলে সাধারণ লেখা এসেছে"
        start = text.find("{")
        try:
            json.loads(text[start:text.rfind("}") + 1])
        except ValueError as e:
            pos = getattr(e, "pos", 0) or 0
            tail = len(text) - start
            if text.count("{") > text.count("}") or \
                    pos >= tail - 5 or "Unterminated" in str(e):
                return None, "JSON অসম্পূর্ণ"
        return None, "JSON ভাঙা"

    def _ask(self, prompt, tokens=8192):
        if self.chain is None:
            raise BuildError("কোনো মডেল সেট করা নেই")
        asked, problem = prompt, None
        for attempt in range(FIX_ROUNDS + 1):
            try:
                reply = chat_kind(
                    self.chain, "build",
                    [{"role": "user", "content": asked}],
                    max_tokens=tokens)
            except ProviderError as e:
                raise BuildError("model থেকে ব্যবহারযোগ্য উত্তর আসেনি।")
            data, problem = self._parse(reply)
            if data is not None:
                return data
            # Same repair path as a red test: say what was wrong, ask again.
            asked = (prompt + "\n\nYour previous reply could not be "
                     "used: it was %s. Reply again with ONE valid JSON "
                     "object only, no prose, no code fences%s."
                     % (problem, ", and keep it shorter (fewer or "
                        "smaller files) so it is not cut off"
                        if problem == "JSON অসম্পূর্ণ" else ""))
        raise BuildError(
            "%d বার চেষ্টার পরেও মডেলের উত্তর পড়া গেল না (শেষ সমস্যা: %s)" % (FIX_ROUNDS + 1, problem))

    def pick_files(self, feature, index):
        data = self._ask(
            "A feature is requested for this Python (stdlib only) "
            "project. Which existing files must you READ to implement it "
            "well? Reply JSON only: {\"read\": [paths]} with at most %d "
            "paths from the list.\n\nFEATURE: %s\n\nFILES:\n%s"
            % (MAX_READ_FILES, feature, "\n".join(index[:400])), 400)
        paths = [p for p in (data.get("read") or []) if p in index]
        return paths[:MAX_READ_FILES]

    def read_files(self, paths):
        out, total = [], 0
        for p in paths:
            try:
                with open(os.path.join(self.work, p),
                          encoding="utf-8") as f:
                    text = f.read(20000)
            except OSError:
                continue
            total += len(text)
            if total > 70000:
                break
            out.append("=== %s ===\n%s" % (p, text))
        return "\n\n".join(out)

    WRITE_RULES = (
        "Rules: Python standard library only, no new dependencies. Keep "
        "the 'tumi' address form. Approvals (apply, rollback, yes) can "
        "only be typed by the owner and are never inferred from "
        "language; do not weaken that. Credentials only from environment "
        "variables, never invent statistics. Include tests under tests/ "
        "for everything you add. Never touch .github/, safety.py, "
        "editor.py or selfbuild.py, and never remove or loosen an "
        "approval gate (VOICE_BLOCKED, NEVER_FROM_LANGUAGE, guards). Reply JSON only: "
        "{\"summary\": \"2-3 plain sentences\", \"files\": [{\"path\": "
        "\"...\", \"content\": \"FULL new file content\"}]} with at most "
        "%d files." % MAX_FILES)

    def write_code(self, feature, context, failure=None):
        prompt = ("You are adding a feature to the EnvoyClaw project.\n"
                  "FEATURE: %s\n\nRelevant existing files:\n%s\n\n%s" % (
                      feature, context, self.WRITE_RULES))
        if failure:
            prompt += ("\n\nYour previous attempt FAILED. Fix it and "
                       "return the complete files again (all files you "
                       "changed or added, full content).\nFAILURE:\n%s"
                       % failure[-3000:])
        return self._ask(prompt)

    def apply_files(self, data):
        files = data.get("files")
        if not isinstance(files, list) or not files \
                or len(files) > MAX_FILES:
            raise BuildError("মডেল কোনো কাজে লাগার মতো ফাইল তালিকা দেয়নি")
        clean = []
        for f in files:
            if not isinstance(f, dict) or not isinstance(
                    f.get("content"), str):
                raise BuildError("মডেল থেকে ফাইলের তথ্য ঠিকভাবে আসেনি।")
            path = check_path(f.get("path", ""), self.prefixes)
            if len(f["content"].encode()) > MAX_FILE_BYTES:
                raise BuildError("একটি ফাইলের আকার বেশি।")
            clean.append((path, f["content"]))
        if not any(p.startswith("tests/") for p, _ in clean):
            raise BuildError("পরিবর্তনের সঙ্গে test ফাইল নেই।")
        for path, content in clean:
            full = os.path.join(self.work, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content if content.endswith("\n")
                        else content + "\n")
        return [p for p, _ in clean]

    # -- checks ------------------------------------------------------------
    def guard(self, paths):
        """Stage only build-written paths, then review staged paths/content."""
        if not paths:
            raise BuildError("কোনো ফাইল তৈরি হয়নি।")
        self.git("reset", "-q")
        try:
            reason = review_staged_paths(paths)
            if reason:
                raise ReviewError(reason)
            self.git("add", "--", *paths)
            diff = self.git("diff", "--cached", "-U0", "HEAD")
            problems = scan_diff(diff)
            if problems:
                raise ReviewError("নিরাপত্তা যাচাইয়ে সমস্যা হয়েছে।")
            for path in paths:
                staged = self.git("show", ":" + path).encode("utf-8")
                reason = review_staged_content(path, staged)
                if reason:
                    raise ReviewError(reason)
        except BuildError:
            self.git("reset", "-q", check=False)
            raise

    def tests(self):
        env = scrubbed_env(self.work)
        rc, out = self.run([sys.executable, "-m", "compileall", "-q",
                            "envoyclaw", "tests"], self.work, env, 120)
        if rc != 0:
            return False, out, 0
        rc, out = self.run(self.test_cmd, self.work, env, TEST_TIMEOUT)
        m = re.search(r"Ran (\d+) tests?", out)
        return rc == 0, out, int(m.group(1)) if m else 0

    # -- the loop ----------------------------------------------------------
    def note(self, stage):
        """Report the real stage to whoever is watching (the brain)."""
        try:
            if self.progress:
                self.progress(stage)
        except Exception:
            pass

    def _long_timeout(self):
        """Self-build generations take minutes: raise the provider timeout
        instead of failing at the chat default."""
        for p in (getattr(self.chain, "providers", None) or []):
            try:
                p.timeout = max(getattr(p, "timeout", 0) or 0,
                                LONG_TIMEOUT)
            except Exception:
                pass

    def build(self, feature, editor):
        """Run the whole loop. Returns the preview text for him, or a
        plain failure message. Never pushes anything."""
        if not self.lock.acquire(blocking=False):
            return "আরেকটি কাজ চলছে। শেষ হলে জানাব।"
        try:
            return self._build(feature, editor)
        except BuildError as e:
            detail = str(e).strip()
            if not detail:
                detail = "আবার চেষ্টা করতে নতুন করে বলো।"
            elif "আবার চেষ্টা" not in detail:
                detail += " আবার চেষ্টা করতে নতুন করে বলো।"
            return "কাজটি নিরাপদে থেমেছে, কিছু live বা পাঠানো হয়নি। %s" % detail
        finally:
            self.lock.release()

    def _build(self, feature, editor):
        feature = feature.strip()[:800]
        if not feature:
            return "ব্যবহার: build <কী বানাতে হবে, সহজ কথায়>"
        bid = "%s-%s" % (safe_name(feature), time.strftime("%H%M%S"))
        branch = "envoyclaw/feat-" + bid
        self.note("prepare")
        base = self.prepare(branch)
        index = self.tracked()
        context = self.read_files(self.pick_files(feature, index))
        failure, rounds, summary = None, 0, ""
        while True:
            self.note("code")
            self._long_timeout()
            data = self.write_code(feature, context, failure)
            summary = str(data.get("summary", ""))[:400]
            try:
                self.git("reset", "-q", "--hard", base)
                self.git("clean", "-fdq")
                written_paths = self.apply_files(data)
                self.guard(written_paths)
                self.note("test")
                ok, out, count = self.tests()
            except ReviewError:
                self.git("reset", "-q", check=False)
                self.git("reset", "-q", "--hard", base, check=False)
                self.git("clean", "-fdq", check=False)
                raise
            except BuildError as e:
                ok, out, count = False, str(e), 0
            if ok:
                break
            rounds += 1
            if rounds > FIX_ROUNDS:
                self.git("reset", "-q", "--hard", base, check=False)
                self.git("clean", "-fdq", check=False)
                return ("পরীক্ষায় সমস্যা থাকায় কাজটি থামিয়েছি। কিছু সংরক্ষণ "
                        "বা পাঠানো হয়নি। আবার চেষ্টা করতে নতুন করে বলো।")
            failure = out
        # Stage only files explicitly returned by the model and written above.
        # Unrelated untracked files may exist in the service user's worktree.
        self.git("reset", "-q")
        self.git("add", "--", *written_paths)
        self.git("commit", "-q", "-m", "EnvoyClaw: " + (summary or feature)[:70])
        head = self.git("rev-parse", "HEAD").strip()
        changed = len(set(written_paths))
        self.note("preview")
        eid = editor.stage({"kind": "build", "feature": feature,
                            "branch": branch, "base": base, "head": head,
                            "tests": count, "summary": summary})
        summary_bn = summary or feature
        summary_bn = re.sub(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+", "", summary_bn)
        return ("কাজের preview তৈরি হয়েছে।\n%s\n%dটি ফাইল বদলেছে, %dটি test পাস করেছে।\n"
                "yes লিখলে live হবে। এখনো কিছু পাঠানো হয়নি।"
                % (summary_bn[:180].strip(), changed, count))

    # -- approval and undo (called by Editor.apply / rollback) -------------
    def merge(self, rec):
        with self.lock:
            self.git("fetch", "origin", self.base_branch)
            self.git("checkout", "-q", "-f", rec["branch"])
            if self.git("rev-parse", "HEAD").strip() != rec["head"]:
                raise BuildError("কাজের branch নড়ে গেছে; আবার build করো")
            tip = self.git("rev-parse",
                           "origin/" + self.base_branch).strip()
            note = ""
            if tip != rec["base"]:
                rc = self.run(["git", "-c", "user.name=EnvoyClaw", "-c",
                               "user.email=envoyclaw@users.noreply.github"
                               ".com", "rebase", "origin/" +
                               self.base_branch], self.work,
                              self._git_env(), 120)[0]
                if rc != 0:
                    self.git("rebase", "--abort", check=False)
                    raise BuildError("main এগিয়ে গেছে, তাই পরিবর্তনটা আর পরিষ্কারভাবে বসছে না; আবার বলো")
                ok, out, count = self.tests()
                if not ok:
                    raise BuildError("main এগিয়ে গেছে আর তার উপরে test ফেল করছে; push করছি না:\n%s"
                                     % out[-300:])
                note = " (rebased on newer main, tests re-run: %d)" % count
                rec["head"] = self.git("rev-parse", "HEAD").strip()
            self.git("push", "origin", "HEAD:" + self.base_branch,
                     timeout=120)
            return ("%s push হয়েছে %s%s-এ। repo-র CI এখন test করে, সবুজ হলেই deploy হবে; deploy হয়েছে আমি নিশ্চিত করতে পারিনি। 'rollback %s' দিলে ফেরানোর commit যাবে।" % (
                        rec["head"][:7], self.base_branch, note,
                        rec["id"]))

    def undo(self, rec):
        with self.lock:
            self.git("fetch", "origin", self.base_branch)
            self.git("checkout", "-q", "-f", "-B", "envoyclaw/revert-" +
                     rec["id"], "origin/" + self.base_branch)
            self.git("revert", "--no-edit", rec["head"])
            ok, out, count = self.tests()
            if not ok:
                raise BuildError("ফেরানোর পর test ফেল করছে, push করছি না:\n%s" % out[-300:])
            self.git("push", "origin", "HEAD:" + self.base_branch,
                     timeout=120)
            return "%s ফেরানো হয়েছে %s-এ (test %d টা পাস)। CI আবার deploy করবে।" % (
                rec["head"][:7], self.base_branch, count)

    def attach(self, editor):
        editor.executors["build"] = self.merge
        editor.rollbackers["build"] = self.undo
