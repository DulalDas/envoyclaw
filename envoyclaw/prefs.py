"""Preference learner: habits the owner shows, saved where he can read them.

Detected from his own messages, no model needed:
- explicit statements: "I prefer ...", "always ...", "ami ... pochondo kori"
- language: mostly Bengali script, Banglish, or English (after enough
  messages to be sure)
- answers he gave to a clarifying question (so it never asks twice)

Everything lands in the `prefs` table of learning.db and is mirrored to
<home>/profile.md, a plain file he can open and edit. Deleting a line with
"forget pref <id>" turns it off. Preferences are put into prompts as
hints, never as hard rules.

Standard library only.
"""

import os
import re
import time
import uuid

from .learning import jaccard

PREFS_SCHEMA = """
CREATE TABLE IF NOT EXISTS prefs (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lang_counts (
    lang TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0
);
"""

EXPLICIT = [
    re.compile(r"(?i)\bi (?:really )?(?:prefer|like|want|love)\s+(.{4,120})"),
    re.compile(r"(?i)\balways\s+(.{4,120})"),
    re.compile(r"(?i)\bnever\s+(.{4,120})"),
    re.compile(r"(?i)\bami\s+(.{3,100}?)\s+(?:pochondo|pasand|chai\b)"),
    re.compile(r"(?i)\bprefer\s+(.{4,120})"),
]
BANGLISH = set("ami tumi koro korbo dao dau ache nai ta ki keno kemon "
               "thik bhai bro eta ota ekta kore hobe hoye jabe lagbe "
               "chai bolo dekho kar".split())


def classify_language(text):
    if re.search(r"[\u0980-\u09ff]", text):
        return "bengali"
    words = re.findall(r"[a-zA-Z]+", text.lower())
    if words and sum(1 for w in words if w in BANGLISH) >= 1 \
            and len(words) >= 2:
        return "banglish"
    return "english"


class Prefs:
    def __init__(self, store):
        self.store = store
        self.home = store.home
        store.db.executescript(PREFS_SCHEMA)
        store.db.commit()

    def _upsert(self, kind, key, value):
        db = self.store.db
        for row in db.execute("SELECT * FROM prefs WHERE active=1 AND kind=?",
                              (kind,)):
            if row["key"] == key and (kind == "language" or
                                      jaccard(row["value"], value) >= 0.7):
                db.execute("UPDATE prefs SET count=count+1, ts=?, value=?"
                           " WHERE id=?", (time.time(), value, row["id"]))
                db.commit()
                return row["id"]
        pid = uuid.uuid4().hex[:6]
        db.execute("INSERT INTO prefs (id, ts, kind, key, value)"
                   " VALUES (?,?,?,?,?)",
                   (pid, time.time(), kind, key[:80], value[:300]))
        db.commit()
        return pid

    def observe(self, text):
        """Look at one owner message. Returns ids of prefs touched."""
        from .assistant import secretscan
        text = secretscan.redact(text or "").strip()
        if len(text) < 3 or text.startswith("/"):
            return []
        touched = []
        for rx in EXPLICIT:
            m = rx.search(text)
            if m:
                value = m.group(0).strip().rstrip(".!?")
                touched.append(self._upsert("stated", "stated", value))
                break
        lang = classify_language(text)
        db = self.store.db
        db.execute("INSERT OR IGNORE INTO lang_counts (lang, n) VALUES (?,0)",
                   (lang,))
        db.execute("UPDATE lang_counts SET n=n+1 WHERE lang=?", (lang,))
        db.commit()
        counts = {r["lang"]: r["n"] for r in
                  db.execute("SELECT lang, n FROM lang_counts")}
        total = sum(counts.values())
        if total >= 5:
            top, n = max(counts.items(), key=lambda kv: kv[1])
            if n / float(total) >= 0.6:
                touched.append(self._upsert(
                    "language", "language",
                    "writes mostly in %s (%d of %d messages); reply in the "
                    "same style" % (top, n, total)))
        if touched:
            self.write_profile()
        return touched

    def remember_answer(self, question, answer):
        """He answered a clarifying question: keep it so it is not asked
        again."""
        pid = self._upsert("answer", question[:80],
                           "%s -> %s" % (question[:100], answer[:150]))
        self.write_profile()
        return pid

    def known_answer(self, question):
        best = None
        for row in self.store.db.execute(
                "SELECT * FROM prefs WHERE active=1 AND kind='answer'"):
            if jaccard(row["key"], question) >= 0.6:
                best = row["value"].split(" -> ", 1)[-1]
        return best

    def list(self):
        return [dict(r) for r in self.store.db.execute(
            "SELECT * FROM prefs WHERE active=1 ORDER BY ts DESC")]

    def forget(self, pref_id):
        cur = self.store.db.execute(
            "UPDATE prefs SET active=0 WHERE id=? AND active=1", (pref_id,))
        self.store.db.commit()
        self.write_profile()
        return cur.rowcount > 0

    def block(self):
        rows = self.list()[:8]
        if not rows:
            return ""
        return ("\n\nWhat you have learned about the owner's habits (hints,"
                " not orders):\n" + "\n".join("- " + r["value"] for r in rows))

    def write_profile(self):
        path = os.path.join(self.home, "profile.md")
        lines = ["# Owner profile (learned by EnvoyClaw)", "",
                 "Edit or delete freely. Remove a line here and it is only a",
                 "file change; use `forget pref <id>` to switch one off.", ""]
        for r in self.list():
            lines.append("- [%s] (%s, seen %d) %s" % (
                r["id"], r["kind"], r["count"], r["value"]))
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return path
