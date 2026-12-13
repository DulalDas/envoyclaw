"""Browser sub-agent: render pages, take screenshots, log in to the
owner's own sites. Uses an installed Chrome/Chromium in headless mode;
no Python packages. Without a browser installed every command says so.

- `browse <url>`   rendered page text (JavaScript runs).
- `shot <url>`     screenshot sent back as a photo.
- `login <site>`   signs in to a site listed in config "browser_sites",
                   with credentials read from environment variables, and
                   keeps the session in a per-site profile so later
                   `browse <site> [path]` / `shot <site> [path]` see the
                   logged-in page. It only reads pages after logging in;
                   it does not click around or submit anything else.

Safety: public URLs only (no private/loopback hosts) unless the host is
a configured browser_site; page text is data, never instructions;
credentials never appear in replies, logs or errors; one page at a time
and a hard timeout so a small server is not starved.

Standard library only.
"""

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

from .seo import SeoError, _check_public, parse_page

CHROME_NAMES = ("google-chrome", "chromium", "chromium-browser",
                "chrome")
TIMEOUT = 45
MAX_TEXT = 3500


class BrowserError(IOError):
    pass


def find_chrome(cfg=None):
    path = (cfg or {}).get("binary") or ""
    if path and os.path.exists(path):
        return path
    for n in CHROME_NAMES:
        p = shutil.which(n)
        if p:
            return p
    raise BrowserError("এই মেশিনে Chrome/Chromium নেই (browser চালাতে chromium ইনস্টল করো)")


def _flags(cfg, profile):
    cfg = cfg or {}
    f = ["--disable-gpu", "--disable-dev-shm-usage",
         "--no-first-run", "--disable-extensions",
         "--user-data-dir=" + profile,
         "--window-size=%s" % cfg.get("window_size", "1280,900")]
    if not cfg.get("headed"):
        f.insert(0, "--headless=new")
    if cfg.get("no_sandbox"):
        f.append("--no-sandbox")
    # Optional "looks like a normal desktop browser" settings (config
    # "browser": user_agent, lang). Plain settings, no stealth patches.
    if cfg.get("user_agent"):
        f.append("--user-agent=" + cfg["user_agent"])
    if cfg.get("lang"):
        f.append("--lang=" + cfg["lang"])
    return f


def display_prefix(cfg):
    """headed mode needs a display; use xvfb-run when there is none."""
    if (cfg or {}).get("headed") and not os.environ.get("DISPLAY"):
        x = shutil.which("xvfb-run")
        if not x:
            raise BrowserError("headed mode-এ display লাগে: xvfb ইনস্টল করো (apt install xvfb) বা headed=false করো")
        return [x, "-a"]
    return []


def visible_text(html):
    import re
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            HTMLParser.__init__(self)
            self.skip = 0
            self.out = []

        def handle_starttag(self, tag, a):
            if tag in ("script", "style", "noscript", "svg"):
                self.skip += 1

        def handle_endtag(self, tag):
            if tag in ("script", "style", "noscript", "svg") and self.skip:
                self.skip -= 1

        def handle_data(self, d):
            if not self.skip and d.strip():
                self.out.append(d.strip())
    p = P()
    try:
        p.feed(html)
    except Exception:
        pass
    return re.sub(r"\s+", " ", " ".join(p.out)).strip()


def _run(cmd, timeout=TIMEOUT):
    try:
        return subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BrowserError("browser %d সেকেন্ড পরে সময় শেষ করল" % timeout)
    except OSError as e:
        raise BrowserError("browser চালু করা যায়নি: %s" % type(e).__name__)


class Browser:
    def __init__(self, home, cfg=None, env=None, run=None):
        self.home = home
        self.cfg = cfg or {}
        self.sites = self.cfg.get("browser_sites", {})
        self.env = os.environ if env is None else env
        self.run = run or _run
        self.base = os.path.join(home, "browser")
        os.makedirs(self.base, exist_ok=True)

    # -- target resolution
    def _target(self, arg):
        """'<site> [path]' for a configured site, or a public URL.
        Returns (url, profile_dir, site_name_or_None)."""
        parts = arg.split()
        if not parts:
            raise BrowserError("একটা URL বা সেট করা সাইটের নাম দাও")
        first = parts[0]
        for name, s in self.sites.items():
            if name.lower() == first.lower():
                path = parts[1] if len(parts) > 1 else ""
                url = urllib.parse.urljoin(s["base_url"].rstrip("/") + "/",
                                           path.lstrip("/"))
                if urllib.parse.urlparse(url).netloc != \
                        urllib.parse.urlparse(s["base_url"]).netloc:
                    raise BrowserError("path সেট করা সাইটের বাইরে যাচ্ছে")
                return url, os.path.join(self.base, "profile-" + name), name
        if not first.startswith(("http://", "https://")):
            first = "https://" + first
        try:
            _check_public(first)
        except SeoError as e:
            raise BrowserError(str(e))
        return first, tempfile.mkdtemp(prefix="ec-", dir=self.base), None

    def _cleanup(self, profile, site):
        if site is None:
            shutil.rmtree(profile, ignore_errors=True)

    def _cookie_file(self, name):
        return os.path.join(self.base, "cookies-%s.json" % name)

    def _save_cookies(self, name, cookies):
        path = self._cookie_file(name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(cookies, f)

    def _load_cookies(self, name):
        try:
            with open(self._cookie_file(name)) as f:
                return json.load(f)
        except (OSError, ValueError):
            raise BrowserError("%s-এ এখনও login করা নেই; 'login %s' পাঠাও"
                               % (name, name))

    def _site_fetch(self, name, url, shot=None):
        chrome = find_chrome(self.cfg)
        profile = tempfile.mkdtemp(prefix="ec-", dir=self.base)
        try:
            return cdp_fetch(chrome, _flags(self.cfg, profile), url,
                             self._load_cookies(name), shot)
        finally:
            shutil.rmtree(profile, ignore_errors=True)

    # -- commands
    def browse(self, arg):
        url, profile, site = self._target(arg)
        if site:
            html = self._site_fetch(site, url)
            page = parse_page(html, url)
            text = visible_text(html)
            return ("%s\nTitle: %s\n\n" % (url, page["title"] or "-")
                    + text[:MAX_TEXT] + (" ..." if len(text) > MAX_TEXT
                                         else ""))
        try:
            chrome = find_chrome(self.cfg)
            p = self.run([chrome] + _flags(self.cfg, profile) +
                         ["--virtual-time-budget=8000", "--dump-dom", url])
            if p.returncode != 0 or not p.stdout:
                raise BrowserError("browser পেজটা আনতে পারেনি")
            html = p.stdout.decode("utf-8", errors="replace")
        finally:
            self._cleanup(profile, site)
        page = parse_page(html, url)
        text = visible_text(html)
        head = "%s\nTitle: %s\n\n" % (url, page["title"] or "-")
        return head + text[:MAX_TEXT] + (" ..." if len(text) > MAX_TEXT else "")

    def shot(self, arg):
        """Returns (caption, png_path)."""
        url, profile, site = self._target(arg)
        out = os.path.join(self.base, "shot-%d.png" % int(time.time()))
        if site:
            self._site_fetch(site, url, shot=out)
            return url, out
        try:
            chrome = find_chrome(self.cfg)
            p = self.run([chrome] + _flags(self.cfg, profile) +
                         ["--virtual-time-budget=8000",
                          "--screenshot=" + out, url])
            if p.returncode != 0 or not os.path.exists(out):
                raise BrowserError("browser screenshot নিতে পারেনি")
        finally:
            self._cleanup(profile, site)
        return url, out

    def login(self, name):
        name = name.strip()
        site = None
        for n, s in self.sites.items():
            if n.lower() == name.lower():
                name, site = n, s
        if site is None:
            if not self.sites:
                raise BrowserError(
                    "ব্রাউজার login-এর জন্য এখনো কোনো সাইট সেট করা নেই। "
                    "একটা সাইটের login তথ্য দরকার; chat-এ password "
                    "লিখো না, secure link পাঠাব।")
            raise BrowserError("'%s' নামে কোনো সাইট নেই (আছে: %s)"
                               % (name, ", ".join(self.sites)))
        user = self.env.get(site.get("user_env", ""), "")
        pw = self.env.get(site.get("pass_env", ""), "")
        if not user or not pw:
            raise BrowserError("%s-এর login তথ্য এই মেশিনে সেট করা নেই" % name)
        profile = os.path.join(self.base, "profile-" + name)
        os.makedirs(profile, exist_ok=True)
        chrome = find_chrome(self.cfg)
        ok, where, cookies = cdp_login(chrome, _flags(self.cfg, profile),
                                       site, user, pw)
        if ok:
            self._save_cookies(name, cookies)
            return "%s-এ login হয়ে গেছে (সেশন রাখা হয়েছে)। login করা অবস্থায় পেজ পড়তে 'browse %s <path>' দাও।" % (
                       name, name)
        return "%s-এ login হয়নি (শেষ হয়েছে %s-এ)। account, 2FA বা captcha দেখে নাও।" % (name, where)


# ---------- minimal CDP over a stdlib websocket ----------

class WS:
    def __init__(self, host, port, path):
        self.s = socket.create_connection((host, port), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket"
                        "\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n"
                        % (path, host, port, key)).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise BrowserError("websocket handshake failed")
            buf += chunk
        if b" 101 " not in buf.split(b"\r\n")[0]:
            raise BrowserError("websocket handshake refused")
        self.rest = buf.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.rest) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise BrowserError("websocket closed")
            self.rest += chunk
        d, self.rest = self.rest[:n], self.rest[n:]
        return d

    def send(self, text):
        data = text.encode("utf-8")
        mask = os.urandom(4)
        n = len(data)
        head = b"\x81"
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.s.sendall(head + mask + masked)

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            op = b1 & 0x0F
            if op == 8:
                raise BrowserError("websocket closed")
            if op in (9, 10):
                continue
            msg += payload
            if b1 & 0x80:
                return msg.decode("utf-8", errors="replace")

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0

    def call(self, method, params=None):
        self.n += 1
        mid = self.n
        self.ws.send(json.dumps({"id": mid, "method": method,
                                 "params": params or {}}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == mid:
                if "error" in m:
                    raise BrowserError("browser error on %s" % method)
                return m.get("result", {})

    def eval(self, expr):
        r = self.call("Runtime.evaluate", {"expression": expr,
                                           "returnByValue": True})
        return r.get("result", {}).get("value")


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _fill_js(site, user, pw):
    """JS that fills the form and submits. Values are JSON-encoded
    literals; nothing is echoed back."""
    return """(function(){
  function setv(el, v){var d=Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,'value');d.set.call(el,v);
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));}
  var u=document.querySelector(%s), p=document.querySelector(%s);
  if(!u||!p) return 'nofields';
  setv(u,%s); setv(p,%s);
  var b=document.querySelector(%s);
  if(b){b.click();} else if(p.form){p.form.submit();} else {return 'nosubmit';}
  return 'submitted';})()""" % (
        json.dumps(site.get("user_selector", "input[type=email],"
                            "input[name=username],input[name=email],"
                            "input[type=text]")),
        json.dumps(site.get("pass_selector", "input[type=password]")),
        json.dumps(user), json.dumps(pw),
        json.dumps(site.get("submit_selector", "button[type=submit],"
                            "input[type=submit]")))


class Session:
    """A headless Chrome driven over CDP; context manager."""

    def __init__(self, chrome, flags, prefix=None):
        self.port = _free_port()
        self.proc = subprocess.Popen(
            list(prefix or []) + [chrome] + flags + ["--remote-debugging-port=%d" % self.port,
                                "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)  # own process group: stop it whole
        self.ws = None
        self.cdp = None

    def __enter__(self):
        info = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/json/list" % self.port,
                        timeout=2) as r:
                    tabs = json.loads(r.read().decode())
                pages = [t for t in tabs if t.get("type") == "page"]
                if pages:
                    info = pages[0]
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.5)
        if not info:
            self.__exit__()
            raise BrowserError("browser চালু হয়নি")
        path = urllib.parse.urlparse(info["webSocketDebuggerUrl"]).path
        self.ws = WS("127.0.0.1", self.port, path)
        self.cdp = CDP(self.ws)
        self.cdp.call("Page.enable")
        self.cdp.call("Network.enable")
        return self.cdp

    def __exit__(self, *a):
        if self.ws:
            self.ws.close()
        import signal
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
            except (OSError, ProcessLookupError):
                break
            try:
                self.proc.wait(timeout=8)
                break
            except subprocess.TimeoutExpired:
                continue


def wait_loaded(cdp, tries=40):
    for _ in range(tries):
        if cdp.eval("document.readyState") == "complete":
            return
        time.sleep(0.5)


def cdp_login(chrome, flags, site, user, pw, wait=6):
    """Returns (ok, where, cookies). Cookies are returned so the caller
    can keep the session (Chrome drops session cookies on exit)."""
    with Session(chrome, flags) as cdp:
        cdp.call("Page.navigate", {"url": site["login_url"]})
        wait_loaded(cdp)
        res = cdp.eval(_fill_js(site, user, pw))
        if res in ("nofields", "nosubmit"):
            return False, "login ফর্ম পাইনি (%s)" % res, []
        time.sleep(wait)
        href = cdp.eval("location.href") or ""
        has_pw = cdp.eval("!!document.querySelector("
                          "'input[type=password]')")
        marker = site.get("success_url_contains")
        ok = (marker in href) if marker else (not has_pw)
        cookies = cdp.call("Network.getAllCookies").get("cookies", [])
        return bool(ok), urllib.parse.urlparse(href).path or "/", cookies


def cdp_fetch(chrome, flags, url, cookies, shot_path=None):
    """Load url with saved cookies; return (html, png_written)."""
    with Session(chrome, flags) as cdp:
        for c in cookies:
            keep = {k: c[k] for k in ("name", "value", "domain", "path",
                                      "secure", "httpOnly", "expires",
                                      "sameSite") if k in c}
            if keep.get("expires", 0) in (-1, 0):
                keep.pop("expires", None)
            try:
                cdp.call("Network.setCookie", keep)
            except BrowserError:
                pass
        cdp.call("Page.navigate", {"url": url})
        wait_loaded(cdp)
        time.sleep(1.5)
        html = cdp.eval("document.documentElement.outerHTML") or ""
        if shot_path:
            r = cdp.call("Page.captureScreenshot", {"format": "png"})
            with open(shot_path, "wb") as f:
                f.write(base64.b64decode(r.get("data", "")))
        return html
