"""Site monitor: periodic up/error checks with Telegram alerts, and a
morning briefing.

- check_all(): fetch each site's homepage, record status and time.
  A failure is confirmed by an immediate second check before anyone is
  alerted, so one blip does not page him.
- Alerts: DOWN (once, then a reminder every 3 hours), BACK UP (with how
  long it was down), SSL certificate under 14 days (once a day).
- briefing(): per-site status, 24h uptime, average speed, incidents, and
  Search Console clicks/impressions/top queries when Search Console is
  connected. It never invents numbers: anything not connected is said to
  be not connected (visitor counts need an analytics source).

State is a small JSON file in the home dir (mode 600). Standard library
only.
"""

import json
import os
import time
import urllib.parse

from . import health

HISTORY = 400  # checks kept per site
FAIL_RETRY_SECONDS = 20
REMIND_EVERY = 3 * 3600
SSL_WARN_DAYS = 14


def _day(ts, offset_min):
    return time.strftime("%Y-%m-%d", time.gmtime(ts + offset_min * 60))


def _clock(ts, offset_min):
    return time.strftime("%H:%M", time.gmtime(ts + offset_min * 60))


def _dur(secs):
    secs = int(secs)
    if secs < 90:
        return "%ds" % secs
    if secs < 5400:
        return "%d min" % (secs // 60)
    return "%.1f h" % (secs / 3600.0)


class Monitor:
    def __init__(self, home, cfg, fetch=None, cert=None, now=None,
                 sleep=None, gsc=None):
        self.home = home
        self.cfg = cfg or {}
        self.mcfg = self.cfg.get("monitor", {})
        self.fetch = fetch or health.fetch
        self.cert = cert or health.cert_days_left
        self.now = now or time.time
        self.sleep = sleep or time.sleep
        self.gsc = gsc
        self.path = os.path.join(home, "monitor_state.json")
        self.state = self._load()
        self.tz = int(self.mcfg.get("tz_offset_minutes", 330))  # IST

    # -- state
    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d.setdefault("sites", {})
        d.setdefault("extra", [])
        d.setdefault("removed", [])
        return d

    def save(self):
        try:
            fd = os.open(self.path + ".tmp",
                         os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.state, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass

    # -- which sites
    def sites(self):
        """[(name, url)] from config monitor.sites, else his known
        sites, plus ones added by chat, minus ones removed."""
        from .router import known_sites
        listed = self.mcfg.get("sites")
        if listed:
            pairs = []
            for s in listed:
                url = s if "://" in s else known_sites(self.cfg).get(
                    s.lower(), "https://" + s)
                pairs.append((urllib.parse.urlparse(url).netloc or s, url))
        else:
            seen, pairs = set(), []
            for name, url in known_sites(self.cfg).items():
                host = urllib.parse.urlparse(url).netloc
                if host in seen or "." in name:
                    continue
                seen.add(host)
                pairs.append((name, url))
        for url in self.state["extra"]:
            host = urllib.parse.urlparse(url).netloc
            if host not in [urllib.parse.urlparse(u).netloc
                            for _, u in pairs]:
                pairs.append((host, url))
        return [(n, u) for n, u in pairs if u not in self.state["removed"]]

    def add(self, url):
        url = url.strip()
        if "://" not in url:
            url = "https://" + url
        host = urllib.parse.urlparse(url).netloc
        if not host or "." not in host:
            return "That does not look like a site address."
        if url in self.state["removed"]:
            self.state["removed"].remove(url)
        if url not in self.state["extra"]:
            self.state["extra"].append(url)
        self.save()
        return "Now watching %s." % host

    def remove(self, url):
        host = urllib.parse.urlparse(
            url if "://" in url else "https://" + url).netloc
        for n, u in self.sites():
            if urllib.parse.urlparse(u).netloc == host:
                if u in self.state["extra"]:
                    self.state["extra"].remove(u)
                else:
                    self.state["removed"].append(u)
                self.save()
                return "Stopped watching %s." % host
        return "I was not watching %s." % host

    # -- one check
    def _probe(self, url):
        st, hdr, _, secs = self.fetch(url)
        if st == 0:
            return False, "no response", secs, st
        if st >= 500:
            return False, "server error %d" % st, secs, st
        if st == 404:
            return False, "homepage returns 404", secs, st
        # 401/403/429 can be bot-blocking, not an outage: not an alarm
        return True, "ok (%d)" % st, secs, st

    def check_site(self, name, url):
        """Returns (ok, reason, seconds). Confirms a failure once."""
        ok, why, secs, _ = self._probe(url)
        if not ok:
            self.sleep(FAIL_RETRY_SECONDS)
            ok2, why2, secs2, _ = self._probe(url)
            if ok2:
                return True, "recovered on retry", secs2
            return False, why2, secs2
        return True, why, secs

    def check_all(self):
        """Run every check; return the alert messages to send."""
        alerts = []
        ts = self.now()
        for name, url in self.sites():
            s = self.state["sites"].setdefault(url, {
                "up": True, "since": ts, "last_alert": 0, "history": [],
                "ssl_day": ""})
            ok, why, secs = self.check_site(name, url)
            s["history"].append([ts, 1 if ok else 0, round(secs, 2)])
            del s["history"][:-HISTORY]
            if not ok and s["up"]:
                s["up"], s["since"], s["last_alert"] = False, ts, ts
                s["why"] = why
                alerts.append("DOWN: %s (%s) %s. First failed %s IST." % (
                    name, url, why, _clock(ts, self.tz)))
            elif not ok and ts - s["last_alert"] >= REMIND_EVERY:
                s["last_alert"] = ts
                alerts.append("STILL DOWN: %s (%s) %s, down for %s." % (
                    name, url, why, _dur(ts - s["since"])))
            elif ok and not s["up"]:
                down_for = ts - s["since"]
                s["up"], s["since"] = True, ts
                alerts.append("BACK UP: %s (%s) after %s." % (
                    name, url, _dur(down_for)))
            if ok and url.startswith("https://") and \
                    s.get("ssl_day") != _day(ts, self.tz):
                s["ssl_day"] = _day(ts, self.tz)
                host = urllib.parse.urlparse(url).hostname
                days, _ = self.cert(host)
                s["ssl_days"] = days
                if days is not None and days < SSL_WARN_DAYS:
                    alerts.append("SSL: certificate for %s expires in %d "
                                  "days." % (name, days))
        self.state["last_check"] = ts
        self.save()
        return alerts

    def due(self):
        every = int(self.mcfg.get("interval_minutes", 10)) * 60
        return self.mcfg.get("enabled", True) and \
            self.now() - self.state.get("last_check", 0) >= every

    # -- briefing
    def _uptime(self, s, since):
        rows = [r for r in s["history"] if r[0] >= since]
        if not rows:
            return None, None, 0
        up = sum(r[1] for r in rows)
        times = [r[2] for r in rows if r[1]]
        avg = sum(times) / len(times) if times else None
        return 100.0 * up / len(rows), avg, len(rows) - up

    def briefing(self, fresh=True):
        ts = self.now()
        if fresh:
            self.check_all()
        lines = ["Morning briefing, %s IST" % _day(ts, self.tz)]
        problems = 0
        for name, url in self.sites():
            s = self.state["sites"].get(url)
            if not s or not s["history"]:
                lines.append("- %s: no checks yet" % name)
                continue
            pct, avg, bad = self._uptime(s, ts - 86400)
            last = s["history"][-1]
            status = "UP" if s["up"] else "DOWN since %s" % _dur(
                ts - s["since"])
            if not s["up"]:
                problems += 1
            extra = ""
            if s.get("ssl_days") is not None and s["ssl_days"] < 30:
                extra = ", SSL %d days left" % s["ssl_days"]
            lines.append("- %s: %s, %.2fs now, 24h uptime %.1f%% (%d failed "
                         "check%s), avg %.2fs%s" % (
                             name, status, last[2], pct if pct is not None
                             else 0.0, bad, "" if bad == 1 else "s",
                             avg or 0.0, extra))
        lines += self._search_console()
        lines.append("Visitors: no analytics source is connected, so I "
                     "have no visitor numbers.")
        lines.append("All sites healthy." if not problems else
                     "%d site(s) need attention." % problems)
        return "\n".join(lines)

    def _search_console(self):
        g = self.gsc
        if g is None:
            from . import gsc as gsc_mod
            if not gsc_mod.configured():
                return ["Search Console: not connected (see "
                        "docs/search-console-setup.md)."]
            g = gsc_mod.Gsc()
        out = []
        try:
            known = g.sites()
        except IOError as e:
            return ["Search Console: could not read (%s)." % e]
        from . import gsc as gsc_mod
        for name, url in self.sites():
            site = gsc_mod.resolve_site(known, name) or \
                gsc_mod.resolve_site(known, urllib.parse.urlparse(url)
                                     .netloc)
            if not site:
                continue
            try:
                rows = g.query(site, dimensions=("query",), days=7,
                               limit=50)
            except IOError:
                continue
            if not rows:
                out.append("- %s: no search data in the last 7 days" % name)
                continue
            clicks = sum(r["clicks"] for r in rows)
            imps = sum(r["impressions"] for r in rows)
            top = sorted(rows, key=lambda r: -r["clicks"])[:3]
            out.append("- %s (7 days, top queries only): %d clicks, %d "
                       "impressions; top: %s" % (
                           name, clicks, imps, "; ".join(
                               "%s (%d)" % (r["keys"][0] if "keys" in r
                                            else r.get("query", "?"),
                                            r["clicks"]) for r in top)))
        return ["Search Console:"] + out if out else \
            ["Search Console: connected, no matching properties."]

    def briefing_due(self):
        hh, _, mm = str(self.mcfg.get("briefing_time", "08:00")).partition(
            ":")
        ts = self.now()
        local = time.gmtime(ts + self.tz * 60)
        past = (local.tm_hour, local.tm_min) >= (int(hh), int(mm or 0))
        return self.mcfg.get("briefing", True) and past and \
            self.state.get("last_briefing") != _day(ts, self.tz)

    def mark_briefing(self):
        self.state["last_briefing"] = _day(self.now(), self.tz)
        self.save()

    def status(self):
        lines = ["Watching %d sites:" % len(self.sites())]
        for name, url in self.sites():
            s = self.state["sites"].get(url)
            if not s or not s["history"]:
                lines.append("- %s: not checked yet" % name)
                continue
            last = s["history"][-1]
            lines.append("- %s: %s (%.2fs, checked %s ago)" % (
                name, "UP" if s["up"] else "DOWN", last[2],
                _dur(self.now() - last[0])))
        return "\n".join(lines)
