"""Captcha handoff: a human solves, the agent is only the hand.

EnvoyClaw never tries to solve a captcha by itself. When a flow meets
one, it pauses, screenshots the challenge, sends it to the owner, waits
for the answer (or a timeout) and then does exactly what the owner said.

- reCAPTCHA v2 (checkbox + image grid): click the checkbox; if a grid
  appears, send it with tiles numbered row by row; the owner replies
  with tile numbers ("2 5 6", or "4x4: 1 6 11"), the agent clicks them
  and presses Verify; repeat for the next round until solved, skipped
  or timed out.
- Simple image/text captcha (selectors in the site config): send the
  image, type what the owner replies.
- reCAPTCHA v3 / invisible: nothing is shown, so nothing can be handed
  off. Reported honestly as out of reach.

The Handoff broker is the seam to the chat channel: the flow thread
calls ask(), the brain passes the owner's next message to offer().

Standard library only.
"""

import threading

ROUND_LIMIT = 8
DEFAULT_WAIT = 600

# Layout of Google's challenge frame (px, in a ~400px wide frame). They
# are a best guess of the public widget; override via config
# "captcha_geometry" if Google changes it.
GEOMETRY = {"margin": 8, "top": 128, "bottom": 76, "verify_right": 60,
            "verify_bottom": 38}

ANCHOR = 'iframe[src*="recaptcha/api2/anchor"], ' \
         'iframe[src*="recaptcha/enterprise/anchor"]'
BFRAME = 'iframe[src*="recaptcha/api2/bframe"], ' \
         'iframe[src*="recaptcha/enterprise/bframe"]'
V3_SCRIPT = 'script[src*="recaptcha/api.js?render="], ' \
            'script[src*="recaptcha/enterprise.js?render="]'
HCAPTCHA = 'iframe[src*="hcaptcha.com"]'


class CaptchaError(IOError):
    pass


class Handoff:
    """One pending question to the owner at a time."""

    def __init__(self, notify=None, timeout=DEFAULT_WAIT):
        self.notify = notify  # fn(text, photo_path=None)
        self.timeout = timeout
        self._lock = threading.Lock()
        self._event = None
        self._answer = None
        self._prompt = None

    @property
    def available(self):
        return self.notify is not None

    def pending(self):
        return self._prompt

    def ask(self, text, photo=None, timeout=None):
        """Send text (+ photo) to the owner; return their next message,
        or None when nobody answers in time. Needs a notify channel."""
        if self.notify is None:
            return None
        with self._lock:
            self._event = threading.Event()
            self._answer = None
            self._prompt = text
            try:
                self.notify(text, photo)
                self._event.wait(timeout or self.timeout)
                return self._answer
            finally:
                self._prompt = None
                self._event = None

    def offer(self, text):
        """The brain hands over an owner message. True if it answered a
        pending question (and so must not be treated as a command)."""
        ev = self._event
        if ev is None or self._prompt is None:
            return False
        self._answer = text
        ev.set()
        return True


def detect(page, cfg=None):
    """What kind of captcha is on screen right now, or None."""
    cfg = cfg or {}
    sel = cfg.get("captcha_image_selector")
    if sel and page.visible(sel):
        return "image"
    if page.visible(BFRAME) or page.visible(ANCHOR):
        return "recaptcha_v2"
    if page.visible(HCAPTCHA):
        return "hcaptcha"
    if page.exists(V3_SCRIPT):
        return "recaptcha_v3"
    return None


def recaptcha_solved(page):
    return bool(page.eval(
        "(function(){var t=document.querySelector("
        "'textarea[name=g-recaptcha-response]');"
        "return !!(t&&t.value&&t.value.length>20);})()"))


def parse_reply(text, default_cols=3):
    """'2 5 6' -> (3, [2,5,6], flags). '4x4: 1 6' -> cols 4. Words
    'skip' / 'reload' / 'verify' become flags."""
    import re
    low = (text or "").lower()
    flags = set(w for w in ("skip", "reload", "verify", "cancel")
                if w in low)
    cols = default_cols
    m = re.search(r"\b(\d)\s*x\s*(\d)\b", low)
    if m:
        cols = int(m.group(1))
        low = low[:m.start()] + low[m.end():]
    tiles = [int(n) for n in re.findall(r"\d+", low)]
    return cols, tiles, flags


def tile_centers(rect, tiles, cols, geo=None):
    """Page coordinates of each numbered tile in the challenge frame."""
    g = dict(GEOMETRY, **(geo or {}))
    gx = rect["x"] + g["margin"]
    gw = rect["w"] - 2 * g["margin"]
    gy = rect["y"] + g["top"]
    gh = rect["h"] - g["top"] - g["bottom"]
    size_w = gw / float(cols)
    rows = cols
    size_h = gh / float(rows)
    pts = []
    for t in tiles:
        if t < 1 or t > cols * rows:
            continue
        r, c = divmod(t - 1, cols)
        pts.append((gx + size_w * (c + 0.5), gy + size_h * (r + 0.5)))
    return pts


def solve_recaptcha_v2(page, handoff, shot_dir, cfg=None, log=None):
    """Returns (solved, why)."""
    import os
    import time
    cfg = cfg or {}
    geo = cfg.get("captcha_geometry")
    log = log if log is not None else []
    if not handoff.available:
        return False, "a captcha needs you, but no chat channel is " \
                      "connected to ask you"
    if not page.visible(BFRAME) and page.visible(ANCHOR) \
            and not recaptcha_solved(page):
        r = page.rect(ANCHOR)
        if r:
            page.click_at(r["x"] + 28, r["y"] + r["h"] / 2.0)
            page.sleep(2.5)
    for n in range(1, ROUND_LIMIT + 1):
        if recaptcha_solved(page):
            return True, "solved after %d round(s)" % (n - 1)
        if not page.visible(BFRAME):
            page.sleep(1.5)
            if recaptcha_solved(page):
                return True, "solved"
            if not page.visible(BFRAME):
                return False, "no challenge on screen and not verified"
        r = page.rect(BFRAME)
        path = os.path.join(shot_dir, "captcha-%d.png" % int(time.time()))
        page.screenshot(path, clip=r)
        ans = handoff.ask(
            "Captcha round %d. Reply with the tile numbers to click, "
            "counted row by row from 1 at the top left (3x3 grid: 1-9; "
            "for a 4x4 grid start with '4x4:'). Add 'skip' to give up, "
            "'reload' for a new challenge." % n, photo=path)
        if ans is None:
            return False, "timed out waiting for you to solve the captcha"
        cols, tiles, flags = parse_reply(ans)
        if flags & {"skip", "cancel"}:
            return False, "you skipped the captcha"
        if "reload" in flags:
            page.click_at(r["x"] + 24, r["y"] + r["h"] - 38)
            page.sleep(2)
            continue
        for x, y in tile_centers(r, tiles, cols, geo):
            page.click_at(x, y)
            page.sleep(0.4)
        g = dict(GEOMETRY, **(geo or {}))
        page.click_at(r["x"] + r["w"] - g["verify_right"],
                      r["y"] + r["h"] - g["verify_bottom"])
        log.append("captcha round %d: clicked %d tiles" % (n, len(tiles)))
        page.sleep(3)
    return False, "still not solved after %d rounds" % ROUND_LIMIT


def solve_image(page, handoff, shot_dir, cfg):
    import os
    import time
    sel = cfg.get("captcha_image_selector")
    inp = cfg.get("captcha_input_selector")
    if not (sel and inp):
        return False, "image captcha seen but captcha_input_selector " \
                      "is not configured for this site"
    if not handoff.available:
        return False, "a captcha needs you, but no chat channel is " \
                      "connected to ask you"
    path = os.path.join(shot_dir, "captcha-%d.png" % int(time.time()))
    page.screenshot(path, clip=page.rect(sel))
    ans = handoff.ask("Captcha: reply with the text you see (or 'skip').",
                      photo=path)
    if ans is None:
        return False, "timed out waiting for you to solve the captcha"
    if ans.strip().lower() in ("skip", "cancel"):
        return False, "you skipped the captcha"
    page.fill(inp, ans.strip())
    return True, "typed your answer"


def handle(page, handoff, shot_dir, cfg=None, log=None):
    """Called by flows when a page may be blocked by a captcha.
    Returns (ok, why). ok=True also when there is nothing to solve."""
    kind = detect(page, cfg)
    if kind is None:
        return True, "no captcha"
    if kind == "recaptcha_v2":
        return solve_recaptcha_v2(page, handoff, shot_dir, cfg, log)
    if kind == "image":
        return solve_image(page, handoff, shot_dir, cfg or {})
    if kind == "recaptcha_v3":
        return True, "invisible reCAPTCHA v3 present (nothing to hand off)"
    return False, ("this site shows %s, which I cannot hand off; it is "
                   "out of reach for automation" % kind)
