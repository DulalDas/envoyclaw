import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import selfbuild as sb
from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.editor import Editor
from envoyclaw.config import save_config

G = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
GOOD_TEST = ("import unittest\nfrom envoyclaw import hello\n\n\n"
             "class T(unittest.TestCase):\n    def test_x(self):\n"
             "        self.assertEqual(hello.greet(), 'hi')\n")


def git(cwd, *a):
    subprocess.run(G + list(a), cwd=cwd, check=True, capture_output=True)


def make_origin():
    root = tempfile.mkdtemp()
    origin = os.path.join(root, "origin.git")
    seed = os.path.join(root, "seed")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin],
                   check=True)
    os.makedirs(os.path.join(seed, "envoyclaw"))
    os.makedirs(os.path.join(seed, "tests"))
    open(os.path.join(seed, "envoyclaw", "__init__.py"), "w").close()
    open(os.path.join(seed, "tests", "test_base.py"), "w").write(
        "import unittest\n\n\nclass B(unittest.TestCase):\n"
        "    def test_b(self):\n        self.assertTrue(True)\n")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=seed,
                   check=True)
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "seed")
    git(seed, "remote", "add", "origin", origin)
    git(seed, "push", "-q", "origin", "main")
    return origin, seed


def files(**kw):
    return json.dumps({"summary": "adds a greeting",
                       "files": [{"path": p, "content": c}
                                 for p, c in kw.values()]})


class Chain:
    """Replies in order: pick-files, then code attempts."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, messages, **kw):
        self.prompts.append(messages[-1]["content"])
        return self.replies.pop(0)


PICK = json.dumps({"read": []})
GOOD = files(a=("envoyclaw/hello.py", "def greet():\n    return 'hi'\n"),
             b=("tests/test_hello.py", GOOD_TEST))
BAD = files(a=("envoyclaw/hello.py", "def greet():\n    return 'nope'\n"),
            b=("tests/test_hello.py", GOOD_TEST))


def make_builder(chain):
    origin, seed = make_origin()
    home = tempfile.mkdtemp()
    b = sb.Builder(home, {"selfbuild": {"repo_url": origin}}, chain=chain)
    ed = Editor(home, {}, chain=None)
    b.attach(ed)
    return b, ed, origin, home


def origin_log(origin):
    return subprocess.run(["git", "log", "--oneline", "main"], cwd=origin,
                          capture_output=True, text=True).stdout


class SelfBuildTest(unittest.TestCase):
    def test_green_build_previews_and_pushes_nothing(self):
        b, ed, origin, _ = make_builder(Chain(PICK, GOOD))
        out = b.build("add a greeting", ed)
        self.assertTrue(out.startswith("কাজের preview তৈরি হয়েছে"), out)
        self.assertIn("2টি ফাইল বদলেছে, 2টি test পাস করেছে", out)
        self.assertIn("yes লিখলে live হবে", out)
        self.assertNotIn("envoyclaw/hello.py", out)
        self.assertLess(len(out), 350)
        self.assertEqual(len(origin_log(origin).splitlines()), 1)
        self.assertEqual(len(ed.pending_of_kind("build")), 1)

    def test_unrelated_worktree_junk_is_not_staged_or_previewed(self):
        origin, _ = make_origin()
        home = tempfile.mkdtemp()
        b = sb.Builder(home, {"selfbuild": {"repo_url": origin}})

        ch = Chain(PICK, GOOD)
        b.chain = ch
        original_apply = b.apply_files
        def apply_with_junk(data):
            paths = original_apply(data)
            # Files appear after build reset and before staging, as browser
            # profile processes may create them during the build.
            for rel in (".cache/dconf/user",
                        ".config/google-chrome/Crash Reports/core.dmp",
                        ".local/share/applications/mimeapps.list",
                        "unrelated.txt"):
                path = os.path.join(b.work, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write("unrelated artifact\n")
            return paths
        b.apply_files = apply_with_junk
        ed = Editor(home, {}, chain=None)
        b.attach(ed)
        out = b.build("add a greeting", ed)
        self.assertTrue(out.startswith("কাজের preview"), out)
        self.assertIn("2টি ফাইল বদলেছে", out)
        for artifact in (".cache/dconf/user",
                         ".config/google-chrome/Crash Reports/core.dmp",
                         ".local/share/applications/mimeapps.list",
                         "unrelated.txt"):
            self.assertNotIn(artifact, out)
        staged = subprocess.run(["git", "show", "--pretty=format:",
                                 "--name-only", "HEAD"], cwd=b.work,
                                check=True, capture_output=True,
                                text=True).stdout.splitlines()
        self.assertEqual(set(staged), {"envoyclaw/hello.py",
                                      "tests/test_hello.py"})
        self.assertIn("2টি ফাইল বদলেছে", out)
        self.assertTrue(os.path.exists(os.path.join(b.work, "unrelated.txt")))
        self.assertNotRegex(out, r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+")
        self.assertLess(len(out), 350)

    def test_apply_pushes_then_rollback_reverts(self):
        b, ed, origin, _ = make_builder(Chain(PICK, GOOD))
        out = b.build("add a greeting", ed)
        eid = ed.pending_of_kind("build")[0]
        res = ed.apply(eid)
        self.assertIn("push হয়েছে", res)
        self.assertIn("নিশ্চিত করতে পারিনি", res)
        self.assertEqual(len(origin_log(origin).splitlines()), 2)
        self.assertTrue(ed.can_rollback(eid))
        self.assertIn("ফেরানো হয়েছে", ed.rollback(eid))
        self.assertEqual(len(origin_log(origin).splitlines()), 3)

    def test_red_tests_get_fixed_by_the_model(self):
        ch = Chain(PICK, BAD, GOOD)
        b, ed, origin, _ = make_builder(ch)
        out = b.build("add a greeting", ed)
        self.assertTrue(out.startswith("কাজের preview"))
        self.assertIn("FAILED", ch.prompts[2])  # got the failure output

    def test_never_green_never_deploys(self):
        b, ed, origin, _ = make_builder(
            Chain(PICK, BAD, BAD, BAD, BAD))
        out = b.build("add a greeting", ed)
        self.assertIn("পরীক্ষায় সমস্যা থাকায়", out)
        self.assertEqual(ed.pending_of_kind("build"), [])
        self.assertEqual(len(origin_log(origin).splitlines()), 1)

    def test_guardrails(self):
        for path in ("envoyclaw/safety.py", ".github/workflows/ci.yml",
                     "scripts/x.py", "../x.py", "envoyclaw/a.exe"):
            with self.assertRaises(sb.BuildError):
                sb.check_path(path)
        self.assertEqual(sb.check_path("tests/test_a.py"), "tests/test_a.py")
        self.assertTrue(sb.scan_diff("+import requests\n"))
        self.assertTrue(sb.scan_diff("+import os\n+os.system('x')\n"))
        self.assertTrue(sb.scan_diff("-VOICE_BLOCKED = {1}\n"))
        self.assertTrue(sb.scan_diff("-    guard=lambda a: True\n"))
        self.assertEqual(sb.scan_diff("+import json\n+from . import x\n"),
                         [])

    def test_missing_tests_or_bad_import_blocked_and_fixed(self):
        no_tests = files(a=("envoyclaw/hello.py", "x = 1\n"))
        evil = files(a=("envoyclaw/hello.py", "import requests\n"),
                     b=("tests/test_hello.py", GOOD_TEST))
        for first in (no_tests, evil):
            ch = Chain(PICK, first, GOOD)
            b, ed, origin, _ = make_builder(ch)
            out = b.build("add a greeting", ed)
            if first is no_tests:
                self.assertTrue(out.startswith("কাজের preview"))
                self.assertTrue("tests" in ch.prompts[2])
            else:
                self.assertIn("নিরাপত্তা যাচাইয়ে সমস্যা", out)
                self.assertEqual(ed.pending_of_kind("build"), [])

    def test_build_stops_if_staging_receives_unrelated_path(self):
        b, ed, origin, _ = make_builder(Chain(PICK, GOOD))
        original_apply = b.apply_files
        def apply_with_unrelated(data):
            paths = original_apply(data)
            junk = os.path.join(b.work, "unrelated.txt")
            with open(junk, "w") as f:
                f.write("private local data\n")
            return paths + ["unrelated.txt"]
        b.apply_files = apply_with_unrelated
        out = b.build("add a greeting", ed)
        self.assertIn("local বা অনুমোদিত নয়", out)
        self.assertEqual(ed.pending_of_kind("build"), [])
        self.assertEqual(len(origin_log(origin).splitlines()), 1)

    def test_build_stops_without_preview_on_secret_content(self):
        leaked = files(a=("envoyclaw/hello.py", "api_key = 'ghp_" + "a" * 30 + "'\n"),
                       b=("tests/test_hello.py", GOOD_TEST))
        b, ed, origin, _ = make_builder(Chain(PICK, leaked))
        out = b.build("add a greeting", ed)
        self.assertIn("গোপন key বা password-এর মতো", out)
        self.assertEqual(ed.pending_of_kind("build"), [])
        self.assertEqual(len(origin_log(origin).splitlines()), 1)

    def test_staged_review_blocks_artifact_and_secret_but_allows_clean(self):
        self.assertIsNotNone(sb.review_staged_paths(
            ["envoyclaw/.cache/user.py"]))
        self.assertIsNotNone(sb.review_staged_paths(
            ["tests/crash.dmp"]))
        self.assertIsNotNone(sb.review_staged_content(
            "envoyclaw/config.py", b"api_key = 'ghp_" + b"a" * 30 + b"'"))
        self.assertIsNone(sb.review_staged_content(
            "envoyclaw/hello.py", b"def greet(): return 'hello'\n"))

    def test_tests_run_without_secrets(self):
        os.environ["ENVOYCLAW_TEST_SECRET"] = "s3cret-value"
        try:
            env = sb.scrubbed_env("/tmp/x")
            self.assertNotIn("ENVOYCLAW_TEST_SECRET", env)
            self.assertNotIn("ENVOYCLAW_GITHUB_TOKEN", env)
        finally:
            del os.environ["ENVOYCLAW_TEST_SECRET"]

    def test_main_moved_rebases_and_retests(self):
        b, ed, origin, home = make_builder(Chain(PICK, GOOD))
        b.build("add a greeting", ed)
        eid = ed.pending_of_kind("build")[0]
        other = tempfile.mkdtemp()
        subprocess.run(["git", "clone", "-q", origin, other], check=True)
        open(os.path.join(other, "docs.md"), "w").write("x\n")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "someone else")
        git(other, "push", "-q", "origin", "main")
        res = ed.apply(eid)
        self.assertIn("rebased", res)
        self.assertEqual(len(origin_log(origin).splitlines()), 3)

    def test_main_moved_conflict_refuses(self):
        b, ed, origin, home = make_builder(Chain(PICK, GOOD))
        b.build("add a greeting", ed)
        eid = ed.pending_of_kind("build")[0]
        other = tempfile.mkdtemp()
        subprocess.run(["git", "clone", "-q", origin, other], check=True)
        open(os.path.join(other, "envoyclaw", "hello.py"), "w").write(
            "def greet():\n    return 'clash'\n")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "clash")
        git(other, "push", "-q", "origin", "main")
        res = ed.apply(eid)
        self.assertIn("হয়নি", res)
        self.assertEqual(len(origin_log(origin).splitlines()), 2)


class BrainBuildTest(unittest.TestCase):
    def make(self, chain):
        origin, seed = make_origin()
        home = tempfile.mkdtemp()
        save_config(home, {"default_mode": "chat",
                           "selfbuild": {"repo_url": origin}})
        b = Brain(home, chain=chain)
        sent = []
        b.notifier = sent.append
        return b, sent, origin

    def test_build_then_typed_yes_ships(self):
        b, sent, origin = self.make(Chain(PICK, GOOD))
        ack = str(b.handle("o", "build add a greeting"))
        self.assertIn("কাজ শুরু করেছি", ack)
        b._build_thread.join(120)
        self.assertTrue(str(sent[-1]).startswith("কাজের preview"))
        self.assertEqual(len(origin_log(origin).splitlines()), 1)
        out = str(b.handle("o", "yes"))
        self.assertIn("push হয়েছে", out)
        self.assertEqual(len(origin_log(origin).splitlines()), 2)

    def test_yes_without_pending_build_is_not_an_approval(self):
        b, sent, origin = self.make(Chain("hello"))
        self.assertNotIn("push হয়েছে", str(b.handle("o", "yes")))

    def test_voice_yes_cannot_approve(self):
        b, sent, origin = self.make(Chain(PICK, GOOD))
        b.handle("o", "build add a greeting")
        b._build_thread.join(120)
        from envoyclaw.assistant import media as media_mod
        orig = media_mod.transcribe
        media_mod.transcribe = lambda cfg, data, mime: "yes"
        try:
            out = str(b.handle_media("o", "voice", b"x", "audio/ogg", ""))
        finally:
            media_mod.transcribe = orig
        self.assertIn("টাইপ করে দিতে হবে", out)
        self.assertEqual(len(origin_log(origin).splitlines()), 1)

    def test_language_cannot_route_approval(self):
        from envoyclaw.assistant import router
        self.assertNotIn("apply", router.ALLOWED)
        self.assertIn("build", router.ALLOWED)


if __name__ == "__main__":
    unittest.main()


class MalformedOutputTest(unittest.TestCase):
    def run_case(self, first):
        ch = Chain(PICK, first, GOOD)
        b, ed, origin, _ = make_builder(ch)
        out = b.build("add a greeting", ed)
        return out, ch, ed, origin

    def test_garbage_recovers_on_retry(self):
        out, ch, ed, _ = self.run_case("sure! here you go, no json")
        self.assertTrue(out.startswith("কাজের preview"), out)
        self.assertIn("সাধারণ লেখা এসেছে", ch.prompts[2])

    def test_prose_wrapped_json_is_accepted(self):
        out, ch, ed, _ = self.run_case(
            "Here is the {plan}:\n" + GOOD + "\nHope that helps {ok}")
        self.assertTrue(out.startswith("কাজের preview"), out)

    def test_prose_wrapped_pick_reply_is_accepted(self):
        ch = Chain("I will read: " + PICK + " done", GOOD)
        b, ed, origin, _ = make_builder(ch)
        self.assertTrue(b.build("add a greeting", ed)
                        .startswith("কাজের preview"))

    def test_truncated_json_recovers_on_retry(self):
        out, ch, ed, _ = self.run_case(GOOD[:len(GOOD) // 2])
        self.assertTrue(out.startswith("কাজের preview"), out)
        self.assertIn("JSON অসম্পূর্ণ", ch.prompts[2])
        self.assertIn("shorter", ch.prompts[2])

    def test_bad_pick_reply_recovers(self):
        ch = Chain("{not json", PICK, GOOD)
        b, ed, origin, _ = make_builder(ch)
        self.assertTrue(b.build("add a greeting", ed)
                        .startswith("কাজের preview"))

    def test_persistent_failure_stops_cleanly(self):
        ch = Chain(PICK, "nope", "nope", "nope", "nope")
        b, ed, origin, _ = make_builder(ch)
        out = b.build("add a greeting", ed)
        self.assertIn("কাজটি নিরাপদে থেমেছে", out)
        self.assertIn("আবার চেষ্টা করতে", out)
        self.assertIn("আবার চেষ্টা করতে", out)
        self.assertEqual(ed.pending_of_kind("build"), [])
        self.assertEqual(len(origin_log(origin).splitlines()), 1)

    def test_persistent_truncation_names_the_kind(self):
        t = GOOD[:len(GOOD) // 2]
        ch = Chain(PICK, t, t, t, t)
        b, ed, origin, _ = make_builder(ch)
        out = b.build("add a greeting", ed)
        self.assertIn("আবার চেষ্টা করতে", out)
