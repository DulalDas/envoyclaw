"""Telegram channel: long polling with the Bot API, owner-only.

No webhook and no open port: the daemon asks Telegram for new messages
(getUpdates) and answers with sendMessage. Only Telegram user ids in
config "owner_telegram_ids" get answers; everyone else is ignored, the
same rule as the WhatsApp routes.

The bot token comes from the TELEGRAM_BOT_TOKEN environment variable
(or the file named by TELEGRAM_BOT_TOKEN_FILE), never from this repo.
Parsing is separated from transport so it is testable offline.

Standard library only.
"""

import json
import os
import time
import urllib.error
import urllib.request

API = "https://api.telegram.org/bot%s/%s"
MAX_LEN = 4096


class TelegramError(Exception):
    pass


def load_token():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    path = os.environ.get("TELEGRAM_BOT_TOKEN_FILE", "")
    if not token and path:
        with open(path, "r", encoding="utf-8") as f:
            token = f.read().strip()
    if not token:
        raise TelegramError("set TELEGRAM_BOT_TOKEN or"
                            " TELEGRAM_BOT_TOKEN_FILE")
    return token


def split_text(text, limit=MAX_LEN):
    """Split a reply into Telegram-sized chunks, preferring newlines."""
    text = text or ""
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    chunks.append(text)
    return [c for c in chunks if c.strip()] or ["(empty reply)"]


def parse_update(update):
    """Return (user_id, chat_id, text, update_id) for a private text
    message, or None for anything else (groups, media, edits)."""
    msg = update.get("message")
    if not msg:
        return None
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private" or user.get("is_bot"):
        return None
    text = msg.get("text")
    if not text or "id" not in user or "id" not in chat:
        return None
    return (user["id"], chat["id"], text, update.get("update_id"))


def is_owner(cfg, user_id):
    owners = cfg.get("owner_telegram_ids", [])
    return any(str(user_id) == str(o) for o in owners)


class TelegramClient:
    def __init__(self, token=None, timeout=40):
        self.token = token or load_token()
        self.timeout = timeout

    def call(self, method, params=None, timeout=None):
        body = json.dumps(params or {}).encode("utf-8")
        req = urllib.request.Request(
            API % (self.token, method), data=body,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(
                    req, timeout=timeout or self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            # Never echo the URL: it contains the token.
            raise TelegramError("%s: HTTP %s" % (method, e.code))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise TelegramError("%s: %s" % (method, type(e).__name__))
        if not data.get("ok"):
            raise TelegramError("%s: %s" % (method, data.get("description")))
        return data.get("result")

    def get_updates(self, offset=None, poll_seconds=25):
        params = {"timeout": poll_seconds,
                  "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=poll_seconds + 15)

    def send(self, chat_id, text):
        for chunk in split_text(text):
            self.call("sendMessage", {"chat_id": chat_id, "text": chunk,
                                      "disable_web_page_preview": True})

    def typing(self, chat_id):
        try:
            self.call("sendChatAction", {"chat_id": chat_id,
                                         "action": "typing"})
        except TelegramError:
            pass


def poll_forever(client, handler, stop=None, sleep=time.sleep):
    """Long-poll and call handler(user_id, chat_id, text) per message.
    Errors back off and retry; one bad message never stops the loop.
    A 409 means another poller holds this token, so wait longer."""
    offset = None
    backoff = 2
    while not (stop and stop.is_set()):
        try:
            updates = client.get_updates(offset)
            backoff = 2
        except TelegramError as e:
            print("[telegram poll error: %s]" % e)
            sleep(30 if "409" in str(e) else backoff)
            backoff = min(backoff * 2, 60)
            continue
        for upd in updates:
            offset = upd["update_id"] + 1
            parsed = parse_update(upd)
            if parsed is None:
                continue
            user_id, chat_id, text, _ = parsed
            try:
                handler(user_id, chat_id, text)
            except Exception as e:
                print("[telegram handler error: %s]" % type(e).__name__)
