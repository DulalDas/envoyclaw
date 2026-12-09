"""One-time HTTPS link so the owner can hand the assistant a secret
(an API key or token) without typing it into a chat.

Flow: the owner asks in Telegram -> `secret <VAR>` makes a random
single-use token (15 minutes) and replies with an HTTPS link -> he opens
it on his phone, pastes the value into a form -> the listener writes it
to a dedicated 600 secrets file that the systemd unit loads
(EnvironmentFile) and tells him in chat. The value is never put in
os.environ, never logged, never echoed, never sent through chat.

The listener only binds 127.0.0.1. A reverse proxy in front of it adds
HTTPS (see docs/secrets-link.md). Links are only issued when
secrets.base_url in the config is https.

Standard library only.
"""

import hashlib
import hmac
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TTL = 900
MAX_BODY = 8192          # whole POST body
MAX_VALUE = 4096         # the secret itself
MAX_ACTIVE = 5           # open links at once
MAX_TRIES = 3            # failed writes per link
DEFAULT_ENV_FILE = "/etc/envoyclaw/secrets.env"
DEFAULT_PORT = 8766

# Variables that can be set through a link. Anything else is refused.
DEFAULT_ALLOWED = (
    "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY",
    "ENVOYCLAW_GITHUB_TOKEN", "ENVOYCLAW_GSC_CLIENT_ID",
    "ENVOYCLAW_GSC_CLIENT_SECRET",
    "ENVOYCLAW_GSC_REFRESH_TOKEN",
)
# Core variables that no config entry can ever add to the allowlist.
NEVER = frozenset((
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN_FILE", "WAHA_API_KEY",
    "WA_CLOUD_TOKEN", "ENVOYCLAW_HOME", "PATH", "HOME", "USER", "SHELL",
    "PYTHONPATH", "PYTHONHOME", "DISPLAY",
))
NEVER_PREFIX = ("LD_", "PYTHON", "BASH_", "SYSTEMD_", "DYLD_")
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")


class SecretError(Exception):
    """Raised with a message that is safe to show (never the value)."""


def allowed_names(cfg):
    extra = (cfg.get("secrets") or {}).get("extra_allowed") or []
    names = list(DEFAULT_ALLOWED) + [n for n in extra if isinstance(n, str)]
    return sorted({n for n in names if check_name(n) is None})


def check_name(name):
    """None when the name may be set by a link, else a reason."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return "bad name"
    if name in NEVER or name.startswith(NEVER_PREFIX):
        return "protected"
    return None


def check_value(value):
    if not isinstance(value, str) or not value.strip():
        raise SecretError("empty")
    if len(value) > MAX_VALUE:
        raise SecretError("too long")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise SecretError("control characters")
    return value.strip()


def _quote(value):
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')


def write_env_value(path, name, value):
    """Set NAME in the env file atomically, mode 600, then read it back.
    Raises SecretError unless the write is verified."""
    try:
        lines = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                lines = f.read().splitlines()
        prefix = name + "="
        kept = [ln for ln in lines if not ln.startswith(prefix)]
        kept.append(prefix + _quote(value))
        directory = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(prefix=".secrets-", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(kept) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.chmod(path, 0o600)
        with open(path, "r", encoding="utf-8") as f:
            back = f.read().splitlines()
        mode = os.stat(path).st_mode & 0o777
    except OSError as e:
        raise SecretError("write failed (%s)" % type(e).__name__)
    if (prefix + _quote(value)) not in back or mode != 0o600:
        raise SecretError("write not verified")


class SecretLinks:
    def __init__(self, cfg, notify=None, now=None, env_file=None):
        s = cfg.get("secrets") or {}
        self.cfg = cfg
        self.base_url = (s.get("base_url") or "").rstrip("/")
        self.env_file = env_file or s.get("env_file") or DEFAULT_ENV_FILE
        self.port = int(s.get("port") or DEFAULT_PORT)
        self.notify = notify or (lambda text: None)
        self.now = now or time.time
        self._tokens = {}  # sha256(token) -> {name, expires, tries}
        self.gsc_callback = None  # fn(query) -> (ok, html), set by the brain
        self._lock = threading.Lock()

    # -- owner side -----------------------------------------------------
    def request(self, arg):
        """Owner-facing reply (short Bengali) for `secret <VAR>`."""
        name = (arg or "").strip().split()[0].upper() if (arg or "").strip() \
            else ""
        ok = allowed_names(self.cfg)
        if not name:
            return "কোন key-এর link লাগবে? একটা নাম বলো: " + ", ".join(ok)
        if name not in ok:
            return ("%s এই link দিয়ে সেট করা যাবে না। যেগুলো যাবে: %s"
                    % (name, ", ".join(ok)))
        if not self.base_url.startswith("https://"):
            return ("link বানাতে পারছি না: HTTPS ঠিকানা সেট করা নেই "
                    "(secrets.base_url)। সার্ভারে সেটআপ লাগবে।")
        token = self.create(name)
        if token is None:
            return "অনেকগুলো link খোলা আছে। কিছুক্ষণ পরে আবার বলো।"
        return ("%s-এর জন্য একবারের link (15 মিনিট): %s/s/%s\n"
                "key টা চ্যাটে পাঠিও না, এই link-এ দাও।"
                % (name, self.base_url, token))

    def create(self, name):
        if check_name(name) is not None:
            raise SecretError("name not allowed")
        token = secrets.token_urlsafe(32)  # 256 bits
        with self._lock:
            self._sweep()
            if len(self._tokens) >= MAX_ACTIVE:
                return None
            self._tokens[self._h(token)] = {
                "name": name, "expires": self.now() + TTL, "tries": 0}
        return token

    # -- link side ------------------------------------------------------
    @staticmethod
    def _h(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _sweep(self):
        t = self.now()
        for k in [k for k, v in self._tokens.items() if v["expires"] <= t]:
            del self._tokens[k]

    def _find(self, token):
        """Constant-time lookup: compare against every live entry."""
        h = self._h(token if isinstance(token, str) else "")
        hit = None
        for k in list(self._tokens):
            if hmac.compare_digest(k, h):
                hit = k
        return hit

    def peek(self, token):
        """Variable name for a live token, else None (form display)."""
        with self._lock:
            self._sweep()
            k = self._find(token)
            return self._tokens[k]["name"] if k else None

    def consume(self, token, value):
        """Store the value. Returns the variable name. Raises SecretError
        (safe message) unless the write was verified. The token is spent
        on success; on a failed write it stays for a few retries."""
        with self._lock:
            self._sweep()
            k = self._find(token)
            if k is None:
                raise SecretError("expired")
            item = self._tokens[k]
            name = item["name"]
            try:
                value = check_value(value)
                write_env_value(self.env_file, name, value)
            except SecretError:
                item["tries"] += 1
                if item["tries"] >= MAX_TRIES:
                    del self._tokens[k]
                raise
            del self._tokens[k]
        try:
            self.notify("%s সেভ হয়েছে। সার্ভিস restart হওয়ার পর কাজ "
                        "করবে।" % name)
        except Exception:
            pass
        return name

    # -- HTTP -----------------------------------------------------------
    def make_handler(self):
        links = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):  # never log paths (tokens)
                pass

            def _send(self, code, html):
                body = html.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; "
                    "form-action 'self'")
                self.end_headers()
                self.wfile.write(body)

            def _token(self):
                path = urllib.parse.urlparse(self.path).path
                m = re.match(r"^/s/([A-Za-z0-9_\-]{20,128})$", path)
                return m.group(1) if m else None

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path.rstrip("/")
                if path.endswith("/gsc/callback") and links.gsc_callback:
                    # Google's OAuth redirect, behind nginx:
                    # https://<host>/envoyclaw-secret/gsc/callback
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query,
                        keep_blank_values=True)
                    try:
                        ok, html = links.gsc_callback(q)
                    except Exception:
                        ok, html = False, _page(
                            "হয়নি। আবার চেষ্টা করো।")
                    return self._send(200 if ok else 400, html)
                token = self._token()
                name = links.peek(token) if token else None
                if not name:
                    return self._send(404, _page("link টা নেই বা শেষ হয়ে গেছে।"))
                self._send(200, _form(name))

            def do_POST(self):
                token = self._token()
                if not token:
                    return self._send(404, _page("link টা নেই বা শেষ হয়ে গেছে।"))
                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    return self._send(411, _page("হয়নি।"))
                if length < 0 or length > MAX_BODY:
                    return self._send(413, _page("খুব বড় হয়ে গেছে। হয়নি।"))
                raw = self.rfile.read(length)
                form = urllib.parse.parse_qs(
                    raw.decode("utf-8", "replace"), keep_blank_values=True)
                value = (form.get("value") or [""])[0]
                try:
                    name = links.consume(token, value)
                except SecretError as e:
                    msg = str(e)
                    if msg == "expired":
                        return self._send(404, _page("link টা নেই বা শেষ হয়ে গেছে।"))
                    return self._send(
                        500 if msg.startswith("write") else 400,
                        _page("সেভ হয়নি (%s)। আবার চেষ্টা করো।" % msg))
                self._send(200, _page("%s সেভ হয়েছে। এই ট্যাবটা বন্ধ "
                                      "করে দাও।" % name))

        return Handler

    def serve(self, host="127.0.0.1"):
        srv = ThreadingHTTPServer((host, self.port), self.make_handler())
        srv.daemon_threads = True
        srv.serve_forever()


def _page(msg):
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width'>"
            "<title>EnvoyClaw</title></head><body style='font-family:"
            "sans-serif;padding:24px'><p>%s</p></body></html>"
            % _esc(msg))


def _form(name):
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width'>"
            "<title>EnvoyClaw</title></head><body style='font-family:"
            "sans-serif;padding:24px'><p>%s</p><form method='POST'>"
            "<input type='password' name='value' autocomplete='off' "
            "style='width:100%%;padding:10px' required>"
            "<p><button type='submit' style='padding:10px 20px'>Save"
            "</button></p></form></body></html>" % _esc(name))


def _esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("'", "&#39;"))
