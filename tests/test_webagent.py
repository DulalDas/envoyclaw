import http.server
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from functools import partial

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import webagent, seo
from envoyclaw.assistant.browser import find_chrome, BrowserError


class Chain:
    """Scripted model: returns the queued JSON replies in order."""
    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def chat(self, messages, max_tokens=0):
        self.prompts.append(messages[0]["content"])
        return self.replies.pop(0)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def have_chrome():
    try:
        find_chrome({})
        return True
    except BrowserError:
        return False


class WebAgentUnit(unittest.TestCase):
    def test_split_and_normalize(self):
        self.assertEqual(webagent.split_arg("a.com :: do x"), ("a.com", "do x"))
        self.assertEqual(webagent.split_arg("a.com do x"), ("a.com", "do x"))
        self.assertEqual(webagent.normalize_url("captions.site"),
                         "https://captions.site")
        self.assertEqual(webagent.normalize_url(
            "captions", {"captions": "https://captions.site"}),
            "https://captions.site")

    def test_blocked_click_words(self):
        for s in ("Sign in", "Buy now", "Checkout", "Subscribe", "Delete"):
            self.assertTrue(webagent.BLOCKED_CLICK.search(s), s)
        for s in ("Generate", "Calculate", "Next", "Copy"):
            self.assertFalse(webagent.BLOCKED_CLICK.search(s), s)

    def test_private_url_refused(self):
        with self.assertRaises(BrowserError):
            webagent.run(Chain([]), "x", {}, tempfile.mkdtemp(),
                         "http://127.0.0.1:1/", "t")


@unittest.skipUnless(have_chrome(), "no Chrome here")
class WebAgentLive(unittest.TestCase):
    def test_fill_click_wait_read(self):
        d = os.path.join(os.path.dirname(__file__), "fixtures")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "index.html"), "w") as f:
            f.write(FIXTURE)
        srv = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(Quiet, directory=d))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/" % srv.server_address[1]
        orig = webagent._check_public
        webagent._check_public = lambda u: None
        base = tempfile.mkdtemp()
        try:
            chain = Chain([
                '{"action":"fill","index":0,"value":"Kolkata"}',
                '{"action":"select","index":1,"value":"Attitude"}',
                '{"action":"click","index":3}',   # Sign in: refused
                '{"action":"click","index":2}',
                '{"action":"wait","seconds":1}',
                '{"action":"done","answer":"Result: Attitude vibes on Kolkata"}'])
            ans, shot, log = webagent.run(
                chain, find_chrome({}), {"no_sandbox": True}, base, url, "t")
            self.assertIn("Attitude vibes on Kolkata", ans)
            self.assertTrue(any("refused to click" in l for l in log), log)
            self.assertTrue(shot and os.path.getsize(shot) > 1000)
            # the model was shown the page's fields
            self.assertIn("Topic", chain.prompts[0])
            for _ in range(20):  # profile cleanup may lag a moment
                left = [x for x in os.listdir(base) if x.startswith("ec-")]
                if not left:
                    break
                time.sleep(0.5)
            self.assertEqual(os.listdir(base), [os.path.basename(shot)])
        finally:
            webagent._check_public = orig
            srv.shutdown()
            shutil.rmtree(d, ignore_errors=True)


FIXTURE = """<html><head><title>Caption Gen</title></head><body>
<h1>Caption generator</h1>
<input id=t placeholder="Topic">
<select id=s><option>Funny</option><option>Attitude</option></select>
<button id=b onclick="setTimeout(function(){document.getElementById('o').innerText='Result: '+document.getElementById('s').value+' vibes on '+document.getElementById('t').value},600)">Generate</button>
<a href="/login">Sign in</a><div id=o></div></body></html>"""

if __name__ == "__main__":
    unittest.main()
