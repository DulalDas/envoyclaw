"""Page driver for browser flows: a thin, testable wrapper over a CDP
session. Flows and the captcha handoff only talk to this interface, so
tests can swap in a fake page.

Adds what the read-only browser lacked: element screenshots (clip),
coordinate clicks, visibility checks, waiting for selectors, and
filling text / contenteditable / select / checkbox fields.

Standard library only.
"""

import base64
import contextlib
import json
import random
import shutil
import tempfile
import threading
import time

from .browser import (BrowserError, Session, _flags, display_prefix,
                      find_chrome, wait_loaded)


def _lit(s):
    return json.dumps(s)


FILL_JS = """(function(sel, val, kind){
  var e=document.querySelector(sel); if(!e) return 'missing';
  e.scrollIntoView({block:'center'}); e.focus();
  if(kind==='contenteditable'){
    e.innerText=val;
    e.dispatchEvent(new Event('input',{bubbles:true}));
    return 'ok';}
  if(kind==='checkbox'){
    var want=(String(val).toLowerCase()==='true'||val==='1'||val==='yes');
    if(e.checked!==want) e.click(); return 'ok';}
  if(kind==='select'){
    var v=String(val).toLowerCase();
    for(var i=0;i<e.options.length;i++){
      if(e.options[i].text.trim().toLowerCase().indexOf(v)>=0||
         e.options[i].value.toLowerCase()===v){e.selectedIndex=i;
        e.dispatchEvent(new Event('change',{bubbles:true}));return 'ok';}}
    return 'nooption';}
  var proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:
    HTMLInputElement.prototype;
  var d=Object.getOwnPropertyDescriptor(proto,'value');
  if(!d) return 'notinput';
  d.set.call(e,val);
  e.dispatchEvent(new Event('input',{bubbles:true}));
  e.dispatchEvent(new Event('change',{bubbles:true}));
  return 'ok';})(%s, %s, %s)"""

VISIBLE_JS = """(function(sel){
  var e=document.querySelector(sel); if(!e) return false;
  var r=e.getBoundingClientRect();
  if(r.width<2||r.height<2) return false;
  if(r.right<=0||r.bottom<=0||r.left>=innerWidth||r.top>=innerHeight)
    return false;
  for(var n=e;n&&n.nodeType===1;n=n.parentElement){
    var s=getComputedStyle(n);
    if(s.display==='none'||s.visibility==='hidden'||
       parseFloat(s.opacity)===0) return false;}
  return true;})(%s)"""

RECT_JS = """(function(sel){
  var e=document.querySelector(sel); if(!e) return null;
  var r=e.getBoundingClientRect();
  return JSON.stringify({x:r.left,y:r.top,w:r.width,h:r.height});})(%s)"""


class Page:
    """Real page over a CDP connection."""

    def __init__(self, cdp, human=True, rng=None):
        self.cdp = cdp
        self.human = human  # human-paced typing and mouse movement
        self.rng = rng or random.Random()

    def goto(self, url):
        self.cdp.call("Page.navigate", {"url": url})
        wait_loaded(self.cdp)
        time.sleep(1.0)

    def url(self):
        return self.cdp.eval("location.href") or ""

    def text(self):
        return self.cdp.eval(
            "document.body?document.body.innerText:''") or ""

    def eval(self, js):
        return self.cdp.eval(js)

    def exists(self, sel):
        return bool(self.cdp.eval("!!document.querySelector(%s)"
                                  % _lit(sel)))

    def visible(self, sel):
        return bool(self.cdp.eval(VISIBLE_JS % _lit(sel)))

    def wait_for(self, sel, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if self.exists(sel):
                return True
            time.sleep(0.4)
        return False

    def _pause(self, lo, hi):
        if self.human:
            time.sleep(self.rng.uniform(lo, hi))

    def _type(self, sel, value):
        """Focus the field, clear it, then type like a person: a few
        characters at a time with small random gaps."""
        ok = self.cdp.eval(
            "(function(s){var e=document.querySelector(s);if(!e)return "
            "'missing';e.scrollIntoView({block:'center'});e.focus();"
            "if('value' in e){e.select&&e.select();}return 'ok';})(%s)"
            % _lit(sel))
        if ok != "ok":
            return ok
        self.cdp.call("Input.insertText", {"text": ""})
        self.cdp.eval("(function(s){var e=document.querySelector(s);"
                      "var d=Object.getOwnPropertyDescriptor(e.tagName=="
                      "'TEXTAREA'?HTMLTextAreaElement.prototype:"
                      "HTMLInputElement.prototype,'value');d.set.call(e,'');"
                      "e.dispatchEvent(new Event('input',{bubbles:true}));"
                      "})(%s)" % _lit(sel))
        i = 0
        long_text = len(value) > 200
        while i < len(value):
            n = self.rng.randint(4, 12) if long_text else 1
            self.cdp.call("Input.insertText", {"text": value[i:i + n]})
            i += n
            self._pause(0.02, 0.06) if long_text else self._pause(
                0.04, 0.16)
        self.cdp.eval("(function(s){var e=document.querySelector(s);"
                      "e.dispatchEvent(new Event('change',{bubbles:true}));"
                      "})(%s)" % _lit(sel))
        return "ok"

    def fill(self, sel, value, kind="text"):
        if self.human and kind == "text":
            r = self._type(sel, str(value))
            if r != "notinput":
                self._pause(0.2, 0.6)
                return r
        return self.cdp.eval(FILL_JS % (_lit(sel), _lit(value),
                                        _lit(kind)))

    def click(self, sel):
        if self.human:
            self.cdp.eval("(function(s){var e=document.querySelector(s);"
                          "if(e)e.scrollIntoView({block:'center'});})(%s)"
                          % _lit(sel))
            r = self.rect(sel)
            if r and r["w"] > 2 and r["h"] > 2:
                x = r["x"] + r["w"] * self.rng.uniform(0.35, 0.65)
                y = r["y"] + r["h"] * self.rng.uniform(0.35, 0.65)
                hit = self.cdp.eval(
                    "(function(s,x,y){var e=document.querySelector(s);"
                    "var t=document.elementFromPoint(x,y);"
                    "return !!(e&&t&&(t===e||e.contains(t)));})(%s,%f,%f)"
                    % (_lit(sel), x, y))
                if hit:
                    self.glide(x, y)
                    self._pause(0.1, 0.4)
                    self.click_at(x, y)
                    self._pause(0.2, 0.5)
                    return "ok"
        return self.cdp.eval(
            "(function(s){var e=document.querySelector(s);"
            "if(!e) return 'missing';e.scrollIntoView({block:'center'});"
            "e.click();return 'ok';})(%s)" % _lit(sel))

    def rect(self, sel):
        raw = self.cdp.eval(RECT_JS % _lit(sel))
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    def glide(self, x, y):
        """Move the pointer in a few steps instead of teleporting."""
        sx, sy = getattr(self, "_pos", (self.rng.uniform(100, 600),
                                        self.rng.uniform(100, 400)))
        steps = 5
        for k in range(1, steps + 1):
            f = k / float(steps)
            self.cdp.call("Input.dispatchMouseEvent", {
                "type": "mouseMoved",
                "x": sx + (x - sx) * f + self.rng.uniform(-2, 2),
                "y": sy + (y - sy) * f + self.rng.uniform(-2, 2)})
            self._pause(0.01, 0.04)
        self._pos = (x, y)

    def click_at(self, x, y):
        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.cdp.call("Input.dispatchMouseEvent", {
                "type": typ, "x": float(x), "y": float(y),
                "button": "left" if typ != "mouseMoved" else "none",
                "clickCount": 1 if typ != "mouseMoved" else 0})
            time.sleep(0.05)

    def screenshot(self, path, clip=None):
        params = {"format": "png"}
        if clip:
            params["clip"] = {"x": max(0.0, clip["x"]),
                              "y": max(0.0, clip["y"]),
                              "width": max(1.0, clip["w"]),
                              "height": max(1.0, clip["h"]), "scale": 1}
        r = self.cdp.call("Page.captureScreenshot", params)
        with open(path, "wb") as f:
            f.write(base64.b64decode(r.get("data", "")))
        return path

    def set_cookies(self, cookies):
        for c in cookies:
            keep = {k: c[k] for k in ("name", "value", "domain", "path",
                                      "secure", "httpOnly", "expires",
                                      "sameSite") if k in c}
            if keep.get("expires", 0) in (-1, 0):
                keep.pop("expires", None)
            try:
                self.cdp.call("Network.setCookie", keep)
            except BrowserError:
                pass

    def get_cookies(self):
        return self.cdp.call("Network.getAllCookies").get("cookies", [])

    def sleep(self, secs):
        time.sleep(secs)


_SITE_LOCKS = {}


def _normal_identity(cdp, cfg):
    """Plain settings a normal browser has: no 'HeadlessChrome' in the
    user agent, a locale, optionally a timezone. No patching of the
    browser itself."""
    try:
        ua = cfg.get("user_agent") or cdp.call(
            "Browser.getVersion").get("userAgent", "")
        ua = ua.replace("HeadlessChrome", "Chrome")
        if ua:
            cdp.call("Network.setUserAgentOverride", {
                "userAgent": ua,
                "acceptLanguage": cfg.get("accept_language",
                                          "en-US,en;q=0.9")})
        if cfg.get("timezone"):
            cdp.call("Emulation.setTimezoneOverride",
                     {"timezoneId": cfg["timezone"]})
    except BrowserError:
        pass


@contextlib.contextmanager
def open_page(browser, site_name):
    """Headless Chrome on a throwaway profile; yields a Page."""
    import os
    cfg = dict(browser.cfg)
    if "headed" not in cfg:  # real windowed Chrome when a display exists
        cfg["headed"] = bool(os.environ.get("DISPLAY") or
                             shutil.which("xvfb-run"))
    chrome = find_chrome(cfg)
    persistent = bool(cfg.get("persistent_profile", True))
    lock = _SITE_LOCKS.setdefault(site_name, threading.Lock())
    lock.acquire()
    if persistent:  # keeps cookies/logins between flows for this site
        profile = os.path.join(browser.base, "flowprofile-" + site_name)
        os.makedirs(profile, exist_ok=True)
        for n in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            try:  # stale locks from a Chrome that was stopped
                os.unlink(os.path.join(profile, n))
            except OSError:
                pass
    else:
        profile = tempfile.mkdtemp(prefix="ec-", dir=browser.base)
    try:
        with Session(chrome, _flags(cfg, profile),
                     display_prefix(cfg)) as cdp:
            _normal_identity(cdp, cfg)
            yield Page(cdp, human=cfg.get("human", True))
    finally:
        lock.release()
        for _ in range(0 if persistent else 10):
            shutil.rmtree(profile, ignore_errors=True)
            if not os.path.exists(profile):
                break
            time.sleep(0.5)
