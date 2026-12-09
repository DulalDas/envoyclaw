"""Connect Google Search Console from the chat, no server shell needed.

1. Owner says "search console connect koro" -> start() makes a one-time
   state value and replies with a Google consent URL (read-only scope).
2. He opens it on his phone, signs in, taps Allow. Google then redirects
   to the loopback address, which does not load (expected). He pastes
   that address into the chat.
3. handle_redirect() pulls the code out, exchanges it for a refresh
   token, checks the token with a real Search Console call, and only then
   writes it to the 600 secrets file (same mechanism as the secrets
   link). It says "connected" only after both worked.

The pasted message is never logged, never sent to a model and never
echoed. The pending state is single use, expires in 10 minutes and is
tied to the chat that asked. The code and the token never appear in any
reply.

Needs ENVOYCLAW_GSC_CLIENT_ID and ENVOYCLAW_GSC_CLIENT_SECRET in the
environment (a Google "Desktop app" OAuth client). Standard library only.
"""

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
TTL = 600
TOKEN_VAR = "ENVOYCLAW_GSC_REFRESH_TOKEN"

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


class GscConnect:
    def __init__(self, cfg=None, env=None, http=None, now=None,
                 env_file=None, on_connected=None):
        cfg = cfg or {}
        g = cfg.get("gsc") or {}
        s = cfg.get("secrets") or {}
        self.env = os.environ if env is None else env
        self.http = http or gsc_mod._http
        self.now = now or time.time
        self.redirect = g.get("redirect_uri") or DEFAULT_REDIRECT
        self.env_file = env_file or s.get("env_file") or \
            secretlink.DEFAULT_ENV_FILE
        self.on_connected = on_connected
        self._pending = {}  # sender -> (state, expires)

    def looks_like_redirect(self, text):
        return looks_like_redirect(text, self.redirect)

    # -- step 1 ---------------------------------------------------------
    def start(self, sender):
        cid = self.env.get("ENVOYCLAW_GSC_CLIENT_ID")
        if not cid or not self.env.get("ENVOYCLAW_GSC_CLIENT_SECRET"):
            return ("Search Console connect করতে Google OAuth client id আর "
                    "secret লাগবে, সেগুলো এখনও সেট করা নেই। আগে বলো: "
                    "'secret ENVOYCLAW_GSC_CLIENT_ID' আর "
                    "'secret ENVOYCLAW_GSC_CLIENT_SECRET', তারপর সার্ভিস "
                    "restart হলে আবার বলো।")
        state = secrets.token_urlsafe(24)
        self._pending[sender] = (state, self.now() + TTL)
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": cid, "redirect_uri": self.redirect,
            "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state})
        return ("ফোনে এই লিংক খোলো, Google-এ sign in করে Allow দাও (১০ মিনিটের "
                "মধ্যে):\n%s\n\nতারপর যে পেজ খুলবে না (এটা ঠিক আছে), ওই পেজের "
                "পুরো address copy করে এখানে paste করো।" % url)

    # -- step 2 ---------------------------------------------------------
    def handle_redirect(self, sender, text):
        """Reply (Bengali, no secrets) for a pasted redirect address."""
        rec = self._pending.pop(sender, None)  # single use, this chat only
        if rec is None or rec[1] < self.now():
            return ("এই লিংকের সময় শেষ বা কিছু চাওয়া হয়নি। আবার বলো: "
                    "'search console connect koro'।")
        p = _params(text or "", self.redirect)
        if p.get("error"):
            return ("Google-এ Allow দেওয়া হয়নি। আবার চেষ্টা করতে বলো: "
                    "'search console connect koro'।")
        if not hmac.compare_digest(p.get("state", ""), rec[0]):
            return ("এই address মিলছে না। শেষ যে লিংক দিয়েছি সেটা দিয়ে আবার "
                    "চেষ্টা করো, না হলে নতুন করে বলো: "
                    "'search console connect koro'।")
        code = p.get("code", "")
        if not code:
            return "address-এ code পাইনি। পুরো address paste করো, আবার বলো।"
        retry = " আবার চেষ্টা করতে বলো: 'search console connect koro'।"
        try:
            refresh = self._exchange(code)
        except gsc_mod.GscError:
            return "Google code-টা নিল না (একবারই চলে, সময়ও কম)।" + retry
        env = {"ENVOYCLAW_GSC_CLIENT_ID": self.env["ENVOYCLAW_GSC_CLIENT_ID"],
               "ENVOYCLAW_GSC_CLIENT_SECRET":
                   self.env["ENVOYCLAW_GSC_CLIENT_SECRET"],
               TOKEN_VAR: refresh}
        g = gsc_mod.Gsc(env=env, http=self.http)
        try:
            sites = g.sites()  # a real call with the new token
        except gsc_mod.GscError:
            return "Google থেকে token পেয়েছি, কিন্তু Search Console পড়া যায়নি। " \
                   "কিছু save করিনি।" + retry
        try:
            secretlink.write_env_value(self.env_file, TOKEN_VAR, refresh)
        except secretlink.SecretError:
            return ("Search Console কাজ করছে, কিন্তু token সার্ভারে save করা "
                    "যায়নি (ফাইল লেখা যাচ্ছে না)। সেটআপ ঠিক করতে হবে, "
                    "connected বলছি না।")
        if self.on_connected:
            self.on_connected(g)
        if not sites:
            return ("Connected, কিন্তু এই Google account-এ কোনো site নেই। "
                    "যে account-এ site আছে সেটা দিয়ে আবার করো।")
        return "Search Console connected। %d টা site দেখতে পাচ্ছি।" % len(sites)

    def _exchange(self, code):
        body = urllib.parse.urlencode({
            "code": code,
            "client_id": self.env["ENVOYCLAW_GSC_CLIENT_ID"],
            "client_secret": self.env["ENVOYCLAW_GSC_CLIENT_SECRET"],
            "redirect_uri": self.redirect,
            "grant_type": "authorization_code"}).encode()
        data = self.http(gsc_mod.TOKEN_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded"})
        tok = data.get("refresh_token") if isinstance(data, dict) else None
        if not tok:
            raise gsc_mod.GscError("no refresh token")
        return tok
