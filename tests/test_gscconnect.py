import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.assistant import gsc as gsc_mod
from envoyclaw.assistant import gscconnect as gc
from envoyclaw.assistant import intents
from envoyclaw.assistant.brain import Brain
from envoyclaw.channels import inbox, telegram
from envoyclaw.config import save_config
from envoyclaw.providers import Provider, ProviderChain

ENV = {"ENVOYCLAW_GSC_CLIENT_ID": "cid.apps.test",
       "ENVOYCLAW_GSC_CLIENT_SECRET": "csecret-xyz"}
REFRESH = "1//refresh-token-SECRET"
CODE = "4/0AX-one-time-CODE"


class Google:
    """Mock of Google's token endpoint and the Search Console API."""

    def __init__(self, exchange_ok=True, sites=("sc-domain:calculatr.in",),
                 api_ok=True):
        self.calls = []
        self.exchange_ok = exchange_ok
        self.sites = list(sites)
        self.api_ok = api_ok

    def __call__(self, url, data=None, headers=None, timeout=30):
        self.calls.append((url, data))
        if url == gsc_mod.TOKEN_URL:
            form = urllib.parse.parse_qs((data or b"").decode())
            if form.get("grant_type") == ["authorization_code"]:
                if not self.exchange_ok or form["code"] != [CODE]:
                    raise gsc_mod.GscError("bad code")
                return {"access_token": "at", "refresh_token": REFRESH}
            if form.get("refresh_token") == [REFRESH]:
                return {"access_token": "at-2"}
            raise gsc_mod.GscError("bad refresh")
        if url.endswith("/sites"):
            if not self.api_ok:
                raise gsc_mod.GscError("denied")
            return {"siteEntry": [{"siteUrl": s} for s in self.sites]}
        return {"rows": [{"keys": ["emi calculator"], "clicks": 5,
                          "impressions": 100, "ctr": 0.05, "position": 7.2}]}


def make(google=None, env=None):
    d = tempfile.mkdtemp()
    envfile = os.path.join(d, "secrets.env")
    google = google or Google()
    got = []
    c = gc.GscConnect({}, env=dict(ENV) if env is None else env,
                      http=google, env_file=envfile,
                      on_connected=got.append)
    return c, google, envfile, got


def state_of(reply):
    url = [w for w in reply.split() if w.startswith("https://accounts")][0]
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query), url


def redirect(state, code=CODE, base="http://127.0.0.1:8765"):
    return "%s/?state=%s&code=%s&scope=%s" % (
        base, state, urllib.parse.quote(code, safe=""),
        "https://www.googleapis.com/auth/webmasters.readonly")


class StartTest(unittest.TestCase):
    def test_consent_url(self):
        c, _, _, _ = make()
        reply = c.start("o")
        q, url = state_of(reply)
        self.assertEqual(q["client_id"], ["cid.apps.test"])
        self.assertEqual(q["scope"], [gc.SCOPE])
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:8765"])
        self.assertGreaterEqual(len(q["state"][0]), 24)
        self.assertNotIn("csecret", reply)
        self.assertIn("paste", reply)

    def test_missing_client_creds_explains(self):
        c, _, _, _ = make(env={})
        reply = c.start("o")
        self.assertNotIn("accounts.google", reply)
        self.assertIn("secret ENVOYCLAW_GSC_CLIENT_ID", reply)


class ExchangeTest(unittest.TestCase):
    def test_happy_path(self):
        c, g, envfile, got = make()
        q, _ = state_of(c.start("o"))
        out = c.handle_redirect("o", "ei je: " + redirect(q["state"][0]))
        self.assertIn("connected", out)
        self.assertIn("1 টা site", out)
        for secret in (CODE, REFRESH, "csecret"):
            self.assertNotIn(secret, out)
        text = open(envfile).read()
        self.assertIn('ENVOYCLAW_GSC_REFRESH_TOKEN="%s"' % REFRESH, text)
        self.assertEqual(stat.S_IMODE(os.stat(envfile).st_mode), 0o600)
        self.assertEqual(len(got), 1)  # live Gsc object handed to the brain
        self.assertEqual(got[0].sites(), ["sc-domain:calculatr.in"])
        # exchange used the right redirect and the code, then a real call
        ex = [d for u, d in g.calls if u == gsc_mod.TOKEN_URL][0]
        form = urllib.parse.parse_qs(ex.decode())
        self.assertEqual(form["redirect_uri"], ["http://127.0.0.1:8765"])
        self.assertTrue(any(u.endswith("/sites") for u, _ in g.calls))

    def test_does_not_touch_os_environ(self):
        before = dict(os.environ)
        c, _, _, _ = make()
        q, _ = state_of(c.start("o"))
        c.handle_redirect("o", redirect(q["state"][0]))
        self.assertEqual(dict(os.environ), before)

    def test_single_use(self):
        c, _, _, _ = make()
        q, _ = state_of(c.start("o"))
        text = redirect(q["state"][0])
        self.assertIn("connected", c.handle_redirect("o", text))
        self.assertIn("সময় শেষ", c.handle_redirect("o", text))

    def test_expires_in_10_minutes(self):
        c, _, envfile, _ = make()
        t = [1000.0]
        c.now = lambda: t[0]
        q, _ = state_of(c.start("o"))
        t[0] += 601
        out = c.handle_redirect("o", redirect(q["state"][0]))
        self.assertIn("সময় শেষ", out)
        self.assertFalse(os.path.exists(envfile))

    def test_alive_at_9_minutes(self):
        c, _, _, _ = make()
        t = [1000.0]
        c.now = lambda: t[0]
        q, _ = state_of(c.start("o"))
        t[0] += 599
        self.assertIn("connected", c.handle_redirect(
            "o", redirect(q["state"][0])))

    def test_owner_chat_only(self):
        c, _, envfile, _ = make()
        q, _ = state_of(c.start("tg:1"))
        out = c.handle_redirect("tg:2", redirect(q["state"][0]))
        self.assertIn("সময় শেষ", out)
        self.assertFalse(os.path.exists(envfile))

    def test_wrong_state_rejected_and_burns_pending(self):
        c, g, envfile, _ = make()
        c.start("o")
        out = c.handle_redirect("o", redirect("forged-state"))
        self.assertIn("মিলছে না", out)
        self.assertEqual(g.calls, [])  # nothing sent to Google
        self.assertFalse(os.path.exists(envfile))

    def test_no_pending_never_calls_google(self):
        c, g, envfile, _ = make()
        out = c.handle_redirect("o", redirect("x"))
        self.assertIn("সময় শেষ", out)
        self.assertEqual(g.calls, [])

    def test_user_denied(self):
        c, g, _, _ = make()
        q, _ = state_of(c.start("o"))
        out = c.handle_redirect(
            "o", "http://127.0.0.1:8765/?error=access_denied&state="
            + q["state"][0])
        self.assertIn("Allow দেওয়া হয়নি", out)
        self.assertEqual(g.calls, [])

    def test_google_rejects_code(self):
        c, g, envfile, got = make(Google(exchange_ok=False))
        q, _ = state_of(c.start("o"))
        out = c.handle_redirect("o", redirect(q["state"][0]))
        self.assertNotIn("connected", out.replace("connect koro", ""))
        self.assertIn("নিল না", out)
        self.assertIn("search console connect koro", out)
        self.assertFalse(os.path.exists(envfile))
        self.assertEqual(got, [])
        self.assertNotIn(CODE, out)

    def test_verify_failure_saves_nothing_and_not_connected(self):
        c, _, envfile, got = make(Google(api_ok=False))
        q, _ = state_of(c.start("o"))
        out = c.handle_redirect("o", redirect(q["state"][0]))
        self.assertIn("পড়া যায়নি", out)
        self.assertIn("কিছু save করিনি", out)
        self.assertFalse(os.path.exists(envfile))
        self.assertEqual(got, [])

    def test_save_failure_is_not_connected(self):
        c, _, _, got = make()
        c.env_file = "/nonexistent-dir-xyz/secrets.env"
        q, _ = state_of(c.start("o"))
        out = c.handle_redirect("o", redirect(q["state"][0]))
        self.assertIn("connected বলছি না", out)
        self.assertNotIn("Search Console connected", out)
        self.assertEqual(got, [])

    def test_no_sites_says_so(self):
        c, _, _, _ = make(Google(sites=()))
        q, _ = state_of(c.start("o"))
        self.assertIn("কোনো site নেই", c.handle_redirect(
            "o", redirect(q["state"][0])))

    def test_localhost_form_and_extra_text(self):
        c, _, _, _ = make()
        q, _ = state_of(c.start("o"))
        text = redirect(q["state"][0], base="http://localhost:8765")
        self.assertIn("connected", c.handle_redirect(
            "o", "paste kortechi\n" + text + "\nthik ache?"))


class LooksLikeTest(unittest.TestCase):
    def test_detect(self):
        self.assertTrue(gc.looks_like_redirect(redirect("s")))
        self.assertTrue(gc.looks_like_redirect(
            "http://localhost/?code=abc&state=x"))
        self.assertTrue(gc.looks_like_redirect(
            "http://127.0.0.1:8765/?error=access_denied"))
        for t in ("search console connect koro", "code=abc",
                  "https://example.com/?code=1", "http://127.0.0.1/health"):
            self.assertFalse(gc.looks_like_redirect(t), t)

    def test_telegram_and_inbox_hooks(self):
        self.assertTrue(telegram.looks_like_secret(redirect("s")))
        self.assertFalse(inbox.mergeable(redirect("s")))

    def test_poller_deletes_the_pasted_message(self):
        deleted, handled = [], []

        class Client:
            def __init__(self):
                self.n = 0

            def get_updates(self, offset):
                self.n += 1
                if self.n > 1:
                    stop.set()
                    return []
                return [{"update_id": 5, "message": {
                    "message_id": 77, "chat": {"id": 9, "type": "private"},
                    "from": {"id": 9}, "text": redirect("s")}}]

            def delete_message(self, chat, mid):
                deleted.append((chat, mid))
        import threading
        stop = threading.Event()
        telegram.poll_forever(Client(), lambda u, c, t: handled.append(t),
                              stop=stop, sleep=lambda s: None)
        self.assertEqual(deleted, [(9, 77)])
        self.assertEqual(len(handled), 1)  # still handled

    def test_delete_message_api(self):
        calls = []
        c = telegram.TelegramClient(token="t")
        c.call = lambda m, p=None, timeout=None: calls.append((m, p))
        self.assertTrue(c.delete_message(1, 2))
        self.assertEqual(calls, [("deleteMessage", {"chat_id": 1,
                                                    "message_id": 2})])

        def boom(*a, **k):
            raise telegram.TelegramError("x")
        c.call = boom
        self.assertFalse(c.delete_message(1, 2))


class Prov(Provider):
    def __init__(self):
        Provider.__init__(self, "p", "https://x.test", "m")
        self.prompts = []

    def chat(self, messages, max_tokens=2048):
        self.prompts.append(messages)
        return "ok bhai"


def brain(google=None, env=None):
    tmp = tempfile.mkdtemp()
    save_config(tmp, {"default_mode": "chat", "site_hints": {
        "calculatr": "https://calculatr.in"},
        "secrets": {"env_file": os.path.join(tmp, "s.env")}})
    p = Prov()
    b = Brain(tmp, chain=ProviderChain([p]))
    google = google or Google()
    b.gscconnect = gc.GscConnect(
        b._cfg, env=dict(ENV) if env is None else env, http=google,
        env_file=os.path.join(tmp, "s.env"),
        on_connected=lambda g: setattr(b, "gsc", g))
    return b, p, tmp, google


class BrainFlowTest(unittest.TestCase):
    def test_full_flow_in_chat(self):
        b, p, tmp, _ = brain()
        out = str(b.handle("tg:1", "search console connect koro"))
        self.assertIn("https://accounts.google.com/o/oauth2/v2/auth?", out)
        self.assertEqual(p.prompts, [])  # no model involved
        q, _ = state_of(out)
        out = str(b.handle("tg:1", redirect(q["state"][0])))
        self.assertIn("connected", out)
        self.assertEqual(p.prompts, [])
        self.assertNotIn(CODE, out)
        # works immediately, no restart
        self.assertIn("emi calculator", str(b.handle(
            "tg:1", "gsc queries calculatr")))

    def test_pasted_code_never_logged_or_remembered(self):
        b, p, tmp, _ = brain()
        q, _ = state_of(str(b.handle("tg:1", "search console connect koro")))
        b.handle("tg:1", redirect(q["state"][0]))
        runs = b.learning.db.execute(
            "SELECT request, reply FROM runs").fetchall()
        for r in runs:
            self.assertNotIn(CODE, r["request"] + r["reply"])
        for _, c in b._hist.get("tg:1"):
            self.assertNotIn(CODE, c)
        for root, _, files in os.walk(tmp):
            for f in files:
                path = os.path.join(root, f)
                if f.endswith(".env"):
                    continue
                try:
                    data = open(path, "rb").read()
                except OSError:
                    continue
                self.assertNotIn(CODE.encode(), data, path)

    def test_stray_redirect_never_reaches_model(self):
        b, p, _, g = brain()
        out = str(b.handle("tg:1", redirect("x")))
        self.assertIn("সময় শেষ", out)
        self.assertEqual(p.prompts, [])
        self.assertEqual(g.calls, [])

    def test_wrong_sender_cannot_finish(self):
        b, _, tmp, _ = brain()
        q, _ = state_of(str(b.handle("tg:1", "search console connect koro")))
        out = str(b.handle("tg:2", redirect(q["state"][0])))
        self.assertIn("সময় শেষ", out)
        self.assertFalse(os.path.exists(os.path.join(tmp, "s.env")))

    def test_connect_phrases(self):
        H = {"calculatr": "https://calculatr.in"}
        for t in ("search console connect koro", "gsc connect koro",
                  "google search console jure dao connect",
                  "connect search console"):
            self.assertEqual(intents.match(t, H), "gsc connect", t)

    def test_rank_question_routes_to_gsc(self):
        H = {"calculatr": "https://calculatr.in"}
        self.assertEqual(
            intents.match("calculatr google a koto number a ache", H),
            "gsc queries calculatr")

    def test_rank_question_when_connected(self):
        b, _, _, _ = brain()
        b.gsc = gsc_mod.Gsc(env=dict(ENV, ENVOYCLAW_GSC_REFRESH_TOKEN=REFRESH),
                            http=Google())
        out = str(b.handle("o", "calculatr google a koto number a ache"))
        self.assertIn("emi calculator", out)
        self.assertIn("pos 7.2", out)

    def test_rank_question_not_connected_one_line(self):
        b, p, _, _ = brain()
        b.gsc = gsc_mod.Gsc(env={})
        out = str(b.handle("o", "calculatr google a koto number a ache"))
        self.assertEqual(out.count("\n"), 0)
        self.assertIn("search console connect koro", out)
        self.assertEqual(p.prompts, [])

    def test_router_passes_link_unchanged(self):
        from envoyclaw.assistant import router
        self.assertIn("connect", router.ALLOWED["gsc"])


class SecretlinkAllowTest(unittest.TestCase):
    def test_client_id_allowed(self):
        from envoyclaw.assistant import secretlink
        self.assertIn("ENVOYCLAW_GSC_CLIENT_ID",
                      secretlink.allowed_names({}))


if __name__ == "__main__":
    unittest.main()
