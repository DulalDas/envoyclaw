"""Memory: the assistant remembers the owner in plain Markdown files.

Files live in <home>/memory/, one per topic (people.md, preferences.md,
projects.md, or anything the agent creates). They are the owner's data:
readable, editable, and portable with any text editor. recall() is a
deliberately simple keyword search - honest and dependency-free. If an
owner outgrows it they can point a skill at a vector database; the core
never requires one.

Standard library only.
"""

import os
import re
import sqlite3
import time


class Memory:
    def __init__(self, home):
        self.dir = os.path.join(home, "memory")
        os.makedirs(self.dir, exist_ok=True)

    def remember(self, topic, text):
        """Append a dated note to memory/<topic>.md."""
        topic = re.sub(r"[^a-z0-9_-]", "-", topic.lower()) or "notes"
        path = os.path.join(self.dir, topic + ".md")
        is_new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if is_new:
                f.write("# %s\n\n" % topic.replace("-", " ").title())
            date = time.strftime("%Y-%m-%d")
            f.write("- (%s) %s\n" % (date, text.strip()))
        return path

    # -- ranked search (SQLite FTS5, stdlib) ---------------------------------

    def _fts(self):
        """Open the FTS5 index and bring it up to date with the files.
        Raises sqlite3.Error when FTS5 is not available."""
        path = os.path.join(os.path.dirname(self.dir), "memory_index.db")
        db = sqlite3.connect(path, timeout=10)
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS lines USING fts5("
                   "name UNINDEXED, line, tokenize='unicode61')")
        db.execute("CREATE TABLE IF NOT EXISTS files (name TEXT PRIMARY KEY,"
                   " mtime REAL, size INTEGER)")
        known = {r[0]: (r[1], r[2]) for r in
                 db.execute("SELECT name, mtime, size FROM files")}
        present = set()
        for name in os.listdir(self.dir):
            if not name.endswith(".md"):
                continue
            present.add(name)
            fp = os.path.join(self.dir, name)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            if known.get(name) == (st.st_mtime, st.st_size):
                continue
            db.execute("DELETE FROM lines WHERE name=?", (name,))
            with open(fp, "r", encoding="utf-8") as f:
                rows = [(name, ln.strip()) for ln in f.read().splitlines()
                        if ln.strip() and not ln.startswith("#")]
            db.executemany("INSERT INTO lines (name, line) VALUES (?,?)",
                           rows)
            db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)",
                       (name, st.st_mtime, st.st_size))
        for gone in set(known) - present:
            db.execute("DELETE FROM lines WHERE name=?", (gone,))
            db.execute("DELETE FROM files WHERE name=?", (gone,))
        db.commit()
        return db

    def search(self, query, limit=5):
        """BM25-ranked lines across memory. Falls back to recall()'s
        keyword scoring when FTS5 is unavailable."""
        terms = [t.lower() for t in re.findall(r"[a-zA-Z0-9]+", query)
                 if len(t) > 2]
        if not terms:
            return []
        try:
            db = self._fts()
            try:
                match = " OR ".join('"%s"' % t for t in terms)
                rows = db.execute(
                    "SELECT name, line FROM lines WHERE lines MATCH ?"
                    " ORDER BY bm25(lines) LIMIT ?",
                    (match, limit)).fetchall()
            finally:
                db.close()
            return ["%s: %s" % (n, l) for n, l in rows]
        except sqlite3.Error:
            return self._recall_keywords(query, limit)

    def dedupe(self):
        """Remove exact duplicate note lines (same text, any date) within
        each memory file. Keeps the first copy. Returns lines removed."""
        removed = 0
        for name in os.listdir(self.dir):
            if not name.endswith(".md"):
                continue
            path = os.path.join(self.dir, name)
            with open(path, "r", encoding="utf-8") as f:
                lines = f.read().split("\n")
            seen, out = set(), []
            for ln in lines:
                key = re.sub(r"^- \(\d{4}-\d\d-\d\d\)\s*", "", ln.strip())
                key = key.lower()
                if ln.startswith("- (") and key in seen:
                    removed += 1
                    continue
                if ln.startswith("- ("):
                    seen.add(key)
                out.append(ln)
            if len(out) != len(lines):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(out))
        return removed

    def recall(self, query, limit=5):
        """Ranked recall (FTS5 when available, keyword scoring otherwise)."""
        return self.search(query, limit=limit)

    def _recall_keywords(self, query, limit=5):
        """Return the most relevant lines across memory files.

        Scoring: count of distinct query terms present in the line,
        then recency of the file. Simple, predictable, good enough for
        a personal memory store.
        """
        terms = [t.lower() for t in re.findall(r"[a-zA-Z0-9]+", query)
                 if len(t) > 2]
        if not terms:
            return []
        hits = []
        for name in os.listdir(self.dir):
            if not name.endswith(".md"):
                continue
            path = os.path.join(self.dir, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            mtime = os.path.getmtime(path)
            for line in lines:
                low = line.lower()
                score = sum(1 for t in terms if t in low)
                if score:
                    hits.append((score, mtime, name, line.strip()))
        hits.sort(key=lambda h: (-h[0], -h[1]))
        return ["%s: %s" % (name, line) for _, _, name, line in hits[:limit]]

    def topics(self):
        return sorted(n[:-3] for n in os.listdir(self.dir)
                      if n.endswith(".md"))
