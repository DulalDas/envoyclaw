"""Connect Google Search Console from the chat, no server shell needed.

The normal path (a Google "Web application" OAuth client) never asks him
to paste anything:

1. Owner says "search console connect koro" -> start() makes a random
   state (10 minutes, single use, kept only as sha256, tied to his chat)
   and replies with a Google consent URL whose redirect_uri is the HTTPS
   callback behind the secrets listener
   (https://loadbro.net/envoyclaw-secret/gsc/callback by default).
2. He opens it on his phone and taps Allow. Google redirects to that
   HTTPS address, which nginx passes to the 127.0.0.1:8766 listener.
3. handle_callback() takes the state once, exchanges the code for a
   refresh token, checks it with a real Search Console call, writes it to
   the 600 secrets file (same mechanism as the secrets link), shows a
   small Bengali success or failure page and messages him in Telegram
   ("Search Console connected, N sites").

With a "Desktop app" client there is no HTTPS redirect, so the old paste
path stays as a fallback: Google sends him to a loopback address that
does not load, and he pastes that address into the chat.

The code and the token are never logged, echoed or put in a page or a
reply. Pages are sent with no-store and no-referrer headers.

Needs ENVOYCLAW_GSC_CLIENT_ID and ENVOYCLAW_GSC_CLIENT_SECRET in the
environment. Standard library only.
"""

import hashlib
import hmac
import os
import re
import secrets
import time
import urllib.parse

from . import gsc as gsc_mod
from . import secretlink

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_REDIRECT = "http://127.0.0.1:8765"
DEFAULT_CALLBACK = "https://loadbro.net/envoyclaw-secret/gsc/callback"
TTL = 600
TOKEN_VAR = "ENVOYCLAW_GSC_REFRESH_TOKEN"
WEB = "web"
DESKTOP = "desktop"

_REDIRECT_RE = re.compile(
    r"(?i)https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?[^\s]*")


def looks_like_redirect(text, redirect=DEFAULT_REDIRECT):
    """True for a pasted failed-redirect address that carries an OAuth
    code or error. Such a message must never reach a model or a log."""
    t = text or ""
    if "code=" not in t and "error=" not in t:
        return False
    if _REDIRECT_RE.search(t):
        return True
    base = (redirect or "").split("?")[0].rstrip("/")
    return bool(base) and base.lower() in t.lower()


def _params(text, redirect):
    m = _REDIRECT_RE.search(text)
    url = m.group(0) if m else None
    if url is None:
        base = (redirect or "").split("?")[0].rstrip("/")
        i = text.lower().find(base.lower())
        url = text[i:].split()[0] if i >= 0 else text
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return {k: v[0] for k, v in q.items() if v}


def _page(msg):
    return secretlink._page(msg)


class GscConnect:
    def __init__(self, cfg=None, env=None, http=None, now=None,
                 env_file=None, on_connected=None, notify=None):
        cfg = cfg or {}
        g = cfg.get("gsc") or {}
        s = cfg.get("secrets") or {}
        self.env = os.environ if env is None else env
        self.http = http or gsc_mod._http
        self.now = now or time.time
        self.redirect = g.get("redirect_uri") or DEFAULT_REDIRECT
        self.callback = (g.get("callback_url") or DEFAULT_CALLBACK).strip()
        self.client_type = (g.get("client_type") or WEB).strip().lower()
        if self.client_type not in (WEB, DESKTOP):
            self.client_type = WEB
        self.env_file = env_file or s.get("env_file") or \
            secretlink.DEFAULT_ENV_FILE
        self.on_connected = on_connected
        self.notify = notify
        self._pending = {}    # sha256(state) -> {sender, expires}
        self._by_sender = {}  # sender -> sha256(state)

    def looks_like_redirect(self, text):
        return looks_like_redirect(text, self.redirect)

    def _redirect_uri(self):
        return self.redirect if self.client_type == DESKTOP else self.callback

    # -- step 1 ---------------------------------------------------------
    def start(self, sender):
        cid = self.env.get("ENVOYCLAW_GSC_CLIENT_ID")
        if not cid or not self.env.get("ENVOYCLAW_GSC_CLIENT_SECRET"):
            return ("Search Console connect করতে Google OAuth client id আর "
                    "secret লাগবে, সেগুলো এখনও সেট করা নেই। আগে বলো: "
                    "'secret ENVOYCLAW_GSC_CLIENT_ID' আর "
                    "'secret ENVOYCLAW_GSC_CLIENT_SECRET', তারপর সার্ভিস "
                    "restart হলে আবার বলো।")
        self._sweep()
        state = secrets.token_urlsafe(24)
        key = self._h(state)
        self._pending[key] = {"sender": sender,
                              "expires": self.now() + TTL}
        self._by_sender[sender] = key
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": self._redirect_uri(),
            "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state})
        if self.client_type == DESKTOP:
            return ("ফোনে এই লিংক খোলো, Google-এ sign in করে Allow দাও (১০ "
                    "মিনিটের মধ্যে):\n%s\n\nতারপর যে পেজ খুলবে না (এটা ঠিক "
                    "আছে), ওই পেজের পুরো address copy করে এখানে paste করো।"
                    % url)
        return ("ফোনে এই লিংক খোলো, Google-এ sign in করে Allow দাও (১০ মিনিটের "
                "মধ্যে):\n%s\n\nAllow দেওয়ার পর নিজেই connect হয়ে যাবে, আমি "
                "এখানে জানিয়ে দেব। কিছু paste করার দরকার নেই।" % url)

    # -- step 2: Google redirects to the HTTPS callback -----------------
    def handle_callback(self, query):
        """(ok, html) for the HTTPS callback. Nothing secret in the page."""
        def one(name):
            v = (query or {}).get(name)
            if isinstance(v, (list, tuple)):
                return v[0] if v else ""
            return v or ""

        if one("error"):
            return False, _page("Allow দেওয়া হয়নি। আবার বলো: "
                                "'search console connect koro'।")
        rec = self._take(one("state"))
        if rec is None:
            return False, _page("এই লিংক পুরনো বা একবার ব্যবহার হয়ে গেছে। "
                                "আবার বলো: 'search console connect koro'।")
        code = one("code")
        if not code:
            return False, _page("Google থেকে code আসেনি। আবার বলো: "
                                "'search console connect koro'।")
        ok, msg = self._finish(code)
        try:
            if self.notify is not None:
                self.notify(msg)
        except Exception:
            pass
        return ok, _page(msg)

    # -- step 2, desktop fallback: he pastes the loopback address --------
    def handle_redirect(self, sender, text):
        """Reply (Bengali, no secrets) for a pasted redirect address."""
        if self.client_type != DESKTOP:
            return ("এই address paste করার দরকার নেই। ফোনে Allow দেওয়ার পর "
                    "নিজেই connect হয়ে যাবে, আমি এখানে জানাব।")
        p = _params(text or "", self.redirect)
        if p.get("error"):
            return ("Google-এ Allow দেওয়া হয়নি। আবার চেষ্টা করতে বলো: "
                    "'search console connect koro'।")
        rec = self._take(p.get("state", ""))
        if rec is None or rec.get("sender") != sender:
            return ("এই address মিলছে না বা সময় শেষ। আবার বলো: "
                    "'search console connect koro'।")
        code = p.get("code", "")
        if not code:
            return "address-এ code পাইনি। পুরো address paste করো, আবার বলো।"
        ok, msg = self._finish(code)
        return msg

    # -- shared ---------------------------------------------------------
    def _h(self, state):
        return hashlib.sha256(
            (state or "").encode("utf-8")).hexdigest()

    def _sweep(self):
        t = self.now()
        for k in [k for k, v in self._pending.items()
                  if v["expires"] <= t]:
            sender = self._pending.pop(k).get("sender")
            if sender and self._by_sender.get(sender) == k:
                del self._by_sender[sender]

    def _take(self, state):
        """Pop the pending entry for this state (single use), comparing in
        constant time against every live entry."""
        h = self._h(state)
        hit = None
        for k in list(self._pending):
            if hmac.compare_digest(k, h):
                hit = k
        if hit is None:
            return None
        rec = self._pending.pop(hit)
        if rec.get("expires", 0) <= self.now():
            return None
        if self._by_sender.get(rec.get("sender")) == hit:
            del self._by_sender[rec["sender"]]
        return rec

    def _finish(self, code):
        """Exchange, verify with a real call, then save. (ok, bengali)."""
        retry = " আবার বলো: 'search console connect koro'।"
        try:
            refresh = self._exchange(code)
        except gsc_mod.GscError:
            return False, "Google code-টা নিল না (একবারই চলে, সময়ও কম)।" + retry
        env = {"ENVOYCLAW_GSC_CLIENT_ID": self.env["ENVOYCLAW_GSC_CLIENT_ID"],
               "ENVOYCLAW_GSC_CLIENT_SECRET":
                   self.env["ENVOYCLAW_GSC_CLIENT_SECRET"],
               TOKEN_VAR: refresh}
        g = gsc_mod.Gsc(env=env, http=self.http)
        try:
            sites = g.sites()  # a real call with the new token
        except gsc_mod.GscError:
            return False, ("Google থেকে token পেয়েছি, কিন্তু Search Console "
                           "পড়া যায়নি। কিছু save করিনি।" + retry)
        try:
            secretlink.write_env_value(self.env_file, TOKEN_VAR, refresh)
        except secretlink.SecretError:
            return False, ("Search Console কাজ করছে, কিন্তু token সার্ভারে "
                           "save করা যায়নি (ফাইল লেখা যাচ্ছে না)। সেটআপ ঠিক "
                           "করতে হবে, connected বলছি না।")
        if self.on_connected:
            self.on_connected(g)
        if not sites:
            return True, ("Search Console connected, কিন্তু এই Google "
                          "account-এ কোনো site নেই।")
        return True, "Search Console connected, %d sites." % len(sites)

    def _exchange(self, code):
        body = urllib.parse.urlencode({
            "code": code,
            "client_id": self.env["ENVOYCLAW_GSC_CLIENT_ID"],
            "client_secret": self.env["ENVOYCLAW_GSC_CLIENT_SECRET"],
            "redirect_uri": self._redirect_uri(),
            "grant_type": "authorization_code"}).encode()
        data = self.http(gsc_mod.TOKEN_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded"})
        tok = data.get("refresh_token") if isinstance(data, dict) else None
        if not tok:
            raise gsc_mod.GscError("no refresh token")
        return tok
