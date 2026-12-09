"""Hosting administration: a VPS over SSH and cPanel over its UAPI.

Same safety model for both:
- credentials only from config / environment (ssh key path, cPanel API
  token env var). Nothing is invented, nothing is echoed.
- READ actions (status, logs, disk, lists) run at once.
- CHANGES are queued as a preview with an id; they run only on
  `<vps|cpanel> confirm <id>` (his explicit OK).
- DESTRUCTIVE changes (delete, remove, purge, overwrite) are refused until
  a backup of that host was recorded in the last 24 hours with
  `<vps|cpanel> backup <alias>`.
- some commands are never run (reboot, shutdown, mkfs, dd, rm -rf /,
  fork bombs, passwd, user deletion, firewall flush).

Standard library only.
"""

import json
import os
import re
import shlex
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BACKUP_MAX_AGE = 86400


class AdminError(IOError):
    pass


class Pending:
    """Queued changes awaiting `confirm <id>` (in memory; a restart
    drops them, which is the safe direction)."""

    def __init__(self):
        self.items = {}

    def add(self, kind, payload, preview):
        pid = uuid.uuid4().hex[:5]
        self.items[pid] = {"kind": kind, "payload": payload,
                           "preview": preview, "ts": time.time()}
        return pid

    def take(self, pid):
        it = self.items.pop(pid, None)
        if it is None or time.time() - it["ts"] > 3600:
            return None
        return it


class Backups:
    def __init__(self, home):
        self.path = os.path.join(home, "hostadmin_backups.json")

    def _load(self):
        try:
            with open(self.path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def record(self, key, note):
        d = self._load()
        d[key] = {"ts": time.time(), "note": note}
        with open(self.path, "w") as f:
            json.dump(d, f)

    def fresh(self, key, now=None):
        b = self._load().get(key)
        return bool(b) and (now or time.time()) - b["ts"] < BACKUP_MAX_AGE


# ---------------------------------------------------------------- VPS

NEVER = re.compile(
    r"(?i)(\breboot\b|\bshutdown\b|\bhalt\b|\bpoweroff\b|\bmkfs|\bdd\s+if="
    r"|rm\s+-[a-z]*r[a-z]*f?\s+/(\s|$|\*)|:\(\)\s*\{|\bpasswd\b|\buserdel\b"
    r"|iptables\s+-F|ufw\s+(disable|reset)|chmod\s+-R\s+777\s+/\s*$"
    r"|>\s*/dev/sd|\bfdisk\b|\bparted\b|curl[^|]*\|\s*(ba)?sh"
    r"|wget[^|]*\|\s*(ba)?sh)")
DESTRUCTIVE = re.compile(
    r"(?i)(\brm\b|\bunlink\b|\btruncate\b|\bshred\b|apt(-get)?\s+"
    r"(remove|purge|autoremove)|\byum\s+remove|\bdnf\s+remove|"
    r"systemctl\s+(disable|mask)|\bdrop\s+(database|table)|"
    r"\bmv\b[^;&|]*\s/etc/|\bkill(all)?\s+-9|[^>]>\s*/(etc|var|home)/)")
READ_ONLY = re.compile(
    r"^(uptime|df -h|free -m|who|w|hostname|uname -a|date|"
    r"systemctl (status|is-active|is-enabled|list-units --failed) ?[\w.@-]*|"
    r"journalctl -u [\w.@-]+ -n \d+ --no-pager|crontab -l|ls [\w./-]+|"
    r"tail -n \d+ [\w./-]+|du -sh [\w./-]+|ps aux --sort=-%mem|"
    r"ss -tlnp|apt list --upgradable|cat /etc/os-release)$")
SERVICE = re.compile(r"^[\w.@-]{1,60}$")


class Vps:
    """`ssh` is the only transport; the key comes from config."""

    def __init__(self, home, cfg, pending=None, run=None):
        self.home = home
        self.hosts = cfg.get("vps_hosts", {})
        self.pending = pending or Pending()
        self.backups = Backups(home)
        self.run = run or self._ssh

    def _host(self, alias):
        for n, h in self.hosts.items():
            if n.lower() == alias.lower():
                return n, h
        raise AdminError("unknown VPS '%s' (configured: %s)" % (
            alias, ", ".join(self.hosts) or "none; add vps_hosts to "
            "config.json"))

    def _ssh(self, host, command, timeout=60):
        key = host.get("key_path")
        if not key or not os.path.exists(key):
            raise AdminError("ssh key_path is not set or missing")
        cmd = ["ssh", "-i", key, "-o", "BatchMode=yes",
               "-o", "StrictHostKeyChecking=yes",
               "-o", "ConnectTimeout=15", "-p", str(host.get("port", 22)),
               "%s@%s" % (host["user"], host["host"]), command]
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise AdminError("ssh failed: %s" % type(e).__name__)
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        return p.returncode, out

    def _exec(self, alias, command):
        _, host = self._host(alias)
        rc, out = self.run(host, command)
        out = out.strip()
        return "$ %s (exit %d)\n%s" % (command, rc, out[-2500:])

    def check(self, command):
        """Classify: ('never'|'read'|'destructive'|'change', why)."""
        c = command.strip()
        if not c or "\n" in c:
            return "never", "one single-line command only"
        if NEVER.search(c):
            return "never", "this command is never run"
        if READ_ONLY.match(c):
            return "read", ""
        if DESTRUCTIVE.search(c):
            return "destructive", ""
        return "change", ""

    def handle(self, arg):
        parts = arg.split(None, 2)
        if not parts:
            return ("vps <host> health | status <service> | logs "
                    "<service> [n] | cron | disk | backup <path> | run "
                    "<command>; vps confirm <id>")
        if parts[0] == "confirm":
            return self.confirm(parts[1] if len(parts) > 1 else "")
        alias = parts[0]
        self._host(alias)
        sub = parts[1] if len(parts) > 1 else "health"
        rest = parts[2] if len(parts) > 2 else ""
        if sub == "health":
            return "\n\n".join(self._exec(alias, c) for c in
                               ("uptime", "df -h", "free -m",
                                "systemctl list-units --failed"))
        if sub == "disk":
            return self._exec(alias, "df -h")
        if sub == "cron":
            return self._exec(alias, "crontab -l")
        if sub in ("status", "logs"):
            svc, _, n = rest.partition(" ")
            if not SERVICE.match(svc or ""):
                raise AdminError("give a service name")
            if sub == "status":
                return self._exec(alias, "systemctl status " + svc)
            n = int(n) if n.strip().isdigit() else 50
            return self._exec(alias, "journalctl -u %s -n %d --no-pager"
                              % (svc, min(n, 300)))
        if sub == "backup":
            return self._backup(alias, rest)
        if sub == "run":
            return self._run_or_queue(alias, rest)
        raise AdminError("unknown vps command '%s'" % sub)

    def _backup(self, alias, path):
        if not re.match(r"^/[\w./-]{1,120}$", path or "") or ".." in path:
            raise AdminError("give an absolute path to back up, e.g. "
                             "/etc/nginx")
        name = "envoyclaw-backup-%d.tar.gz" % int(time.time())
        out = self._exec(alias, "mkdir -p ~/envoyclaw-backups && tar czf "
                         "~/envoyclaw-backups/%s %s" % (name,
                                                       shlex.quote(path)))
        if "(exit 0)" not in out:
            raise AdminError("backup failed:\n" + out)
        self.backups.record("vps:" + alias.lower(),
                            "%s -> ~/envoyclaw-backups/%s" % (path, name))
        return "Backup saved on %s: ~/envoyclaw-backups/%s" % (alias, name)

    def _run_or_queue(self, alias, command):
        kind, why = self.check(command)
        if kind == "never":
            raise AdminError("refused: " + why)
        if kind == "read":
            return self._exec(alias, command)
        if kind == "destructive" and not self.backups.fresh(
                "vps:" + alias.lower()):
            raise AdminError(
                "destructive command: no backup of %s in the last 24h. "
                "Run 'vps %s backup <path>' first." % (alias, alias))
        pid = self.pending.add("vps", {"alias": alias, "cmd": command},
                               command)
        return ("PREVIEW on %s (%s):\n  %s\nReply 'vps confirm %s' to "
                "run it." % (alias, kind, command, pid))

    def restart_service(self, svc, alias=None):
        """Restart one service now, after the owner's yes. Real output."""
        if not SERVICE.match(svc or ""):
            raise AdminError("service name looks wrong")
        alias = alias or next(iter(self.hosts), "")
        self._host(alias)
        return self._exec(alias, "systemctl restart %s" % svc)

    def confirm(self, pid):
        it = self.pending.take(pid.strip())
        if it is None or it["kind"] != "vps":
            raise AdminError("no pending vps change with that id (they "
                             "expire after an hour)")
        p = it["payload"]
        kind, why = self.check(p["cmd"])  # re-check at run time
        if kind == "never" or (kind == "destructive" and not
                               self.backups.fresh("vps:" + p["alias"]
                                                  .lower())):
            raise AdminError("refused at run time")
        return self._exec(p["alias"], p["cmd"])


# ------------------------------------------------------------- cPanel

READ_FUNCS = re.compile(r"^(list|get|count|stat|fetch|read|show|check|"
                        r"has|quota|usage|domains_data)", re.I)
DESTRUCTIVE_FUNCS = re.compile(r"(delete|remove|purge|drop|truncate|"
                               r"revoke|disable|suspend|empty)", re.I)
IDENT = re.compile(r"^[A-Za-z0-9_]{1,40}$")


class Cpanel:
    """UAPI over HTTPS with an API token: Authorization: cpanel user:token.
    Modules include Fileman, Cron, Mysql, SubDomain, DomainInfo, Email."""

    def __init__(self, home, cfg, pending=None, opener=None):
        self.home = home
        self.sites = cfg.get("cpanel_sites", {})
        self.env = os.environ
        self.pending = pending or Pending()
        self.backups = Backups(home)
        self.opener = opener or self._open

    def _site(self, alias):
        for n, s in self.sites.items():
            if n.lower() == alias.lower():
                return n, s
        raise AdminError("unknown cPanel '%s' (configured: %s)" % (
            alias, ", ".join(self.sites) or "none; add cpanel_sites to "
            "config.json"))

    def _open(self, req):
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=40,
                                        context=ctx) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise AdminError("cPanel said HTTP %d" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise AdminError("cannot reach cPanel: %s" % type(
                getattr(e, "reason", e)).__name__)

    def call(self, alias, module, func, params):
        name, s = self._site(alias)
        token = self.env.get(s.get("token_env", ""), "")
        if not token:
            raise AdminError("the API token variable for %s is not set "
                             "on this machine" % name)
        if not (IDENT.match(module) and IDENT.match(func)):
            raise AdminError("bad module or function name")
        url = "%s://%s:%d/execute/%s/%s?%s" % (
            s.get("scheme", "https"), s["host"], s.get("port", 2083),
            module, func, urllib.parse.urlencode(params))
        req = urllib.request.Request(url, headers={
            "Authorization": "cpanel %s:%s" % (s["user"], token)})
        raw = self.opener(req)
        try:
            data = json.loads(raw)
        except ValueError:
            raise AdminError("cPanel returned something that is not UAPI "
                             "JSON (wrong host/port?)")
        if data.get("status") != 1:
            errs = "; ".join(data.get("errors") or ["unknown error"])
            raise AdminError("cPanel error: " + errs[:300])
        return data.get("data")

    def kind(self, func):
        if DESTRUCTIVE_FUNCS.search(func):
            return "destructive"
        return "read" if READ_FUNCS.match(func) else "change"

    def handle(self, arg):
        parts = arg.split()
        if not parts:
            return ("cpanel <site> <Module> <function> [k=v ...] | "
                    "backup <site> | confirm <id>. Examples: cpanel main "
                    "Cron list_cron | cpanel main Mysql list_databases | "
                    "cpanel main SubDomain addsubdomain domain=blog "
                    "rootdomain=example.com dir=blog")
        if parts[0] == "confirm":
            return self.confirm(parts[1] if len(parts) > 1 else "")
        if parts[0] == "backup" and len(parts) > 1:
            return self._backup(parts[1])
        if len(parts) < 3:
            raise AdminError("usage: cpanel <site> <Module> <function> "
                             "[k=v ...]")
        alias, module, func = parts[0], parts[1], parts[2]
        params = {}
        for kv in parts[3:]:
            if "=" in kv:
                k, _, v = kv.partition("=")
                params[k] = v
        self._site(alias)
        kind = self.kind(func)
        if kind == "read":
            return self._show(self.call(alias, module, func, params))
        if kind == "destructive" and not self.backups.fresh(
                "cpanel:" + alias.lower()):
            raise AdminError(
                "%s::%s deletes things and there is no backup of %s in "
                "the last 24h. Run 'cpanel backup %s' first." % (
                    module, func, alias, alias))
        pid = self.pending.add("cpanel", {
            "alias": alias, "module": module, "func": func,
            "params": params}, "%s::%s" % (module, func))
        return ("PREVIEW on %s (%s): %s::%s %s\nReply 'cpanel confirm %s' "
                "to run it." % (alias, kind, module, func,
                                json.dumps(params), pid))

    def confirm(self, pid):
        it = self.pending.take(pid.strip())
        if it is None or it["kind"] != "cpanel":
            raise AdminError("no pending cpanel change with that id "
                             "(they expire after an hour)")
        p = it["payload"]
        if self.kind(p["func"]) == "destructive" and not \
                self.backups.fresh("cpanel:" + p["alias"].lower()):
            raise AdminError("refused at run time: no fresh backup")
        return "Done.\n" + self._show(self.call(
            p["alias"], p["module"], p["func"], p["params"]))

    def _backup(self, alias):
        self.call(alias, "Backup", "fullbackup_to_homedir", {})
        self.backups.record("cpanel:" + alias.lower(),
                            "full backup to home directory")
        return ("Full backup started for %s (cPanel builds it in the "
                "background; it appears in the home directory)." % alias)

    @staticmethod
    def _show(data):
        text = json.dumps(data, indent=1, ensure_ascii=False)
        return text[:2800] + (" ..." if len(text) > 2800 else "")
