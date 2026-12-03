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

    def recall(self, query, limit=5):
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
