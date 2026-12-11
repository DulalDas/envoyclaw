import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import editor
from envoyclaw.assistant.brain import Brain

OLD = "<html><head><title>Old</title></head>\n<body>hello</body></html>\n"
NEW = "<html><head><title>New title</title></head>\n<body>hello</body></html>\n"


class Chain:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, max_tokens=0):
        return self.reply


def setup(reply=NEW, url_ok=True):
    home, root = tempfile.mkdtemp(), tempfile.mkdtemp()
    with open(os.path.join(root, "index.html"), "w") as f:
        f.write(OLD)
    cfg = {"sites": {"demo": {"backend": "local", "root": root,
                              "url": "https://demo.invalid"}}}
    ed = editor.Editor(home, cfg, chain=Chain(reply),
                       url_check=lambda u: url_ok)
    return ed, root


def read(root):
    with open(os.path.join(root, "index.html")) as f:
        return f.read()


class EditorTest(unittest.TestCase):
    def test_preview_changes_nothing(self):
        ed, root = setup()
        out = ed.propose("demo index.html :: new title")
        self.assertIn("শুধু PREVIEW", out)
        self.assertIn("+<html><head><title>New title", out)
        self.assertEqual(read(root), OLD)

    def test_apply_verify_rollback(self):
        ed, root = setup()
        eid = ed.propose("demo index.html :: t").split("change id ")[1][:8]
        self.assertIn("প্রয়োগ হয়েছে", ed.apply(eid))
        self.assertEqual(read(root), NEW)
        self.assertTrue(os.path.exists(os.path.join(
            ed.home, "edit-backups", eid + ".orig")))
        with self.assertRaises(editor.EditError):
            ed.apply(eid)  # not pending any more
        self.assertIn("ফিরিয়ে নিলাম", ed.rollback(eid))
        self.assertEqual(read(root), OLD)

    def test_every_applied_change_is_logged(self):
        ed, root = setup()
        eid = ed.propose("demo index.html :: t").split("change id ")[1][:8]
        ed.apply(eid)
        log = open(os.path.join(ed.home, "edit-log.txt"),
                   encoding="utf-8").read()
        self.assertIn(eid, log)
        self.assertIn("applied", log)
        self.assertIn("demo/index.html", log)
        self.assertIn(eid, ed.list())
        ed.rollback(eid)
        log = open(os.path.join(ed.home, "edit-log.txt"),
                   encoding="utf-8").read()
        self.assertIn("rolled_back", log)

    def test_cpanel_path_stays_inside_the_docroot(self):
        be = editor.CpanelBackend(
            "h", "u", "t", "/home/u/calculatr.in",
            http=lambda url, data=None: {"status": 1,
                                         "data": {"content": "x"}})
        self.assertEqual(be._split("about.php"),
                         ("/home/u/calculatr.in", "about.php"))
        self.assertEqual(be._split("sub/a.php"),
                         ("/home/u/calculatr.in/sub", "a.php"))
        for bad in ("../bharsha.online/index.php", "a/../../x.php"):
            with self.assertRaises(editor.EditError):
                be._split(bad)

    def test_absolute_path_is_refused(self):
        for bad in ("/home/memewala/bharsha.online/index.php",
                    "/etc/passwd.html"):
            with self.assertRaises(editor.EditError):
                editor.safe_path(bad)

    def test_a_cpanel_site_cannot_reach_another_site(self):
        calls = []

        def http(url, data=None):
            calls.append(url)
            return {"status": 0}

        cfg = {"sites": {"calculatr.in": {
            "backend": "cpanel", "host": "h", "user": "u",
            "token_env": "TOK", "docroot": "/home/u/calculatr.in"}}}
        ed = editor.Editor(
            tempfile.mkdtemp(), cfg, chain=Chain(NEW),
            backend_factory=lambda c: editor.CpanelBackend(
                "h", "u", "t", c["docroot"], http=http))
        with self.assertRaises(editor.EditError):
            ed.propose("calculatr.in ../bharsha.online/index.php :: x")
        self.assertEqual(calls, [])

    def test_a_minified_one_line_change_reads_as_the_change(self):
        old = "<html><body>" + "x" * 3000 + "END</body></html>"
        new = old.replace("END", "<p>Last updated: December 2026</p>END")
        diff = editor.make_diff(old, new, "about.php")
        text = "\n".join(diff)
        self.assertIn("Last updated: December 2026", text)
        self.assertLess(max(len(l) for l in diff), 200)
        self.assertLess(len(text), 900)

    def test_auto_restore_when_site_down(self):
        ed, root = setup(url_ok=False)
        eid = ed.propose("demo index.html :: t").split("change id ")[1][:8]
        out = ed.apply(eid)
        self.assertIn("হয়নি", out)
        self.assertIn("ফিরিয়ে আনা হয়েছে", out)
        self.assertEqual(read(root), OLD)

    def test_stale_preview_refused(self):
        ed, root = setup()
        eid = ed.propose("demo index.html :: t").split("change id ")[1][:8]
        with open(os.path.join(root, "index.html"), "w") as f:
            f.write("changed elsewhere")
        with self.assertRaises(editor.EditError):
            ed.apply(eid)
        self.assertEqual(read(root), "changed elsewhere")

    def test_rollback_refuses_over_newer_work(self):
        ed, root = setup()
        eid = ed.propose("demo index.html :: t").split("change id ")[1][:8]
        ed.apply(eid)
        with open(os.path.join(root, "index.html"), "w") as f:
            f.write("newer")
        with self.assertRaises(editor.EditError):
            ed.rollback(eid)

    def test_path_and_size_guards(self):
        ed, root = setup()
        for bad in ("../x.html", "/etc/passwd", ".htaccess", "a/.htaccess",
                    "img.png", "..", "wp-config.php/../../x.html"):
            with self.assertRaises(editor.EditError):
                ed.propose("demo %s :: x" % bad)
        with self.assertRaises(editor.EditError):
            ed.propose("nosuch index.html :: x")
        ed2, _ = setup(reply="x")  # less than half the size
        with self.assertRaises(editor.EditError):
            ed2.propose("demo index.html :: shrink")

    def test_symlink_escape_refused(self):
        ed, root = setup()
        outside = tempfile.mkdtemp()
        open(os.path.join(outside, "s.html"), "w").write("secret")
        os.symlink(outside, os.path.join(root, "link"))
        with self.assertRaises(editor.EditError):
            ed.propose("demo link/s.html :: x")

    def test_code_fence_stripped(self):
        ed, root = setup(reply="```html\n" + NEW.rstrip("\n") + "\n```")
        self.assertIn("title>New title", ed.propose("demo index.html :: t"))

    def test_cpanel_backend_uses_token_env_only(self):
        with self.assertRaises(editor.EditError):
            editor.backend_for({"backend": "cpanel", "host": "h",
                                "user": "u", "docroot": "/home/u/x",
                                "token_env": "NOPE"}, env={})
        calls = []

        def http(url, data=None):
            calls.append((url, data))
            return {"status": 1, "data": {"content": "c"}}
        be = editor.CpanelBackend("h", "u", "T", "/home/u/x/", http=http)
        self.assertEqual(be.read("a/b.html"), "c")
        self.assertIn("dir=%2Fhome%2Fu%2Fx%2Fa", calls[0][0])
        self.assertNotIn("T", calls[0][0])


class BrainGuardTest(unittest.TestCase):
    def test_apply_needs_stored_preview(self):
        ed, root = setup()
        b = Brain(ed.home)
        b._editor = ed
        self.assertIn("preview", b.handle("o", "apply deadbeef"))
        self.assertIn("preview", b.handle("o", "apply"))
        self.assertEqual(read(root), OLD)
        eid = b.handle("o", "edit demo index.html :: t").split(
            "change id ")[1][:8]
        self.assertEqual(read(root), OLD)
        self.assertIn("প্রয়োগ হয়েছে", b.handle("o", "apply " + eid))
        self.assertEqual(read(root), NEW)
        self.assertIn("ফিরিয়ে নিলাম", b.handle("o", "rollback " + eid))
        self.assertIn(eid, b.handle("o", "edits"))
        self.assertIn("nosuch", b.handle("o", "edit nosuch a.html :: x"))


if __name__ == "__main__":
    unittest.main()


class AppendedLineDiffTest(unittest.TestCase):
    def test_an_appended_line_is_not_buried_in_unchanged_text(self):
        old = "".join('<div class="x%d">text %d</div>' % (i, i)
                      for i in range(200)) + "\n"
        new = old[:-1] + "<p>Last updated: December 2026</p>\n"
        diff = editor.make_diff(old, new, "about-us.php")
        body = "\n".join(diff)
        self.assertIn("Last updated: December 2026", body)
        self.assertTrue(all(len(l) < 200 for l in diff))
        self.assertLess(len(body), 900)
