"""Inbound message queue for the Telegram poller.

The poller thread only enqueues, so it never blocks on a slow model
call. One worker thread handles the backlog strictly in arrival order.
When several short plain-chat messages from the same chat were waiting
together, they are answered as one thought; every message text is still
passed on (nothing is dropped). Commands, approvals and anything long
are never merged: each of those is handled on its own, in order.
"""

import queue
import threading

MERGE_MAX_CHARS = 200
MERGE_MAX_COUNT = 6

# A message starting with one of these is a command or an answer to an
# approval/clarification prompt, so it always stands alone.
_STANDALONE_FIRST = frozenset((
    "yes", "y", "yep", "yeah", "ha", "haan", "han", "ok", "okay", "no",
    "na", "nah", "nope", "apply", "rollback", "approve", "cancel",
    "forget", "remember", "recall", "remind", "build", "study", "vps",
    "cpanel", "flow", "login", "operate", "browse", "run", "edit", "seo",
    "audit", "commit", "revert", "deploy", "github", "monitor", "stop",
    "confirm", "reject", "deny", "revoke", "delete", "remove", "pay",
))


def mergeable(text):
    """True when this message may be answered together with its
    neighbours. Deliberately conservative."""
    from ..assistant import secretscan
    t = (text or "").strip()
    if not t or len(t) > MERGE_MAX_CHARS:
        return False
    if t.startswith("/") or "\n" in t or "code=" in t:
        return False
    if secretscan.has_secret(t):
        return False
    first = t.lower().split(None, 1)[0].strip(".,!?:;")
    return first not in _STANDALONE_FIRST


def plan(items):
    """Turn a drained backlog (list of ("text", user, chat, text) and
    other tuples) into ordered work units. Order is never changed; only
    consecutive mergeable text messages of one chat are joined."""
    units = []
    run = []

    def flush():
        if run:
            units.append(("text", run[0][1], run[0][2],
                          "\n".join(r[3] for r in run)))
            del run[:]

    for it in items:
        if it[0] == "text" and mergeable(it[3]):
            if run and (run[0][1], run[0][2]) == (it[1], it[2]) \
                    and len(run) < MERGE_MAX_COUNT:
                run.append(it)
                continue
            flush()
            run.append(it)
            continue
        flush()
        units.append(it)
    flush()
    return units


class Inbox:
    def __init__(self, on_text, on_media=None, on_callback=None):
        self.on_text = on_text
        self.on_media = on_media
        self.on_callback = on_callback
        self.q = queue.Queue()
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # Called from the poller thread: must return immediately.
    def submit_text(self, user_id, chat_id, text):
        self.q.put(("text", user_id, chat_id, text))

    def submit_media(self, *args):
        self.q.put(("media",) + tuple(args))

    def submit_callback(self, *args):
        self.q.put(("callback",) + tuple(args))

    def close(self):
        self._stop.set()
        self.q.put(None)

    def idle(self):
        return self.q.unfinished_tasks == 0

    def _run(self):
        while not self._stop.is_set():
            first = self.q.get()
            if first is None:
                self.q.task_done()
                return
            batch = [first]
            while True:
                try:
                    nxt = self.q.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self.q.task_done()
                    self._stop.set()
                    break
                batch.append(nxt)
            for unit in plan(batch):
                try:
                    self._dispatch(unit)
                except Exception as e:
                    print("[inbox handler error: %s]" % type(e).__name__)
            for _ in batch:
                self.q.task_done()

    def _dispatch(self, unit):
        kind = unit[0]
        if kind == "text":
            self.on_text(unit[1], unit[2], unit[3])
        elif kind == "media" and self.on_media:
            self.on_media(*unit[1:])
        elif kind == "callback" and self.on_callback:
            self.on_callback(*unit[1:])
