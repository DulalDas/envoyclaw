"""Browser flows: log in, sign up, fill a form, publish a post, set up a
profile, read a page. All driven by a per-site spec in config
"flow_sites", executed by one engine over a Page (see flowkit.py).

Config example (config.json):

  "flow_sites": {"myblog": {
      "base_url": "https://blog.example.com",
      "user_env": "MYBLOG_USER", "pass_env": "MYBLOG_PASS",
      "login_url": "https://blog.example.com/login",
      "user_selector": "#user", "pass_selector": "#pass",
      "submit_selector": "button[type=submit]",
      "success_url_contains": "/dashboard",
      "flows": {
        "post": {"type": "post", "url": "https://blog.example.com/new",
                 "fields": [
                   {"name": "title", "selector": "#title", "arg": "title"},
                   {"name": "body", "selector": "#body", "arg": "body",
                    "kind": "contenteditable"}],
                 "submit_selector": "#publish",
                 "result_selector": "a.permalink"}}}}

Rules enforced here, whatever the spec or the page says:
- credentials come only from environment variables named in the config;
  nothing is invented, and secrets never appear in replies or logs.
- values for fields come only from the config or the owner's command; a
  field without a value stops the flow.
- the page is only reached through the site's own hosts.
- signup / post / form / profile flows show the filled page to the
  owner and submit only after "yes" (spec "confirm": false opts out,
  for unattended scheduled runs the owner chose).
- forms that ask for card numbers or CVV are refused.
- a missing selector stops the flow loudly and names it.
- captchas are handed to the owner (captcha.py), never solved here.

Standard library only.
"""

import os
import re
import time
import urllib.parse

from . import captcha as captcha_mod
from .browser import BrowserError
from .flowkit import open_page

PAYMENT = re.compile(r"(?i)(card[-_ ]?number|cc[-_ ]?num|cvv|cvc|"
                     r"security[-_ ]?code|iban)")
TWO_FA = re.compile(r"(?i)(verification code|two-factor|2fa|"
                    r"authenticator app|one-time (code|password))")
YES = ("yes", "y", "ok", "okay", "haan", "ha", "go", "confirm",
       "publish", "submit")
DEFAULT_TYPES = {"signup": True, "post": True, "form": True,
                 "profile": True, "read": False}


class FlowError(IOError):
    pass


def parse_args(text):
    """'title=Hello | body=Some text' (or one key=value per line)."""
    out = {}
    for part in re.split(r"\s\|\s|\n", text or ""):
        if "=" in part:
            k, _, v = part.partition("=")
            if k.strip():
                out[k.strip().lower()] = v.strip()
    return out


class FlowRunner:
    def __init__(self, home, cfg, browser, handoff, opener=None):
        self.home = home
        self.cfg = cfg or {}
        self.sites = self.cfg.get("flow_sites", {})
        self.browser = browser
        self.handoff = handoff
        self.env = browser.env
        self.opener = opener or (lambda site: open_page(browser, site))
        self.shot_dir = browser.base

    # -- lookup
    def site(self, name):
        for n, s in self.sites.items():
            if n.lower() == name.lower():
                return n, s
        raise FlowError("'%s' নামে কোনো সাইট নেই (আছে: %s)" % (
            name, ", ".join(self.sites) or "none"))

    def describe(self):
        if not self.sites:
            return ("কোনো সাইটের flow এখনও সেট করা নেই, তাই flow চালাতে পারছি না।")
        lines = []
        for n, s in self.sites.items():
            lines.append("%s: login%s" % (n, "".join(
                ", " + f for f in s.get("flows", {}))))
        return "\n".join(lines)

    def _allowed(self, site, url):
        hosts = set([urllib.parse.urlparse(site["base_url"]).netloc])
        hosts.update(site.get("allowed_hosts", []))
        if urllib.parse.urlparse(url).netloc not in hosts:
            raise FlowError("%s সেট করা সাইটের host-এর বাইরে"
                            % url[:80])

    # -- steps
    def _goto(self, page, site, url):
        self._allowed(site, url)
        page.goto(url)

    def _captcha(self, page, site, log):
        ok, why = captcha_mod.handle(page, self.handoff, self.shot_dir,
                                     site, log)
        if not ok:
            raise FlowError("captcha: " + why)
        if "v3" in why:
            log.append(why)

    def _need(self, page, sel, what):
        if not page.wait_for(sel, 10):
            raise FlowError("%s পেজে পাইনি (selector %s); সাইটের ডিজাইন বদলে থাকতে পারে" % (what, sel))

    def login(self, page, name, site, log):
        user = self.env.get(site.get("user_env", ""), "")
        pw = self.env.get(site.get("pass_env", ""), "")
        if not user or not pw:
            raise FlowError("%s-এর login তথ্য এই মেশিনে সেট করা নেই" % name)
        url = site.get("login_url") or site["base_url"]
        self._goto(page, site, url)
        us = site.get("user_selector", "input[type=email],input[name=username],input[name=email],input[type=text],input:not([type])")
        ps = site.get("pass_selector", "input[type=password]")
        self._need(page, us, "username ঘরটা")
        self._need(page, ps, "password ঘরটা")
        page.fill(us, user)
        page.fill(ps, pw)
        self._captcha(page, site, log)
        sub = site.get("submit_selector", "button[type=submit],input[type=submit]")
        if page.click(sub) != "ok":
            raise FlowError("sign-in বাটন পাইনি (selector %s)" % sub)
        page.sleep(3)
        self._captcha(page, site, log)
        if TWO_FA.search(page.text() or "") and \
                site.get("twofa_selector"):
            code = self.handoff.ask(
                "%s একটা যাচাই কোড চাইছে। কোডটা লিখে দাও (বা 'skip' লিখো)।" % name)
            if not code or code.strip().lower() == "skip":
                raise FlowError("2FA কোড দেওয়া হয়নি")
            page.fill(site["twofa_selector"], code.strip())
            page.click(site.get("twofa_submit_selector", sub))
            page.sleep(3)
        elif TWO_FA.search(page.text() or ""):
            raise FlowError("সাইটটা 2FA কোড চাইছে, কিন্তু কোড বসানোর জায়গা সেট করা নেই")
        if not self._logged_in(page, site):
            raise FlowError("login হয়নি (শেষ হয়েছে %s-এ)" %
                            (urllib.parse.urlparse(page.url()).path or "/"))
        self.browser._save_cookies(name, page.get_cookies())
        log.append("login হয়েছে")

    def _logged_in(self, page, site):
        if site.get("success_selector"):
            return page.exists(site["success_selector"])
        marker = site.get("success_url_contains")
        if marker:
            return marker in page.url()
        return not page.exists(site.get("pass_selector",
                                        "input[type=password]"))

    def ensure_login(self, page, name, site, log):
        try:
            cookies = self.browser._load_cookies(name)
        except BrowserError:
            cookies = None
        if cookies:
            page.set_cookies(cookies)
            self._goto(page, site, site.get("check_url") or
                       site["base_url"])
            if self._logged_in(page, site) and not (
                    not site.get("success_selector") and
                    not site.get("success_url_contains") and
                    page.exists(site.get("pass_selector",
                                         "input[type=password]"))):
                log.append("আগের সেশনই ব্যবহার করলাম")
                return
        self.login(page, name, site, log)

    def _value(self, f, args):
        if f.get("arg") and args.get(f["arg"].lower()) is not None:
            return args[f["arg"].lower()]
        if "value" in f:
            return str(f["value"])
        if f.get("env"):
            v = self.env.get(f["env"], "")
            if v:
                return v
        raise FlowError("%s-এর কোনো মান নেই। সেটিংসে দাও বা কমান্ডে %s=... লিখে দাও; আমি নিজে বানিয়ে বসাই না।" % (f.get("name", f.get("selector")),
                                     f.get("arg", f.get("name", "field"))))

    def _confirm(self, page, what, fields):
        path = page.screenshot(os.path.join(
            self.shot_dir, "preview-%d.png" % int(time.time())))
        ans = self.handoff.ask(
            "%s করতে যাচ্ছি। ভরা হয়েছে: %s।\nএগোতে হলে 'yes' লিখো, অন্য কিছু লিখলে বাতিল হবে।" % (what, ", ".join(fields)),
            photo=path)
        if ans is None:
            raise FlowError("তোমার উত্তর না পাওয়ায় কিছু জমা হয়নি")
        if ans.strip().lower().rstrip("!.") not in YES:
            raise FlowError("বাতিল, কিছু জমা হয়নি")

    # -- entry
    def run(self, site_name, flow, argtext=""):
        """Returns (text, screenshot_path). Raises FlowError."""
        name, site = self.site(site_name)
        args = parse_args(argtext)
        log = []
        flow = flow.strip().lower()
        if flow == "login":
            with self.opener(name) as page:
                self.login(page, name, site, log)
                shot = page.screenshot(os.path.join(
                    self.shot_dir, "flow-%d.png" % int(time.time())))
            return ("%s-এ login হয়ে গেছে। পরের flow-এর জন্য সেশন রেখে দিলাম।"
                    % name), shot
        spec = site.get("flows", {}).get(flow)
        if spec is None:
            raise FlowError("%s সাইটে '%s' flow নেই (আছে: login%s)" % (
                name, flow, "".join(", " + f for f in
                                    site.get("flows", {}))))
        ftype = spec.get("type", "form")
        with self.opener(name) as page:
            if spec.get("login", True):
                self.ensure_login(page, name, site, log)
            self._goto(page, site, spec.get("url") or site["base_url"])
            self._captcha(page, site, log)
            filled = []
            if ftype == "read":
                sel = spec.get("selector")
                text = page.eval(
                    "(function(s){var e=s?document.querySelector(s):document.body;return e?e.innerText:null;})(%s)"
                    % __import__("json").dumps(sel)) 
                if text is None:
                    raise FlowError("%s পেজে পাইনি; ডিজাইন বদলে থাকতে পারে" % sel)
                shot = page.screenshot(os.path.join(
                    self.shot_dir, "flow-%d.png" % int(time.time())))
                return "%s / %s:\n%s" % (name, flow,
                                         text.strip()[:1500]), shot
            for f in spec.get("fields", []):
                sel = f["selector"]
                if PAYMENT.search(sel + " " + f.get("name", "")):
                    raise FlowError("এই ফর্মে পেমেন্টের তথ্য চায়; ওগুলো আমি ভরি না")
                self._need(page, sel, "'%s' ঘরটা" % f.get(
                    "name", sel))
                val = self._value(f, args)
                res = page.fill(sel, val, f.get("kind", "text"))
                if res != "ok":
                    raise FlowError("'%s' ভরতে পারিনি (%s)" % (
                        f.get("name", sel), res))
                filled.append(f.get("name", sel))
            if page.exists("input[autocomplete=cc-number],input[name*=cvv],input[name*=card]"):
                raise FlowError("এই ফর্মে পেমেন্টের তথ্য চায়; ওগুলো আমি ভরি না")
            self._captcha(page, site, log)
            if spec.get("confirm", DEFAULT_TYPES.get(ftype, True)):
                self._confirm(page, "%s on %s (%s)" % (flow, name, ftype),
                              filled)
            sub = spec.get("submit_selector")
            if not sub:
                raise FlowError("flow '%s'-এ submit বাটন সেট করা নেই" % flow)
            if page.click(sub) != "ok":
                raise FlowError("submit বাটন পাইনি (selector %s); ডিজাইন বদলে থাকতে পারে" % sub)
            page.sleep(spec.get("wait", 3))
            self._captcha(page, site, log)
            result = page.url()
            rs = spec.get("result_selector")
            if rs and page.exists(rs):
                href = page.eval(
                    "(function(s){var e=document.querySelector(s);return e?(e.href||e.innerText):null;})(%s)"
                    % __import__("json").dumps(rs))
                if href:
                    result = str(href)
            ok_text = spec.get("success_text")
            if ok_text and ok_text.lower() not in page.text().lower():
                raise FlowError("জমা হয়েছে, কিন্তু পেজে সফলতার বার্তা '%s' দেখতে পাইনি; সাইটটা নিজে দেখে নাও (শেষ হয়েছে %s-এ)" % (
                                    ok_text, page.url()))
            shot = page.screenshot(os.path.join(
                self.shot_dir, "flow-%d.png" % int(time.time())))
        notes = ("; ".join(log)) if log else ""
        return ("হয়ে গেছে: %s (%s-এ)। ভরা হয়েছে: %s।\nফল: %s%s" % (
            flow, name, ", ".join(filled), result,
            ("\n(" + notes + ")") if notes else "")), shot
