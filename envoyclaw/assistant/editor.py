"""Site editor sub-agent: preview first, owner OK, backup, verify, roll back.

Flow (nothing changes a site until step 3):
  1. `edit <site> <path> :: <what to change>`  reads the live file (read
     only), asks the model for the new full file, stores a PENDING change
     and replies with a diff and an id. Nothing is written.
  2. The owner reads the diff.
  3. `apply <id>` is the owner's explicit OK. It re-reads the live file
     (refuses if it changed since the preview), saves a local backup,
     writes, re-reads to verify, checks the site URL still answers 200,
     and restores the original on any failure.
  4. `rollback <id>` restores the saved original (refuses if someone
     changed the file again after the apply).

A site must be listed in config.json under "sites" or nothing can be
edited at all. Backends: "local" (a directory, for tests and for a site
on the same machine) and "cpanel" (UAPI Fileman with an API token read
from an environment variable). Paths are confined to the site's docroot.

Standard library only.
"""

import difflib
import hashlib
import json
import os
import posixpath
import re
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 60000
TEXT_EXT = (".html", ".htm", ".css", ".js", ".json", ".txt", ".xml",
            ".md", ".php", ".svg", ".webmanifest")


class EditError(IOError):
    pass


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe_path(path):
    raw = (path or "").strip()
    if raw.startswith("/") or raw.startswith("\\"):
        raise EditError("\u098f\u0987 path \u099a\u09b2\u09ac\u09c7 \u09a8\u09be: %s" % path)
    p = posixpath.normpath(raw)
    if (not p or p.startswith("..") or "\x00" in p or p == "."
            or any(seg.startswith(".ht") for seg in p.split("/"))
            or p.startswith(".")):
        raise EditError("এই path চলবে না: %s" % path)
    if not p.lower().endswith(TEXT_EXT):
        raise EditError("শুধু টেক্সট ফাইল edit করা যায় (%s)"
                        % ", ".join(TEXT_EXT))
    return p


class LocalBackend:
    def __init__(self, root):
        self.root = os.path.realpath(root)

    def _full(self, path):
        full = os.path.realpath(os.path.join(self.root, path))
        if not full.startswith(self.root + os.sep):
            raise EditError("path সাইটের ফোল্ডারের বাইরে যাচ্ছে")
        return full

    def read(self, path):
        try:
            with open(self._full(path), "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise EditError("%s পড়া যায়নি: %s" % (path, type(e).__name__))

    def write(self, path, text):
        with open(self._full(path), "w", encoding="utf-8") as f:
            f.write(text)


class CpanelBackend:
    """cPanel UAPI Fileman. Token comes from the environment only."""

    def __init__(self, host, user, token, docroot, http=None):
        self.base = "https://%s:2083/execute/Fileman/" % host
        self.auth = "cpanel %s:%s" % (user, token)
        self.docroot = docroot.rstrip("/")
        self.http = http or self._http

    def _http(self, url, data=None):
        req = urllib.request.Request(url, data=data, headers={
            "Authorization": self.auth})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise EditError("cPanel HTTP %d ফিরিয়েছে" % e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise EditError("cPanel-এ কল হয়নি: %s" % type(e).__name__)

    def _split(self, path):
        full = posixpath.normpath(posixpath.join(self.docroot, path))
        # The cPanel token reaches the whole account, so the docroot check
        # is the only thing keeping him out of the other sites.
        if not full.startswith(self.docroot + "/"):
            raise EditError("path \u09b8\u09be\u0987\u099f\u09c7\u09b0 \u09ab\u09cb\u09b2\u09cd\u09a1\u09be\u09b0\u09c7\u09b0 \u09ac\u09be\u0987\u09b0\u09c7 \u09af\u09be\u099a\u09cd\u099b\u09c7: %s" % path)
        return posixpath.dirname(full), posixpath.basename(full)

    def read(self, path):
        d, f = self._split(path)
        q = urllib.parse.urlencode({"dir": d, "file": f,
                                    "from_charset": "utf-8",
                                    "to_charset": "utf-8"})
        data = self.http(self.base + "get_file_content?" + q)
        if not data.get("status"):
            raise EditError("cPanel %s পড়তে পারেনি" % path)
        return data["data"]["content"]

    def write(self, path, text):
        d, f = self._split(path)
        body = urllib.parse.urlencode({"dir": d, "file": f,
                                       "content": text,
                                       "from_charset": "utf-8",
                                       "to_charset": "utf-8"}).encode()
        data = self.http(self.base + "save_file_content", data=body)
        if not data.get("status"):
            raise EditError("cPanel %s রাখতে পারেনি" % path)


def _known_sites(cfg):
    """router.known_sites without a circular import at module load."""
    from . import router as router_mod
    return router_mod.known_sites(cfg or {})


def backend_for(site_cfg, env=None):
    env = os.environ if env is None else env
    kind = site_cfg.get("backend")
    if kind == "local":
        return LocalBackend(site_cfg["root"])
    if kind == "cpanel":
        token = env.get(site_cfg.get("token_env", ""), "")
        if not token:
            raise EditError("cPanel token এই মেশিনে সেট করা নেই")
        return CpanelBackend(site_cfg["host"], site_cfg["user"], token,
                             site_cfg["docroot"])
    raise EditError("এই সাইটের জন্য কোনো backend সেট নেই")


def url_ok(url, opener=None):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "EnvoyClaw-editor/0.4"})
        with (opener or urllib.request.urlopen)(req, timeout=20) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


DIFF_WIDTH = 120
LONG_LINE = 200


def _wrap(line, width=DIFF_WIDTH):
    """No 7 KB line in a Telegram reply: wrap it, keeping its diff mark."""
    if len(line) <= width:
        return [line]
    mark = line[0] if line[:1] in "+- " else ""
    body = line[1:] if mark else line
    out = []
    while body:
        part, body = body[:width - 1], body[width - 1:]
        out.append(mark + part)
    return out


def _changed_pair(a, b, ctx=40, maxmid=300):
    """A long line replaced by a nearly identical long line (every
    calculatr page is one minified line): show only the changed part."""
    p = 0
    while p < min(len(a), len(b)) and a[p] == b[p]:
        p += 1
    s = 0
    while s < (min(len(a), len(b)) - p) and a[-1 - s] == b[-1 - s]:
        s += 1
    head = a[max(0, p - ctx):p]
    tail = a[len(a) - s:len(a) - s + ctx] if s else ""
    old_mid = a[p:len(a) - s] if s else a[p:]
    new_mid = b[p:len(b) - s] if s else b[p:]

    def clip(x):
        return x if len(x) <= maxmid else x[:maxmid] + "\u2026"

    return ["- \u2026" + head + clip(old_mid) + tail + "\u2026",
            "+ \u2026" + head + clip(new_mid) + tail + "\u2026"]


def make_diff(old, new, path):
    d = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                  "a/" + path, "b/" + path, lineterm="",
                                  n=2))
    out = []
    i = 0
    while i < len(d):
        ln = d[i]
        nxt = d[i + 1] if i + 1 < len(d) else ""
        if (ln.startswith("-") and not ln.startswith("---")
                and nxt.startswith("+") and not nxt.startswith("+++")
                and (len(ln) > LONG_LINE or len(nxt) > LONG_LINE)):
            out.extend(_changed_pair(ln[1:], nxt[1:]))
            i += 2
            continue
        if ln.startswith(("--- ", "+++ ", "@@")):
            out.append(ln)
        elif ln[:1] in (" ", "") and len(ln) > LONG_LINE:
            # an unchanged minified line is not the change: do not spend
            # the reply showing it
            out.append("  \u2026 %d chars unchanged \u2026" % (len(ln) - 1))
        else:
            out.extend(_wrap(ln))
        i += 1
    return out


def clean_model_file(reply):
    reply = reply.strip()
    m = re.match(r"^```[a-zA-Z0-9]*\n(.*)\n```$", reply, re.DOTALL)
    return (m.group(1) if m else reply)


class Editor:
    def __init__(self, home, config, chain=None, backend_factory=None,
                 url_check=None):
        self.home = home
        self.cfg = config
        self.sites = config.get("sites", {})
        self.chain = chain
        self.backend_factory = backend_factory or backend_for
        self.url_check = url_check or url_ok
        self.executors = {}
        self.rollbackers = {}  # kind -> fn(rec) for undoable kinds
        self.dir = os.path.join(home, "edits")
        os.makedirs(self.dir, exist_ok=True)

    # -- storage
    def _file(self, eid):
        if not re.fullmatch(r"[0-9a-f]{8}", eid or ""):
            raise EditError("change id ঠিক নেই")
        return os.path.join(self.dir, eid + ".json")

    def _load(self, eid):
        try:
            with open(self._file(eid), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            raise EditError("%s id-তে কোনো change নেই" % eid)

    def _save(self, rec):
        with open(self._file(rec["id"]), "w", encoding="utf-8") as f:
            json.dump(rec, f)

    def _log(self, action, rec):
        """Append-only record of what actually happened to his site. It
        survives the JSON record being lost, and 'edits' shows the tail of
        it, so every applied change is visible to him."""
        line = "%s %-11s %s %s/%s :: %s" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), action, rec.get("id"),
            rec.get("site", rec.get("kind", "?")), rec.get("path", "-"),
            (rec.get("instruction") or "")[:120])
        try:
            with open(os.path.join(self.home, "edit-log.txt"), "a",
                      encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def has_pending(self, eid):
        try:
            return self._load(eid)["status"] == "pending"
        except EditError:
            return False

    def pending_of_kind(self, kind, max_age=7200):
        """Ids of fresh pending staged changes of one kind."""
        out = []
        for fn in os.listdir(self.dir):
            if fn.endswith(".json"):
                try:
                    r = self._load(fn[:-5])
                except EditError:
                    continue
                if (r.get("kind") == kind and r["status"] == "pending"
                        and time.time() - r.get("created", 0) < max_age):
                    out.append(r["id"])
        return out

    def can_rollback(self, eid):
        try:
            return self._load(eid)["status"] == "applied"
        except EditError:
            return False

    @staticmethod
    def _bare(value):
        """'https://www.Loadbro.net/' -> 'loadbro.net'."""
        v = str(value or "").strip().lower().rstrip("/")
        v = re.sub(r"^https?://", "", v)
        return v[4:] if v.startswith("www.") else v

    def _site(self, name):
        """The configured site for a name the owner typed: its key, its
        host/domain/url/alias, or a known site whose short name is
        configured (he writes "loadbro.net", the config says "loadbro")."""
        key = self._bare(name)
        for k in self.sites:
            if k.lower() == key:
                return k, self.sites[k]
        for k, cfg in self.sites.items():
            for field in ("host", "domain", "url", "site_url", "aliases",
                          "names"):
                vals = cfg.get(field)
                if isinstance(vals, str):
                    vals = [vals]
                for v in vals or []:
                    if self._bare(v) in (key, self._bare(k)) and key:
                        return k, cfg
        for hname, hurl in _known_sites(self.cfg).items():
            if self._bare(hurl) == key or self._bare(hname) == key:
                for k in self.sites:
                    if k.lower() == hname.lower():
                        return k, self.sites[k]
        for k in self.sites:
            if self._bare(k) == key:
                return k, self.sites[k]
        known = ", ".join(self.sites) or "কিছু সেট করা নেই"
        for hname, hurl in _known_sites(self.cfg).items():
            if self._bare(hurl) == key or self._bare(hname) == key:
                raise EditError(
                    "'%s' সাইটটা জানা (%s) কিন্তু edit করার backend সেট নেই; config-এর sites-এ backend যোগ করো"
                    % (name, hurl))
        raise EditError("'%s' নামে কোনো সাইট নেই (জানা আছে: %s)" % (name, known))

    # generic staged changes (other sub-agents reuse preview + apply)
    def stage(self, rec):
        eid = sha("%s%s" % (rec, time.time()))[:8]
        rec = dict(rec, id=eid, status="pending", created=time.time())
        self._save(rec)
        return eid

    # -- 1. preview
    def propose(self, arg):
        m = re.match(r"(\S+)\s+(\S+)\s*::\s*(.+)$", arg, re.DOTALL)
        if not m:
            return ("কোন সাইটের কোন ফাইল, "
                    "আর কী বদলাবো? উদাহরণ: "
                    "edit calculatr.in about-us.php :: শেষে "
                    "একটা লাইন জোগ করো")
        site, path, instruction = m.group(1), m.group(2), m.group(3).strip()
        name, cfg = self._site(site)
        path = safe_path(path)
        if self.chain is None:
            raise EditError("পরিবর্তন লেখার কোনো মডেল সেট করা নেই")
        old = self.backend_factory(cfg).read(path)
        if len(old.encode("utf-8")) > MAX_BYTES:
            raise EditError("ফাইলটা %d বাইটের বেশি; একবারে নিরাপদে edit করা যাবে না" % MAX_BYTES)
        new = clean_model_file(self.chain.chat([{
            "role": "user",
            "content": "Edit the file below as instructed. Reply with the COMPLETE new file content only, no commentary, no code fences. Change only what the instruction needs; keep everything else byte for byte.\n\nINSTRUCTION: %s\n\nFILE %s:\n%s"
                       % (instruction, path, old)}], max_tokens=8192))
        if old.endswith("\n") and not new.endswith("\n"):
            new += "\n"  # replies get trimmed; keep the file's ending
        if new == old:
            return "মডেল কোনো পরিবর্তন দেয়নি। কিছুই রাখা হয়নি।"
        if len(new) < len(old) * 0.5:
            raise EditError("নতুন ফাইলটা আগেরটার অর্ধেকেরও কম, তাই নষ্ট হয়েছে ভেবে থামলাম")
        eid = sha("%s%s%s" % (name, path, time.time()))[:8]
        diff = make_diff(old, new, path)
        self._save({"id": eid, "site": name, "path": path,
                    "instruction": instruction, "old_sha": sha(old),
                    "new_sha": sha(new), "old": old, "new": new,
                    "status": "pending", "created": time.time()})
        shown = "\n".join(diff)
        if len(shown) > 2800:
            shown = shown[:2800] + "\n... (diff কাটা; মোট %d লাইন)" % len(diff)
        return ("শুধু PREVIEW, %s-এ কিছু বদলায়নি।\n%s\n\nchange id %s। live করতে 'apply %s' লিখো (আগে backup, ভুল হলে নিজেই ফিরিয়ে নেব); বাদ দিতে চাইলে কিছু লিখো না।"
                % (name, shown, eid, eid))

    # -- 3. apply
    def apply(self, eid):
        rec = self._load(eid)
        if rec["status"] != "pending":
            raise EditError("change %s এখন %s, অপেক্ষায় নেই"
                            % (eid, rec["status"]))
        if rec.get("kind"):
            fn = self.executors.get(rec["kind"])
            if fn is None:
                raise EditError("%s চালানোর কিছু সেট নেই" % rec["kind"])
            try:
                out = fn(rec)
            except IOError as e:
                rec["status"] = "failed"
                self._save(rec)
                return "change %s হয়নি: %s" % (eid, e)
            rec["status"] = ("applied" if self.rollbackers.get(rec["kind"])
                             else "done")
            self._save(rec)
            return out
        cfg = self.sites[rec["site"]] if rec["site"] in self.sites else None
        if cfg is None:
            raise EditError("%s সাইটটা আর সেট করা নেই" % rec["site"])
        be = self.backend_factory(cfg)
        live = be.read(rec["path"])
        if sha(live) != rec["old_sha"]:
            raise EditError("preview-এর পর live ফাইল বদলেছে; নতুন preview বানাও")
        # backup lives in the record itself (rec["old"]) and on disk
        bdir = os.path.join(self.home, "edit-backups")
        os.makedirs(bdir, exist_ok=True)
        with open(os.path.join(bdir, rec["id"] + ".orig"), "w",
                  encoding="utf-8") as f:
            f.write(live)
        try:
            be.write(rec["path"], rec["new"])
            if sha(be.read(rec["path"])) != rec["new_sha"]:
                raise EditError("লেখা ফাইল preview-এর সাথে মিলছে না")
            url = cfg.get("url")
            if url and not self.url_check(url):
                raise EditError("বদলানোর পর সাইট 200 উত্তর দেয়নি")
        except EditError as e:
            try:
                be.write(rec["path"], live)
                back = "আগেরটা ফিরিয়ে আনা হয়েছে"
            except EditError:
                back = "ফিরিয়ে আনতে পারিনি, backup আছে edit-backups/%s.orig" \
                    % rec["id"]
            rec["status"] = "failed"
            self._save(rec)
            self._log("failed", rec)
            return "change %s হয়নি (%s); %s।" % (eid, e, back)
        rec["status"] = "applied"
        rec["applied"] = time.time()
        self._save(rec)
        self._log("applied", rec)
        return ("%s প্রয়োগ হয়েছে %s/%s-এ, যাচাইও করেছি। backup রেখে দিয়েছি। 'rollback %s' দিলে ফিরে যাবে।" % (eid, rec["site"], rec["path"],
                                              eid))

    # -- 4. rollback
    def rollback(self, eid):
        rec = self._load(eid)
        if rec["status"] != "applied":
            raise EditError("change %s এখন %s, ফেরানোর কিছু নেই"
                            % (eid, rec["status"]))
        if rec.get("kind"):
            fn = self.rollbackers.get(rec["kind"])
            if fn is None:
                raise EditError("%s ফেরানো যায় না" % rec["kind"])
            out = fn(rec)
            rec["status"] = "rolled_back"
            self._save(rec)
            return out
        be = self.backend_factory(self.sites[rec["site"]])
        if sha(be.read(rec["path"])) != rec["new_sha"]:
            raise EditError("এই edit-এর পর ফাইল আবার বদলেছে; নতুন কাজের উপর দিয়ে ফেরাচ্ছি না")
        be.write(rec["path"], rec["old"])
        rec["status"] = "rolled_back"
        self._save(rec)
        self._log("rolled_back", rec)
        return "%s ফিরিয়ে নিলাম: %s/%s আগের মতোই আছে।" % (
            eid, rec["site"], rec["path"])

    def list(self):
        out = []
        for fn in sorted(os.listdir(self.dir)):
            if fn.endswith(".json"):
                r = self._load(fn[:-5])
                out.append("%s %-11s %s" % (
                    r["id"], r["status"],
                    ("%s/%s" % (r["site"], r["path"])) if "site" in r
                    else r.get("kind", "?")))
        text = "\n".join(out) or "\u098f\u0996\u09a8\u0993 \u0995\u09cb\u09a8\u09cb edit \u09b9\u09df\u09a8\u09bf\u0964"
        log = os.path.join(self.home, "edit-log.txt")
        try:
            with open(log, encoding="utf-8") as f:
                last = f.read().strip().splitlines()[-5:]
        except OSError:
            last = []
        if last:
            text += "\n\n\u09b6\u09c7\u09b7 \u0995\u09df\u099f\u09be \u0995\u09be\u099c (log):\n" + "\n".join(last)
        return text


def render_preview(rec, home):
    """A picture of the change: green adds, red removes, real diff lines.

    A minified page reads as noise in a chat bubble; the image is what he
    can actually judge before saying apply.
    """
    import html
    import subprocess
    import tempfile
    diff = make_diff(rec.get("old", ""), rec.get("new", ""), rec.get("path", ""))
    rows = []
    for line in diff[:60]:
        cls = "add" if line.startswith("+") and not line.startswith("+++") \
            else ("del" if line.startswith("-") and not line.startswith("---")
                  else ("hunk" if line.startswith("@@") else "ctx"))
        rows.append('<div class="%s">%s</div>' % (cls, html.escape(line)))
    page = """<!doctype html><html><head><meta charset="utf-8"><style>
    body{margin:0;background:#0f1620;color:#e8eef5;font-family:'Noto Sans Mono',
    'Noto Sans Bengali',monospace;font-size:13px;padding:16px}
    h1{font-size:15px;margin:0 0 4px;font-family:'Noto Sans Bengali',sans-serif}
    .sub{color:#8b9bad;font-size:12px;margin-bottom:12px;font-family:'Noto Sans Bengali',sans-serif}
    div{white-space:pre-wrap;word-break:break-all;padding:1px 6px;border-radius:3px}
    .add{background:#12351f;color:#b8f0c8}
    .del{background:#3a1620;color:#f6b8c4}
    .hunk{color:#8ecdf7;margin-top:8px}
    .ctx{color:#9aa8b8}
    </style></head><body>
    <h1>পার্থক্যের ছবি (diff): %s &rarr; %s</h1>
    <div class="sub">এটি কোডের পার্থক্য, পুরো পেজের ছবি নয় &middot; %s &middot; কিছুই এখনো বদলায়নি; apply করলে তবেই লাইভ হবে</div>
    %s</body></html>""" % (html.escape(rec.get("site", "")),
                          html.escape(rec.get("path", "")),
                          html.escape(rec.get("id", "")), "".join(rows))
    out = os.path.join(home, "edits", "preview-%s.png" % rec.get("id", "x"))
    html_path = out.replace(".png", ".html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(page)
    # Size the picture to the diff: a short change should not arrive as a
    # mostly-empty image.
    height = min(900, 120 + 22 * max(1, len(rows)))
    try:
        subprocess.run(["google-chrome", "--headless=new", "--disable-gpu",
                        "--no-sandbox", "--hide-scrollbars",
                        "--force-device-scale-factor=2",
                        "--window-size=900,%d" % height,
                        "--screenshot=" + out, "file://" + html_path],
                       capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out if os.path.exists(out) and os.path.getsize(out) > 2000 else None


def render_page(rec, home):
    """The change as a real page, for files a browser can render unaided.

    PHP cannot be rendered without executing it on the server, so this
    returns (path, why_not) and never pretends: static HTML only.
    """
    import subprocess
    path = str(rec.get("path") or "")
    new = str(rec.get("new") or "")
    if "<?php" in new or "<%" in new:
        return None, ("ফাইলে PHP আছে; সার্ভারে চালানো ছাড়া আসল পেজ "
                      "দেখানো সম্ভব নয়, তাই শুধু পার্থক্যটাই দেখাচ্ছি")
    if not path.lower().endswith((".html", ".htm")):
        return None, "এই ফাইলটা HTML নয়, তাই আসল পেজ হিসেবে দেখানো যাচ্ছে না"
    out = os.path.join(home, "edits", "rendered-%s.png" % rec.get("id", "x"))
    page = out.replace(".png", ".html")
    with open(page, "w", encoding="utf-8") as f:
        f.write(new)
    try:
        subprocess.run(["google-chrome", "--headless=new", "--disable-gpu",
                        "--no-sandbox", "--hide-scrollbars",
                        "--window-size=1100,900",
                        "--screenshot=" + out, "file://" + page],
                       capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None, "পেজ রেন্ডার করা গেল না"
    if os.path.exists(out) and os.path.getsize(out) > 2000:
        return out, None
    return None, "পেজ রেন্ডার করা গেল না"


def render_change(rec, home):
    """One picture for the reply: the diff, and the real page under it
    when the change can be rendered without the server."""
    import subprocess
    diff = render_preview(rec, home)
    page, why = render_page(rec, home)
    if not page:
        return diff, why
    out = os.path.join(home, "edits", "change-%s.png" % rec.get("id", "x"))
    combo = out.replace(".png", ".html")
    rows = len(make_diff(rec.get("old", ""), rec.get("new", ""),
                         rec.get("path", ""))[:60])
    top = min(900, 120 + 22 * max(1, rows))
    tall = top + 560
    with open(combo, "w", encoding="utf-8") as f:
        f.write('<!doctype html><html><head><meta charset="utf-8">'
                '<style>body{margin:0;background:#0f1620}'
                'img{display:block;width:1100px}</style></head><body>'
                '<img src="file://%s"><img src="file://%s"></body></html>'
                % (diff, page))
    try:
        subprocess.run(["google-chrome", "--headless=new", "--disable-gpu",
                        "--no-sandbox", "--hide-scrollbars",
                        "--window-size=1100,%d" % tall,
                        "--screenshot=" + out, "file://" + combo],
                       capture_output=True, timeout=90)
    except (OSError, subprocess.SubprocessError):
        return diff, None
    if os.path.exists(out) and os.path.getsize(out) > 3000:
        return out, None
    return diff, None
