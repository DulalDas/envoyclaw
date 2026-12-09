import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.config import save_config
from envoyclaw.assistant import captcha, flows
from envoyclaw.assistant.browser import Browser
from envoyclaw.assistant.captcha import Handoff
from envoyclaw.assistant.flows import FlowError, FlowRunner, parse_args


class FakePage:
    """Dict-driven page. pages: url -> {"sel": {selector: info}, "text"}.
    hooks: click(selector) -> optional new url."""

    def __init__(self, pages, hooks=None, start=""):
        self.pages = pages
        self.hooks = hooks or {}
        self._url = start
        self.filled = {}
        self.clicks = []
        self.points = []
        self.cookies_set = []
        self.flags = {}

    def _p(self):
        return self.pages.get(self._url, {"sel": {}, "text": ""})

    def goto(self, url):
        self._url = url

    def url(self):
        return self._url

    def text(self):
        return self._p().get("text", "")

    def exists(self, sel):
        return any(s in self._p()["sel"] for s in sel.split(", "))

    def visible(self, sel):
        for s in sel.split(", "):
            i = self._p()["sel"].get(s)
            if i is not None and i.get("visible", True):
                return True
        return False

    def wait_for(self, sel, timeout=10):
        return self.exists(sel)

    def fill(self, sel, value, kind="text"):
        if not self.exists(sel):
            return "missing"
        self.filled[sel] = value
        return "ok"

    def click(self, sel):
        if not self.exists(sel):
            return "missing"
        self.clicks.append(sel)
        new = self.hooks.get(sel)
        if callable(new):
            new = new(self)
        if new:
            self._url = new
        return "ok"

    def rect(self, sel):
        for s in sel.split(", "):
            i = self._p()["sel"].get(s)
            if i is not None:
                return i.get("rect", {"x": 0, "y": 0, "w": 10, "h": 10})

    def click_at(self, x, y):
        self.points.append((round(x), round(y)))

    def screenshot(self, path, clip=None):
        with open(path, "wb") as f:
            f.write(b"png")
        return path

    def eval(self, js):
        if "g-recaptcha-response" in js:
            return self.flags.get("solved", False)
        if "innerText" in js and "e.href" not in js:
            return self._p().get("read")
        if "e.href" in js:
            return self._p().get("result")
        return None

    def set_cookies(self, c):
        self.cookies_set = c

    def get_cookies(self):
        return [{"name": "s", "value": "1"}]

    def sleep(self, s):
        pass


import contextlib


def opener_for(page):
    @contextlib.contextmanager
    def op(site):
        yield page
    return op


SITE = {"base_url": "https://blog.test", "user_env": "U", "pass_env": "P",
        "login_url": "https://blog.test/login", "user_selector": "#u",
        "pass_selector": "#p", "submit_selector": "#go",
        "success_url_contains": "/dash",
        "flows": {
            "post": {"type": "post", "url": "https://blog.test/new",
                     "fields": [
                         {"name": "title", "selector": "#t", "arg": "title"},
                         {"name": "body", "selector": "#b", "arg": "body"}],
                     "submit_selector": "#pub",
                     "result_selector": "a.link"},
            "signup": {"type": "signup", "login": False,
                       "url": "https://blog.test/join",
                       "fields": [
                           {"name": "email", "selector": "#e",
                            "env": "SIGNUP_EMAIL"}],
                       "submit_selector": "#join"},
            "pay": {"type": "form", "login": False,
                    "url": "https://blog.test/pay",
                    "fields": [{"name": "card", "selector": "#cardnumber",
                                "value": "x"}],
                    "submit_selector": "#s"},
            "stats": {"type": "read", "url": "https://blog.test/stats",
                      "selector": "#views", "login": False}}}

PAGES = {
    "https://blog.test/login": {"sel": {"#u": {}, "#p": {}, "#go": {}}},
    "https://blog.test/dash": {"sel": {}, "text": "welcome"},
    "https://blog.test/new": {"sel": {"#t": {}, "#b": {}, "#pub": {}}},
    "https://blog.test/live": {"sel": {"a.link": {}}, "text": "published",
                               "result": "https://blog.test/p/1"},
    "https://blog.test/join": {"sel": {"#e": {}, "#join": {}}},
    "https://blog.test/pay": {"sel": {"#cardnumber": {}, "#s": {}}},
    "https://blog.test/stats": {"sel": {"#views": {}}, "read": "views: 42"},
}


def runner(home, env, answers=None, hooks=None, site=None, start=""):
    save_config(home, {"default_mode": "chat"})
    cfg = {"flow_sites": {"blog": site or SITE}}
    br = Browser(home, {}, env=env)
    asked = []
    seq = list(answers or [])

    ho = Handoff(None, timeout=1)

    def notify(text, photo=None):
        asked.append((text, photo))
        ho.offer(seq.pop(0) if seq else "no")
    ho.notify = notify
    page = FakePage(PAGES, hooks or {"#go": "https://blog.test/dash",
                                     "#pub": "https://blog.test/live"},
                    start)
    r = FlowRunner(home, cfg, br, ho, opener=opener_for(page))
    return r, page, asked


class ParseTest(unittest.TestCase):
    def test_args(self):
        self.assertEqual(parse_args("title=Hi | body=a=b | x"),
                         {"title": "Hi", "body": "a=b"})

    def test_reply_and_tiles(self):
        self.assertEqual(captcha.parse_reply("2 5 6"), (3, [2, 5, 6],
                                                        set()))
        c, t, f = captcha.parse_reply("4x4: 1 16, reload")
        self.assertEqual((c, t, f), (4, [1, 16], {"reload"}))
        rect = {"x": 100, "y": 50, "w": 400, "h": 580}
        pts = captcha.tile_centers(rect, [1, 9, 10], 3)
        self.assertEqual(len(pts), 2)  # tile 10 does not exist in 3x3
        self.assertLess(pts[0][0], pts[1][0])
        self.assertLess(pts[0][1], pts[1][1])

    def test_handoff_roundtrip_and_timeout(self):
        got = []
        ho = Handoff(lambda t, p=None: got.append(t), timeout=0.2)
        self.assertIsNone(ho.ask("q"))  # nobody answers
        ho2 = Handoff(None, timeout=1)

        def notify(t, p=None):
            threading.Timer(0.05, lambda: ho2.offer("hello")).start()
        ho2.notify = notify
        self.assertEqual(ho2.ask("q"), "hello")
        self.assertFalse(ho2.offer("stray"))


class CaptchaTest(unittest.TestCase):
    def _v2(self, answers):
        frame = {"x": 100, "y": 50, "w": 400, "h": 580}
        pages = {"u": {"sel": {
            'iframe[src*="recaptcha/api2/anchor"]': {
                "rect": {"x": 10, "y": 10, "w": 304, "h": 78}},
            'iframe[src*="recaptcha/api2/bframe"]': {"rect": frame}}}}
        page = FakePage(pages, start="u")
        ho = Handoff(None, timeout=1)
        seq = list(answers)
        asked = []

        def notify(t, p=None):
            asked.append((t, p))
            ans = seq.pop(0)
            if ans == "SOLVE":
                page.flags["solved"] = True
                ans = "2"
            ho.offer(ans)
        ho.notify = notify
        return page, ho, asked

    def test_v2_owner_solves_in_two_rounds(self):
        page, ho, asked = self._v2(["1 3", "SOLVE"])
        d = tempfile.mkdtemp()
        ok, why = captcha.solve_recaptcha_v2(page, ho, d)
        self.assertTrue(ok, why)
        self.assertEqual(len(asked), 2)
        self.assertTrue(os.path.exists(asked[0][1]))  # screenshot sent
        # checkbox click + 2 tiles + verify in round 1, 1 tile + verify
        self.assertEqual(len(page.points), 3 + 2)  # tiles + verify, twice

    def test_v2_skip_timeout_and_no_channel(self):
        page, ho, _ = self._v2(["skip"])
        ok, why = captcha.solve_recaptcha_v2(page, ho, tempfile.mkdtemp())
        self.assertFalse(ok)
        self.assertIn("skipped", why)
        page2, _, _ = self._v2([])
        ok, why = captcha.solve_recaptcha_v2(
            page2, Handoff(None), tempfile.mkdtemp())
        self.assertFalse(ok)
        self.assertIn("no chat channel", why)
        ho = Handoff(lambda t, p=None: None, timeout=0.1)
        ok, why = captcha.solve_recaptcha_v2(page2, ho, tempfile.mkdtemp())
        self.assertIn("timed out", why)

    def test_v3_and_hcaptcha_are_honest(self):
        pages = {"u": {"sel": {'script[src*="recaptcha/api.js?render="]':
                               {}}}}
        page = FakePage(pages, start="u")
        self.assertEqual(captcha.detect(page), "recaptcha_v3")
        ok, why = captcha.handle(page, Handoff(None), "/tmp")
        self.assertTrue(ok)
        self.assertIn("nothing to hand off", why)
        pages = {"u": {"sel": {'iframe[src*="hcaptcha.com"]': {}}}}
        ok, why = captcha.handle(FakePage(pages, start="u"),
                                 Handoff(None), "/tmp")
        self.assertFalse(ok)
        self.assertIn("out of reach", why)


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.env = {"U": "me", "P": "s3cret-pw", "SIGNUP_EMAIL": "a@b.co"}

    def tearDown(self):
        self.t.cleanup()

    def test_login_ok_saves_session_and_hides_secret(self):
        r, page, _ = runner(self.t.name, self.env)
        text, _ = r.run("blog", "login")
        self.assertIn("login হয়ে গেছে", text)
        self.assertNotIn("s3cret-pw", text)
        self.assertEqual(page.filled["#p"], "s3cret-pw")
        self.assertTrue(r.browser._load_cookies("blog"))
        self.assertEqual(oct(os.stat(r.browser._cookie_file("blog"))
                             .st_mode & 0o777), "0o600")

    def test_login_without_env_and_failed_login(self):
        r, _, _ = runner(self.t.name, {})
        with self.assertRaises(FlowError) as c:
            r.run("blog", "login")
        self.assertIn("সেট করা নেই", str(c.exception))
        r, _, _ = runner(self.t.name, self.env,
                         hooks={"#go": "https://blog.test/login"})
        with self.assertRaises(FlowError) as c:
            r.run("blog", "login")
        self.assertIn("login হয়নি", str(c.exception))

    def test_post_publishes_after_yes(self):
        r, page, asked = runner(self.t.name, self.env, answers=["yes"])
        text, _ = r.run("blog", "post", "title=Hello | body=World text")
        self.assertIn("https://blog.test/p/1", text)
        self.assertEqual(page.filled["#t"], "Hello")
        self.assertIn("#pub", page.clicks)
        self.assertEqual(len(asked), 1)  # the approval preview
        self.assertTrue(asked[0][1])  # with a screenshot

    def test_post_cancelled_does_not_publish(self):
        r, page, _ = runner(self.t.name, self.env, answers=["no thanks"])
        with self.assertRaises(FlowError) as c:
            r.run("blog", "post", "title=Hello | body=World")
        self.assertIn("কিছু জমা হয়নি", str(c.exception))
        self.assertNotIn("#pub", page.clicks)

    def test_missing_value_is_never_invented(self):
        r, page, _ = runner(self.t.name, self.env, answers=["yes"])
        with self.assertRaises(FlowError) as c:
            r.run("blog", "post", "title=Only a title")
        self.assertIn("নিজে বানিয়ে বসাই না", str(c.exception))
        self.assertNotIn("#pub", page.clicks)
        r, _, _ = runner(self.t.name, {"U": "me", "P": "x"},
                         answers=["yes"])
        with self.assertRaises(FlowError) as c:
            r.run("blog", "signup")
        self.assertIn("নিজে বানিয়ে বসাই না", str(c.exception))

    def test_signup_uses_env_value(self):
        r, page, _ = runner(self.t.name, self.env, answers=["yes"],
                            hooks={"#join": "https://blog.test/dash"})
        text, _ = r.run("blog", "signup")
        self.assertEqual(page.filled["#e"], "a@b.co")
        self.assertNotIn("a@b.co", text)  # field names only

    def test_layout_change_names_the_selector(self):
        site = dict(SITE, flows={"post": dict(
            SITE["flows"]["post"], submit_selector="#gone")})
        r, _, _ = runner(self.t.name, self.env, answers=["yes"], site=site)
        with self.assertRaises(FlowError) as c:
            r.run("blog", "post", "title=a | body=b")
        self.assertIn("#gone", str(c.exception))

    def test_payment_form_refused(self):
        r, _, _ = runner(self.t.name, self.env, answers=["yes"])
        with self.assertRaises(FlowError) as c:
            r.run("blog", "pay")
        self.assertIn("পেমেন্টের তথ্য", str(c.exception))

    def test_read_flow_and_unknown(self):
        r, _, _ = runner(self.t.name, self.env)
        text, _ = r.run("blog", "stats")
        self.assertIn("views: 42", text)
        with self.assertRaises(FlowError):
            r.run("blog", "nope")
        with self.assertRaises(FlowError):
            r.run("other", "login")

    def test_outside_host_refused(self):
        site = dict(SITE, login_url="https://evil.test/login")
        r, _, _ = runner(self.t.name, self.env, site=site)
        with self.assertRaises(FlowError) as c:
            r.run("blog", "login")
        self.assertIn("বাইরে", str(c.exception))

    def test_saved_session_is_reused(self):
        r, page, _ = runner(self.t.name, self.env, answers=["yes"],
                            site=dict(SITE, check_url="https://blog.test/dash"))
        r.browser._save_cookies("blog", [{"name": "s", "value": "1"}])
        page.pages = dict(PAGES)
        r.run("blog", "post", "title=a | body=b")
        self.assertNotIn("#go", page.clicks)  # no fresh login
        self.assertTrue(page.cookies_set)

    def test_confirm_false_runs_unattended(self):
        site = dict(SITE, flows={"post": dict(SITE["flows"]["post"],
                                              confirm=False)})
        r, page, asked = runner(self.t.name, self.env, site=site)
        r.run("blog", "post", "title=a | body=b")
        self.assertEqual(asked, [])
        self.assertIn("#pub", page.clicks)


if __name__ == "__main__":
    unittest.main()
