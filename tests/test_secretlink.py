import http.client
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.assistant import secretlink as sl
from envoyclaw.assistant.brain import Brain
from envoyclaw.config import save_config


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def make(base="https://x.test/envoyclaw-secret"):
    d = tempfile.mkdtemp()
    env = os.path.join(d, "secrets.env")
    cfg = {"secrets": {"base_url": base}}
    clock = Clock()
    notes = []
    links = sl.SecretLinks(cfg, notify=notes.append, now=clock, env_file=env)
    return links, env, clock, notes


class Server:
    def __init__(self, links):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0),
                                       links.make_handler())
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read().decode()
        out = (r.status, data, dict(r.getheaders()))
        c.close()
        return out

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def token_of(reply):
    return reply.split("/s/")[1].split()[0].split("\n")[0]


class RequestTest(unittest.TestCase):
    def test_link_is_https_and_random(self):
        links, _, _, _ = make()
        a = links.request("GROQ_API_KEY")
        b = links.request("groq_api_key")
        self.assertIn("https://x.test/envoyclaw-secret/s/", a)
        self.assertGreaterEqual(len(token_of(a)), 43)  # 32 bytes b64
        self.assertNotEqual(token_of(a), token_of(b))

    def test_refuses_without_https(self):
        for base in ("", "http://x.test", "http://localhost:8080"):
            links, _, _, _ = make(base)
            self.assertNotIn("/s/", links.request("GROQ_API_KEY"))
            self.assertEqual(links._tokens, {})

    def test_allowlist(self):
        links, _, _, _ = make()
        for bad in ("PATH", "LD_PRELOAD", "TELEGRAM_BOT_TOKEN",
                    "WAHA_API_KEY", "PYTHONPATH", "FOO_BAR", "a b",
                    "GROQ_API_KEY; rm", "../x"):
            self.assertNotIn("/s/", links.request(bad), bad)
        self.assertEqual(links._tokens, {})

    def test_extra_allowed_cannot_add_core_vars(self):
        cfg = {"secrets": {"extra_allowed": ["MY_KEY", "PATH",
                                             "TELEGRAM_BOT_TOKEN",
                                             "LD_PRELOAD"]}}
        names = sl.allowed_names(cfg)
        self.assertIn("MY_KEY", names)
        for n in ("PATH", "TELEGRAM_BOT_TOKEN", "LD_PRELOAD"):
            self.assertNotIn(n, names)

    def test_active_cap(self):
        links, _, _, _ = make()
        for _ in range(sl.MAX_ACTIVE):
            self.assertIn("/s/", links.request("GROQ_API_KEY"))
        self.assertNotIn("/s/", links.request("GROQ_API_KEY"))


class ConsumeTest(unittest.TestCase):
    def test_single_use_and_file_mode(self):
        links, env, _, notes = make()
        t = token_of(links.request("GROQ_API_KEY"))
        before = dict(os.environ)
        self.assertEqual(links.consume(t, "gsk_abc123"), "GROQ_API_KEY")
        self.assertEqual(dict(os.environ), before)  # no env injection
        self.assertEqual(stat.S_IMODE(os.stat(env).st_mode), 0o600)
        self.assertIn('GROQ_API_KEY="gsk_abc123"', open(env).read())
        with self.assertRaises(sl.SecretError):
            links.consume(t, "again")
        self.assertEqual(len(notes), 1)
        self.assertNotIn("gsk_abc123", notes[0])

    def test_expiry_15_minutes(self):
        links, env, clock, _ = make()
        t = token_of(links.request("GROQ_API_KEY"))
        clock.t += 899
        self.assertEqual(links.peek(t), "GROQ_API_KEY")
        clock.t += 2
        with self.assertRaises(sl.SecretError):
            links.consume(t, "v")
        self.assertFalse(os.path.exists(env))

    def test_wrong_token(self):
        links, env, _, _ = make()
        links.request("GROQ_API_KEY")
        with self.assertRaises(sl.SecretError):
            links.consume("x" * 43, "v")
        self.assertFalse(os.path.exists(env))

    def test_replaces_existing_line_and_keeps_others(self):
        links, env, _, _ = make()
        with open(env, "w") as f:
            f.write('OTHER="1"\nGROQ_API_KEY="old"\n')
        os.chmod(env, 0o644)
        links.consume(token_of(links.request("GROQ_API_KEY")), "new")
        text = open(env).read()
        self.assertIn('OTHER="1"', text)
        self.assertIn('GROQ_API_KEY="new"', text)
        self.assertNotIn("old", text)
        self.assertEqual(stat.S_IMODE(os.stat(env).st_mode), 0o600)

    def test_quotes_and_backslash_escaped(self):
        links, env, _, _ = make()
        links.consume(token_of(links.request("GROQ_API_KEY")), 'a"b\\c')
        self.assertIn('GROQ_API_KEY="a\\"b\\\\c"', open(env).read())

    def test_bad_values_rejected_token_kept(self):
        links, env, _, _ = make()
        t = token_of(links.request("GROQ_API_KEY"))
        for bad in ("", "   ", "a\nB=1", "x" * (sl.MAX_VALUE + 1), "a\x00b"):
            with self.assertRaises(sl.SecretError):
                links.consume(t, bad)
            if links.peek(t) is None:
                break
        self.assertFalse(os.path.exists(env))

    def test_write_failure_is_loud_and_never_notifies(self):
        links, _, _, notes = make()
        links.env_file = "/nonexistent-dir-xyz/secrets.env"
        t = token_of(links.request("GROQ_API_KEY"))
        with self.assertRaises(sl.SecretError) as cm:
            links.consume(t, "secretvalue")
        self.assertNotIn("secretvalue", str(cm.exception))
        self.assertEqual(notes, [])
        self.assertEqual(links.peek(t), "GROQ_API_KEY")  # retry allowed
        for _ in range(sl.MAX_TRIES - 1):
            with self.assertRaises(sl.SecretError):
                links.consume(t, "secretvalue")
        self.assertIsNone(links.peek(t))  # burned after repeated failure


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self.links, self.env, self.clock, self.notes = make()
        self.srv = Server(self.links)

    def tearDown(self):
        self.srv.close()

    def new_token(self):
        return token_of(self.links.request("GROQ_API_KEY"))

    def post(self, t, value, extra=None):
        body = "value=" + value
        h = {"Content-Type": "application/x-www-form-urlencoded",
             "Content-Length": str(len(body))}
        return self.srv.req("POST", "/s/" + t, body, h)

    def test_get_form_does_not_consume_and_is_hardened(self):
        t = self.new_token()
        code, html, hdr = self.srv.req("GET", "/s/" + t)
        self.assertEqual(code, 200)
        self.assertIn("type='password'", html)
        self.assertIn("GROQ_API_KEY", html)
        self.assertEqual(hdr["Cache-Control"], "no-store")
        self.assertEqual(hdr["Referrer-Policy"], "no-referrer")
        self.assertEqual(self.srv.req("GET", "/s/" + t)[0], 200)
        self.assertFalse(os.path.exists(self.env))

    def test_post_saves_once(self):
        t = self.new_token()
        code, html, _ = self.post(t, "gsk_live_9")
        self.assertEqual(code, 200)
        self.assertIn("save hoyeche", html)
        self.assertNotIn("gsk_live_9", html)
        self.assertIn('GROQ_API_KEY="gsk_live_9"', open(self.env).read())
        self.assertEqual(self.post(t, "other")[0], 404)
        self.assertEqual(self.srv.req("GET", "/s/" + t)[0], 404)
        self.assertEqual(len(self.notes), 1)

    def test_url_encoded_value_decoded(self):
        t = self.new_token()
        self.post(t, "a%2Bb%20c")
        self.assertIn('GROQ_API_KEY="a+b c"', open(self.env).read())

    def test_unknown_and_malformed_paths(self):
        for p in ("/", "/s/", "/s/short", "/s/" + "A" * 43, "/x/y",
                  "/s/../etc"):
            self.assertEqual(self.srv.req("GET", p)[0], 404, p)
        self.assertEqual(self.srv.req("POST", "/s/" + "A" * 43, "value=x",
                                      {"Content-Length": "7"})[0], 404)

    def test_expired_link_404(self):
        t = self.new_token()
        self.clock.t += 901
        self.assertEqual(self.srv.req("GET", "/s/" + t)[0], 404)
        self.assertEqual(self.post(t, "v")[0], 404)
        self.assertFalse(os.path.exists(self.env))

    def test_post_size_cap(self):
        t = self.new_token()
        body = "value=" + "a" * (sl.MAX_BODY + 10)
        code, _, _ = self.srv.req("POST", "/s/" + t, body,
                                  {"Content-Length": str(len(body))})
        self.assertEqual(code, 413)
        self.assertFalse(os.path.exists(self.env))
        self.assertEqual(self.links.peek(t), "GROQ_API_KEY")

    def test_missing_content_length(self):
        t = self.new_token()
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        c.putrequest("POST", "/s/" + t)
        c.endheaders()
        self.assertEqual(c.getresponse().status, 411)
        c.close()

    def test_oversized_value_under_body_cap_rejected(self):
        t = self.new_token()
        code, html, _ = self.post(t, "a" * (sl.MAX_VALUE + 1))
        self.assertEqual(code, 400)
        self.assertNotIn("save hoyeche", html)
        self.assertFalse(os.path.exists(self.env))

    def test_write_failure_page_says_not_saved(self):
        self.links.env_file = "/nonexistent-dir-xyz/secrets.env"
        t = self.new_token()
        code, html, _ = self.post(t, "gsk_zzz")
        self.assertEqual(code, 500)
        self.assertIn("Save hoy ni", html)
        self.assertNotIn("save hoyeche", html)
        self.assertNotIn("gsk_zzz", html)
        self.assertEqual(self.notes, [])

    def test_secret_never_printed(self):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), \
                contextlib.redirect_stderr(buf):
            self.post(self.new_token(), "gsk_hidden_77")
        self.assertNotIn("gsk_hidden_77", buf.getvalue())


class BrainTest(unittest.TestCase):
    def test_command_registered_and_replies(self):
        home = tempfile.mkdtemp()
        save_config(home, {"secrets": {
            "base_url": "https://x.test/envoyclaw-secret"}})
        b = Brain(home)
        cap, arg = b.registry.route("secret GROQ_API_KEY")
        self.assertIsNotNone(cap)
        self.assertFalse(cap.writes)
        self.assertIn("https://x.test/envoyclaw-secret/s/",
                      b.handle("cli", "secret GROQ_API_KEY"))
        self.assertIn("jabe na", b.handle("cli", "secret PATH"))

    def test_router_knows_secret_tool(self):
        from envoyclaw.assistant import router
        self.assertIn("secret", router.ALLOWED)
        self.assertIn("secret", router.PREVIEW_TOOLS)


if __name__ == "__main__":
    unittest.main()
