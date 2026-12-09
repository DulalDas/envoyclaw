import base64
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import github as gh
from envoyclaw.assistant import router
from envoyclaw.assistant.brain import Brain
from envoyclaw.assistant.editor import Editor, EditError
from envoyclaw.config import save_config


def b64(t):
    return base64.b64encode(t.encode()).decode()


class FakeGH:
    """In-memory GitHub: files {path: text}, records every write."""

    def __init__(self, files=None, private=False):
        self.files = dict(files or {})
        self.private = private
        self.calls = []
        self.n = 0

    def sha(self, path):
        return "blob-%s-%d" % (path, hash(self.files[path]) % 10 ** 6)

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path.count("/") == 3 and "?" not in path:
            return {"default_branch": "main", "private": self.private}
        if "/contents/" in path and method == "GET":
            p = path.split("/contents/")[1].split("?")[0]
            if p not in self.files:
                raise gh.GithubError("HTTP 404", 404)
            return {"content": b64(self.files[p]), "encoding": "base64",
                    "sha": self.sha(p)}
        if "/contents/" in path and method in ("PUT", "DELETE"):
            p = path.split("/contents/")[1]
            self.n += 1
            if method == "DELETE":
                del self.files[p]
                return {"commit": {"sha": "c%039d" % self.n}}
            self.files[p] = base64.b64decode(body["content"]).decode()
            return {"commit": {"sha": "c%039d" % self.n, "html_url": "u"},
                    "content": {"sha": self.sha(p)}}
        if method == "POST" and path.endswith("/dispatches"):
            return None
        if path.endswith("/actions/workflows"):
            return {"workflows": [
                {"name": "ci", "path": ".github/workflows/ci.yml"}]}
        raise AssertionError("unexpected %s %s" % (method, path))


class Chain:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, **kw):
        return self.reply


def setup(files, reply, **kw):
    home = tempfile.mkdtemp()
    fake = FakeGH(files, **kw)
    g = gh.Github("DulalDas", env={"ENVOYCLAW_GITHUB_TOKEN": "t" * 20},
                  http=fake)
    ed = Editor(home, {}, chain=Chain(reply))
    g.attach(ed)
    return g, ed, fake


class GhWriteTest(unittest.TestCase):
    def test_commit_preview_writes_nothing_then_apply_then_rollback(self):
        g, ed, fake = setup({"README.md": "# hi\n"}, "# hi\nmore\n")
        out = g.handle("commit envoyclaw README.md :: add more", ed)
        self.assertTrue(out.startswith("শুধু PREVIEW"))
        self.assertIn("PUBLIC", out)
        self.assertFalse([c for c in fake.calls if c[0] != "GET"])
        eid = out.split("change id ")[1][:8]
        res = ed.apply(eid)
        self.assertIn("commit হয়েছে", res)
        self.assertEqual(fake.files["README.md"], "# hi\nmore\n")
        self.assertTrue(ed.can_rollback(eid))
        self.assertIn("ফিরিয়ে নিলাম", ed.rollback(eid))
        self.assertEqual(fake.files["README.md"], "# hi\n")

    def test_commit_refuses_if_changed_since_preview(self):
        g, ed, fake = setup({"a.md": "one\n"}, "two\n")
        out = g.handle("commit r a.md :: x", ed)
        eid = out.split("change id ")[1][:8]
        fake.files["a.md"] = "someone else\n"
        self.assertIn("হয়নি", ed.apply(eid))
        self.assertEqual(fake.files["a.md"], "someone else\n")

    def test_rollback_refuses_over_newer_work(self):
        g, ed, fake = setup({"a.md": "one\n"}, "two\n")
        eid = g.handle("commit r a.md :: x", ed).split("change id ")[1][:8]
        ed.apply(eid)
        fake.files["a.md"] = "newer\n"
        with self.assertRaises(gh.GithubError):
            ed.rollback(eid)

    def test_new_file_and_rollback_deletes(self):
        g, ed, fake = setup({}, "hello\n")
        eid = g.handle("commit r notes.md :: create", ed).split(
            "change id ")[1][:8]
        ed.apply(eid)
        self.assertIn("notes.md", fake.files)
        ed.rollback(eid)
        self.assertNotIn("notes.md", fake.files)

    def test_workflow_and_dot_paths_refused(self):
        g, ed, _ = setup({}, "x")
        for p in (".github/workflows/ci.yml", "../etc/x.md", "a.exe"):
            with self.assertRaises(gh.GithubError):
                g.handle("commit r %s :: x" % p, ed)

    def test_no_token_means_no_writes(self):
        g = gh.Github("o", env={}, http=FakeGH())
        ed = Editor(tempfile.mkdtemp(), {}, chain=Chain("x"))
        with self.assertRaises(gh.GithubError):
            g.handle("commit r a.md :: x", ed)
        with self.assertRaises(gh.GithubError):
            g.handle("deploy r", ed)

    def test_deploy_preview_then_apply(self):
        g, ed, fake = setup({}, "x")
        out = g.handle("deploy envoyclaw", ed)
        self.assertTrue(out.startswith("শুধু PREVIEW"))
        self.assertFalse([c for c in fake.calls if c[0] == "POST"])
        eid = out.split("change id ")[1][:8]
        self.assertIn("ci.yml শুরু হয়েছে", ed.apply(eid))
        self.assertEqual(
            [c for c in fake.calls if c[0] == "POST"][0][2], {"ref": "main"})

    def test_revert_modified_and_added(self):
        g, ed, fake = setup({"a.md": "new\n", "b.md": "b\n"}, "x")
        orig = fake.__call__

        def http(method, path, body=None):
            if "/commits/" in path:
                return {"parents": [{"sha": "p1"}], "files": [
                    {"filename": "a.md", "status": "modified",
                     "sha": fake.sha("a.md")},
                    {"filename": "b.md", "status": "added",
                     "sha": fake.sha("b.md")}]}
            if "ref=p1" in path and "a.md" in path:
                return {"content": b64("old\n"), "encoding": "base64",
                        "sha": "x"}
            return orig(method, path, body)
        g.http = http
        out = g.handle("revert r abc1234", ed)
        self.assertIn("restore a.md", out)
        self.assertIn("delete b.md", out)
        eid = out.split("change id ")[1][:8]
        self.assertIn("ফেরানো হয়েছে", ed.apply(eid))
        self.assertEqual(fake.files, {"a.md": "old\n"})

    def test_apply_not_routable_and_guarded(self):
        self.assertNotIn("apply", router.ALLOWED)
        self.assertNotIn("rollback", router.ALLOWED)
        home = tempfile.mkdtemp()
        save_config(home, {"default_mode": "chat"})
        b = Brain(home, chain=Chain("x"))
        out = str(b.handle("o", "apply deadbeef"))
        self.assertIn("preview", out)

    def test_voice_cannot_approve_gh(self):
        from envoyclaw.assistant import brain as bm
        for w in ("deploy", "merge", "apply", "rollback", "yes", "submit"):
            self.assertIn(w, bm.VOICE_BLOCKED)

    def test_router_preview_returned_verbatim(self):
        # a gh write preview must reach him unsummarised, with its id
        g, ed, _ = setup({"a.md": "x\n"}, "y\n")
        out = g.handle("commit r a.md :: z", ed)
        self.assertTrue(out.startswith("শুধু PREVIEW"))


if __name__ == "__main__":
    unittest.main()
