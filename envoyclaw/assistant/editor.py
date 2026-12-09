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
    p = posixpath.normpath(path.strip().lstrip("/"))
    if (not p or p.startswith("..") or "\x00" in p or p == "."
            or any(seg.startswith(".ht") for seg in p.split("/"))
            or p.startswith(".")):
        raise EditError("path not allowed: %s" % path)
    if not p.lower().endswith(TEXT_EXT):
        raise EditError("only text files can be edited (%s)"
                        % ", ".join(TEXT_EXT))
    return p


class LocalBackend:
    def __init__(self, root):
        self.root = os.path.realpath(root)

    def _full(self, path):
        full = os.path.realpath(os.path.join(self.root, path))
        if not full.startswith(self.root + os.sep):
            raise EditError("path escapes the site directory")
        return full

    def read(self, path):
        try:
            with open(self._full(path), "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise EditError("cannot read %s: %s" % (path, type(e).__name__))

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
            raise EditError("cPanel returned HTTP %d" % e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise EditError("cPanel call failed: %s" % type(e).__name__)

    def _split(self, path):
        full = posixpath.join(self.docroot, path)
        return posixpath.dirname(full), posixpath.basename(full)

    def read(self, path):
        d, f = self._split(path)
        q = urllib.parse.urlencode({"dir": d, "file": f,
                                    "from_charset": "utf-8",
                                    "to_charset": "utf-8"})
        data = self.http(self.base + "get_file_content?" + q)
        if not data.get("status"):
            raise EditError("cPanel could not read %s" % path)
        return data["data"]["content"]

    def write(self, path, text):
        d, f = self._split(path)
        body = urllib.parse.urlencode({"dir": d, "file": f,
                                       "content": text,
                                       "from_charset": "utf-8",
                                       "to_charset": "utf-8"}).encode()
        data = self.http(self.base + "save_file_content", data=body)
        if not data.get("status"):
            raise EditError("cPanel could not save %s" % path)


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
            raise EditError("the cPanel token variable is not set on this"
                            " machine")
        return CpanelBackend(site_cfg["host"], site_cfg["user"], token,
                             site_cfg["docroot"])
    raise EditError("unknown backend for this site")


def url_ok(url, opener=None):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "EnvoyClaw-editor/0.4"})
        with (opener or urllib.request.urlopen)(req, timeout=20) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def make_diff(old, new, path):
    d = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                  "a/" + path, "b/" + path, lineterm="",
                                  n=2))
    return d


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
            raise EditError("not a valid change id")
        return os.path.join(self.dir, eid + ".json")

    def _load(self, eid):
        try:
            with open(self._file(eid), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            raise EditError("no change with id %s" % eid)

    def _save(self, rec):
        with open(self._file(rec["id"]), "w", encoding="utf-8") as f:
            json.dump(rec, f)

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
        known = ", ".join(self.sites) or "none configured"
        for hname, hurl in _known_sites(self.cfg).items():
            if self._bare(hurl) == key or self._bare(hname) == key:
                raise EditError(
                    "site '%s' is known (%s) but has no editor backend set "
                    "up; add it under config sites with a backend"
                    % (name, hurl))
        raise EditError("unknown site '%s' (known: %s)" % (name, known))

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
            return "Usage: edit <site> <path> :: <what to change>"
        site, path, instruction = m.group(1), m.group(2), m.group(3).strip()
        name, cfg = self._site(site)
        path = safe_path(path)
        if self.chain is None:
            raise EditError("no model configured to write the change")
        old = self.backend_factory(cfg).read(path)
        if len(old.encode("utf-8")) > MAX_BYTES:
            raise EditError("file is over %d bytes; too big to edit "
                            "safely in one go" % MAX_BYTES)
        new = clean_model_file(self.chain.chat([{
            "role": "user",
            "content": "Edit the file below as instructed. Reply with the "
                       "COMPLETE new file content only, no commentary, "
                       "no code fences. Change only what the instruction "
                       "needs; keep everything else byte for byte.\n\n"
                       "INSTRUCTION: %s\n\nFILE %s:\n%s"
                       % (instruction, path, old)}], max_tokens=8192))
        if old.endswith("\n") and not new.endswith("\n"):
            new += "\n"  # replies get trimmed; keep the file's ending
        if new == old:
            return "The model proposed no change. Nothing stored."
        if len(new) < len(old) * 0.5:
            raise EditError("proposed file is less than half the size of "
                            "the original; refusing as likely damage")
        eid = sha("%s%s%s" % (name, path, time.time()))[:8]
        diff = make_diff(old, new, path)
        self._save({"id": eid, "site": name, "path": path,
                    "instruction": instruction, "old_sha": sha(old),
                    "new_sha": sha(new), "old": old, "new": new,
                    "status": "pending", "created": time.time()})
        shown = "\n".join(diff)
        if len(shown) > 2800:
            shown = shown[:2800] + "\n... (diff cut; %d lines total)" % len(diff)
        return ("PREVIEW only, nothing changed on %s.\n%s\n\nChange id %s."
                " Reply 'apply %s' to make it live (backup + auto "
                "rollback on error), or ignore it to discard."
                % (name, shown, eid, eid))

    # -- 3. apply
    def apply(self, eid):
        rec = self._load(eid)
        if rec["status"] != "pending":
            raise EditError("change %s is %s, not pending"
                            % (eid, rec["status"]))
        if rec.get("kind"):
            fn = self.executors.get(rec["kind"])
            if fn is None:
                raise EditError("no executor for %s" % rec["kind"])
            try:
                out = fn(rec)
            except IOError as e:
                rec["status"] = "failed"
                self._save(rec)
                return "Change %s failed: %s" % (eid, e)
            rec["status"] = ("applied" if self.rollbackers.get(rec["kind"])
                             else "done")
            self._save(rec)
            return out
        cfg = self.sites[rec["site"]] if rec["site"] in self.sites else None
        if cfg is None:
            raise EditError("site %s is no longer configured" % rec["site"])
        be = self.backend_factory(cfg)
        live = be.read(rec["path"])
        if sha(live) != rec["old_sha"]:
            raise EditError("the live file changed since the preview; "
                            "make a new preview")
        # backup lives in the record itself (rec["old"]) and on disk
        bdir = os.path.join(self.home, "edit-backups")
        os.makedirs(bdir, exist_ok=True)
        with open(os.path.join(bdir, rec["id"] + ".orig"), "w",
                  encoding="utf-8") as f:
            f.write(live)
        try:
            be.write(rec["path"], rec["new"])
            if sha(be.read(rec["path"])) != rec["new_sha"]:
                raise EditError("written file does not match the preview")
            url = cfg.get("url")
            if url and not self.url_check(url):
                raise EditError("site did not answer 200 after the change")
        except EditError as e:
            try:
                be.write(rec["path"], live)
                back = "original restored"
            except EditError:
                back = "RESTORE FAILED, backup is in edit-backups/%s.orig" \
                    % rec["id"]
            rec["status"] = "failed"
            self._save(rec)
            return "Change %s failed (%s); %s." % (eid, e, back)
        rec["status"] = "applied"
        rec["applied"] = time.time()
        self._save(rec)
        return ("Applied %s to %s/%s and verified it. Backup kept. "
                "'rollback %s' undoes it." % (eid, rec["site"], rec["path"],
                                              eid))

    # -- 4. rollback
    def rollback(self, eid):
        rec = self._load(eid)
        if rec["status"] != "applied":
            raise EditError("change %s is %s, nothing to roll back"
                            % (eid, rec["status"]))
        if rec.get("kind"):
            fn = self.rollbackers.get(rec["kind"])
            if fn is None:
                raise EditError("%s cannot be rolled back" % rec["kind"])
            out = fn(rec)
            rec["status"] = "rolled_back"
            self._save(rec)
            return out
        be = self.backend_factory(self.sites[rec["site"]])
        if sha(be.read(rec["path"])) != rec["new_sha"]:
            raise EditError("the file changed again after this edit; "
                            "not rolling back over newer work")
        be.write(rec["path"], rec["old"])
        rec["status"] = "rolled_back"
        self._save(rec)
        return "Rolled back %s: %s/%s is as before." % (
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
        return "\n".join(out) or "No edits yet."
