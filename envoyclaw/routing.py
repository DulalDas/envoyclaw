"""Smart model routing and quota tracking.

Every model call is recorded (provider, task kind, ok, latency, HTTP
code) in learning.db. The provider chain then:

- tries the provider that has been succeeding for this kind of task
  first (success rate over 7 days, bucketed so one bad call does not
  reshuffle the chain),
- puts a provider that just hit HTTP 429, or that used up its configured
  `daily_limit`, at the back for a cooldown,
- never removes a provider: the configured chain is still the fallback.

`usage` shows today's calls per provider; `warnings()` says which
provider is near its configured daily_limit. No limit numbers are
invented: a provider has a limit only if config.json gives it one
("daily_limit": N on the provider entry).

Standard library only.
"""

import re
import time

from .learning import LearningStore

STATS_SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'general',
    ok INTEGER NOT NULL,
    latency_ms INTEGER,
    code INTEGER
);
CREATE INDEX IF NOT EXISTS idx_pstats ON provider_stats(provider, ts);
"""

COOLDOWN = 120          # seconds a 429 keeps a provider at the back
WINDOW = 7 * 86400
MIN_SAMPLES = 5


def code_of(err):
    m = re.search(r"HTTP (\d{3})", str(err))
    return int(m.group(1)) if m else None


def day_start(now):
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


class ProviderStats:
    def __init__(self, store, limits=None):
        self.store = store
        self.limits = dict(limits or {})  # provider name -> daily_limit
        store.db.executescript(STATS_SCHEMA)
        store.db.commit()

    def record(self, provider, kind, ok, latency_ms=None, code=None):
        self.store.db.execute(
            "INSERT INTO provider_stats (ts, provider, kind, ok, latency_ms,"
            " code) VALUES (?,?,?,?,?,?)",
            (time.time(), provider, kind or "general", 1 if ok else 0,
             latency_ms, code))
        self.store.db.commit()

    def _rate(self, provider, kind, now):
        db = self.store.db
        for k in (kind, None):
            q = ("SELECT COUNT(*) n, COALESCE(SUM(ok),0) s FROM provider_stats"
                 " WHERE provider=? AND ts>?")
            args = [provider, now - WINDOW]
            if k:
                q += " AND kind=?"
                args.append(k)
            row = db.execute(q, args).fetchone()
            if row["n"] >= MIN_SAMPLES:
                return (row["s"] + 1.0) / (row["n"] + 2.0)
        return 0.5  # not enough data: neutral, keeps configured order

    def cooling(self, provider, now=None):
        now = now or time.time()
        row = self.store.db.execute(
            "SELECT 1 FROM provider_stats WHERE provider=? AND code=429"
            " AND ts>? LIMIT 1", (provider, now - COOLDOWN)).fetchone()
        if row:
            return True
        limit = self.limits.get(provider)
        if limit:
            return self.used_today(provider, now) >= limit
        return False

    def used_today(self, provider, now=None):
        now = now or time.time()
        return self.store.db.execute(
            "SELECT COUNT(*) FROM provider_stats WHERE provider=? AND ts>=?",
            (provider, day_start(now))).fetchone()[0]

    def rank(self, providers, kind=None, now=None):
        """Reorder providers: cooling last, then better success first,
        ties keep the configured order."""
        now = now or time.time()
        scored = []
        for i, p in enumerate(providers):
            bucket = round(self._rate(p.name, kind, now) * 5)
            scored.append((self.cooling(p.name, now), -bucket, i, p))
        scored.sort(key=lambda t: t[:3])
        return [t[3] for t in scored]

    def usage(self, names=None, now=None):
        now = now or time.time()
        rows = self.store.db.execute(
            "SELECT provider, COUNT(*) n, COALESCE(SUM(ok),0) s,"
            " COALESCE(SUM(code=429),0) r, AVG(latency_ms) lat"
            " FROM provider_stats WHERE ts>=? GROUP BY provider",
            (day_start(now),)).fetchall()
        out = {r["provider"]: {"calls": r["n"], "ok": r["s"],
                               "rate_limited": r["r"],
                               "avg_ms": int(r["lat"] or 0)} for r in rows}
        for n in (names or []):
            out.setdefault(n, {"calls": 0, "ok": 0, "rate_limited": 0,
                               "avg_ms": 0})
        for n, d in out.items():
            d["limit"] = self.limits.get(n)
        return out

    def warnings(self, threshold=0.8, now=None):
        """Providers at or over `threshold` of their configured limit."""
        out = []
        for name, limit in self.limits.items():
            if not limit:
                continue
            used = self.used_today(name, now)
            if used >= threshold * limit:
                out.append((name, used, limit))
        return out

    def week_summary(self, now=None):
        now = now or time.time()
        rows = self.store.db.execute(
            "SELECT provider, COUNT(*) n, COALESCE(SUM(ok),0) s"
            " FROM provider_stats WHERE ts>? GROUP BY provider",
            (now - WINDOW,)).fetchall()
        return {r["provider"]: (r["s"], r["n"]) for r in rows}


def format_usage(usage):
    if not usage:
        return "No model calls recorded today."
    lines = []
    for name, d in sorted(usage.items()):
        lim = " of %d" % d["limit"] if d.get("limit") else ""
        lines.append("%s: %d call(s)%s today, %d ok, %d rate-limited, "
                     "avg %d ms" % (name, d["calls"], lim, d["ok"],
                                    d["rate_limited"], d["avg_ms"]))
    return "\n".join(lines)


def attach(chain, home, provider_cfgs=None):
    """Hook a ProviderChain up to the stats store. Safe to call twice."""
    if getattr(chain, "stats", None) is not None:
        return chain.stats
    limits = {c.get("name"): c.get("daily_limit")
              for c in (provider_cfgs or []) if c.get("daily_limit")}
    stats = ProviderStats(LearningStore(home), limits)
    chain.stats = stats
    return stats
