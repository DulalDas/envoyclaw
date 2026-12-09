"""Real headless Chrome against a local mock site: login, post with
approval, element screenshot, and a mock reCAPTCHA v2 grid solved by
coordinate clicks. Skipped when Chrome is not installed."""
import http.server
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant.browser import Browser
from envoyclaw.assistant.captcha import Handoff
from envoyclaw.assistant.flows import FlowRunner
from envoyclaw.config import save_config

CHROME = any(shutil.which(n) for n in ("google-chrome", "chromium",
                                       "chromium-browser"))

LOGIN = """<html><body><form id=f onsubmit="document.cookie='sess=1;path=/';
location='/dash';return false;"><input id=u><input id=p type=password>
<button id=go type=submit>Sign in</button></form></body></html>"""
DASH = "<html><body><h1 id=views>views: 7</h1><a href=/new>new</a></body></html>"
NEW = """<html><body><input id=t><div id=b contenteditable=true
style="height:40px;border:1px solid"></div>
<button id=pub onclick="location='/live?t='+encodeURIComponent(
document.getElementById('t').value)+'&b='+encodeURIComponent(
document.getElementById('b').innerText)">Publish</button></body></html>"""
LIVE = "<html><body><a class=link href='/p/1'>post</a></body></html>"
# Mock challenge: 400x580 frame, 3x3 tiles laid out like Google's widget
FRAME = """<html><body style="margin:0"><div style="position:relative;
width:400px;height:580px;background:#eee">%s
<button id=v style="position:absolute;left:300px;top:540px"
onclick="fetch('/verify?sel='+sel.join(','))">VERIFY</button></div>
<script>var sel=[];function t(n){sel.push(n);}</script></body></html>"""
TILES = "".join(
    '<div onclick="t(%d)" style="position:absolute;left:%dpx;top:%dpx;'
    'width:120px;height:120px;background:#ccc"></div>' % (
        i + 1, 8 + (i % 3) * 128, 128 + (i // 3) * 125) for i in range(9))
CAPTCHA = """<html><body><textarea name=g-recaptcha-response
style="display:none"></textarea>
<iframe src="/recaptcha/api2/bframe" width=400 height=580
style="border:0"></iframe>
<script>setInterval(function(){fetch('/state').then(r=>r.text()).then(
function(t){if(t=='ok')document.querySelector('textarea').value=
'x'.repeat(40);});},300);</script></body></html>"""


class Site(http.server.BaseHTTPRequestHandler):
    hits = []
    state = {"selected": None}

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path
        if path.startswith("/verify"):
            Site.state["selected"] = path.split("sel=")[1]
            body = "ok"
        elif path == "/state":
            body = "ok" if Site.state["selected"] == "1,5,9" else "no"
        else:
            Site.hits.append(path)
            p = path.split("?")[0]
            body = {"/login": LOGIN, "/dash": DASH, "/new": NEW,
                    "/live": LIVE, "/captcha": CAPTCHA,
                    "/recaptcha/api2/bframe": FRAME % TILES}.get(
                        p, "<html>404</html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())


@unittest.skipUnless(CHROME, "no Chrome installed")
class ChromeFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        save_config(self.t.name, {"default_mode": "chat"})
        base = "http://127.0.0.1:%d" % self.port
        self.site = {
            "base_url": base, "login_url": base + "/login",
            "user_env": "U", "pass_env": "P", "check_url": base + "/dash",
            "success_url_contains": "/dash",
            "flows": {
                "post": {"type": "post", "url": base + "/new",
                         "fields": [
                             {"name": "title", "selector": "#t",
                              "arg": "title"},
                             {"name": "body", "selector": "#b",
                              "arg": "body", "kind": "contenteditable"}],
                         "submit_selector": "#pub", "wait": 2,
                         "result_selector": "a.link"},
                "views": {"type": "read", "url": base + "/dash",
                          "selector": "#views", "login": False}}}
        self.br = Browser(self.t.name, {"no_sandbox": True, "headed": False},
                          env={"U": "me", "P": "pw"})
        self.asked = []

    def tearDown(self):
        self.t.cleanup()

    def runner(self, answers):
        ho = Handoff(None, timeout=5)
        seq = list(answers)

        def notify(text, photo=None):
            self.asked.append((text, photo))
            ho.offer(seq.pop(0))
        ho.notify = notify
        return FlowRunner(self.t.name, {"flow_sites": {"s": self.site}},
                          self.br, ho), ho

    def test_login_then_post_with_approval(self):
        r, _ = self.runner(["yes"])
        text, shot = r.run("s", "login")
        self.assertIn("login হয়ে গেছে", text)
        text, shot = r.run("s", "post", "title=Hello there | body=Body text")
        self.assertIn("/p/1", text)
        self.assertTrue(os.path.getsize(shot) > 500)
        self.assertTrue(self.asked[0][1])  # preview screenshot was sent
        hit = [h for h in Site.hits if h.startswith("/live")][-1]
        self.assertIn("Hello", hit)
        text, _ = r.run("s", "views")
        self.assertIn("views: 7", text)

    def test_mock_recaptcha_grid_solved_by_owner_replies(self):
        from envoyclaw.assistant import captcha
        from envoyclaw.assistant.flowkit import open_page
        Site.state["selected"] = None
        ho = Handoff(None, timeout=10)
        shots = []

        def notify(text, photo=None):
            shots.append(photo)
            ho.offer("1 5 9")
        ho.notify = notify
        with open_page(self.br, "cap") as page:
            page.goto("http://127.0.0.1:%d/captcha" % self.port)
            page.sleep(1)
            self.assertEqual(captcha.detect(page), "recaptcha_v2")
            ok, why = captcha.solve_recaptcha_v2(page, ho, self.br.base)
        self.assertTrue(ok, why)
        self.assertEqual(Site.state["selected"], "1,5,9")
        self.assertTrue(os.path.getsize(shots[0]) > 500)


if __name__ == "__main__":
    unittest.main()
