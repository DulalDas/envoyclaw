"""Sub-agent capability registry: the boss/sub-agent seam.

The brain is the boss: it reads an owner message, picks a capability and
hands it the argument. Each capability is a small sub-agent (a function
with one job, a name and a read/write flag). New batches add entries
here instead of growing the brain.

Rules the boss enforces:
- A capability marked writes=True never runs from a bare message. It
  runs only when its guard accepts the argument (the site editor's
  `apply <id>` needs an id that a stored preview produced).
- A capability that raises IOError-style errors returns a plain
  "<name> could not run: reason" reply; it never kills the daemon.

Standard library only.
"""

from collections import OrderedDict


class Reply(str):
    """Text reply that can also carry a photo path for the channel."""

    def __new__(cls, text, photo=None, voice=False):
        obj = str.__new__(cls, text)
        obj.photo = photo
        obj.voice = voice
        return obj


class Capability:
    def __init__(self, name, summary, handler, writes=False, guard=None):
        self.name = name
        self.summary = summary
        self.handler = handler  # fn(arg: str) -> str
        self.writes = writes
        # A writes capability runs only when guard(arg) is true, e.g.
        # the argument names a stored, previewed change. No guard: never.
        self.guard = guard


class Registry:
    def __init__(self):
        self._caps = OrderedDict()

    def register(self, cap):
        self._caps[cap.name] = cap

    def get(self, name):
        return self._caps.get(name)

    def names(self):
        return list(self._caps)

    def route(self, text):
        """Return (capability, arg) when text starts with a registered
        name followed by a space or end, else (None, None)."""
        low = text.lower()
        for name, cap in self._caps.items():
            if low == name or low.startswith(name + " "):
                return cap, text[len(name):].strip()
        return None, None

    def help_lines(self):
        return ["- %s: %s" % (c.name, c.summary) for c in self._caps.values()]
