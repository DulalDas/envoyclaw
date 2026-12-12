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


def looks_like_secret(text):
    """A pasted OAuth redirect address (loopback + code/error), or a
    pasted key/password. Either way the message is deleted from the chat
    when Telegram allows it."""
    from ..assistant.gscconnect import looks_like_redirect
    from ..assistant import secretscan
    return looks_like_redirect(text) or secretscan.has_secret(text)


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


def parse_callback(update):
    """Return (user_id, chat_id, data, callback_id) for a button press in
    a private chat, else None."""
    cb = update.get("callback_query")
    if not cb:
        return None
    user = cb.get("from") or {}
    msg = cb.get("message") or {}
    chat = msg.get("chat") or {}
    if user.get("is_bot") or "id" not in user or "id" not in chat \
            or chat.get("type") != "private" or not cb.get("data"):
        return None
    return (user["id"], chat["id"], cb["data"], cb.get("id"))


MAX_MEDIA = 8 * 1024 * 1024


def parse_media(update):
    """Return (user_id, chat_id, kind, file_id, caption, mime, size) for
    a private photo / voice / audio / image-document message, else None.
    kind is "photo", "voice" or "image"."""
    msg = update.get("message")
    if not msg:
        return None
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private" or user.get("is_bot") \
            or "id" not in user or "id" not in chat:
        return None
    caption = msg.get("caption") or ""
    if msg.get("photo"):
        best = max(msg["photo"], key=lambda p: p.get("file_size", 0)
                   or p.get("width", 0))
        return (user["id"], chat["id"], "photo", best["file_id"], caption,
                "image/jpeg", best.get("file_size", 0))
    for key in ("voice", "audio"):
        m = msg.get(key)
        if m:
            return (user["id"], chat["id"], "voice", m["file_id"], caption,
                    m.get("mime_type", "audio/ogg"), m.get("file_size", 0))
    doc = msg.get("document")
    if doc and str(doc.get("mime_type", "")).startswith("image/"):
        return (user["id"], chat["id"], "image", doc["file_id"], caption,
                doc["mime_type"], doc.get("file_size", 0))
    return None


def is_owner(cfg, user_id):
    owners = cfg.get("owner_telegram_ids", [])
    return any(str(user_id) == str(o) for o in owners)


class TelegramClient:
    def __init__(self, token=None, timeout=40, api=None):
        self.token = token or load_token()
        self.timeout = timeout
        # api: URL template, overridden only by the offline mock server test
        self.api = api or API

    def call(self, method, params=None, timeout=None):
        body = json.dumps(params or {}).encode("utf-8")
        req = urllib.request.Request(
            self.api % (self.token, method), data=body,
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
                  "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=poll_seconds + 15)

    def send(self, chat_id, text, buttons=None):
        """Send text in Telegram-sized chunks. buttons is an optional
        list of (label, callback_data) shown under the LAST chunk."""
        chunks = split_text(text)
        for i, chunk in enumerate(chunks):
            params = {"chat_id": chat_id, "text": chunk,
                      "disable_web_page_preview": True}
            if buttons and i == len(chunks) - 1:
                params["reply_markup"] = {"inline_keyboard": [
                    [{"text": label, "callback_data": data}
                     for label, data in buttons]]}
            self._send_one(params)

    def _send_one(self, params):
        """Bold and lists render; a formatting fault never eats the reply."""
        from . import formatting
        html_params = dict(params,
                           text=formatting.to_html(params["text"]),
                           parse_mode="HTML")
        try:
            self.call("sendMessage", html_params)
            return
        except TelegramError as e:
            if "400" not in str(e):
                raise
        self.call("sendMessage", params)

    def delete_message(self, chat_id, message_id):
        """Best effort: remove a message from the chat (used for pasted
        OAuth addresses). Returns True when Telegram deleted it."""
        try:
            self.call("deleteMessage", {"chat_id": chat_id,
                                        "message_id": message_id})
            return True
        except TelegramError:
            return False

    def answer_callback(self, callback_id, text=""):
        try:
            self.call("answerCallbackQuery", {
                "callback_query_id": callback_id, "text": text[:180]})
        except TelegramError:
            pass

    def download(self, file_id):
        """Fetch a file by id. Never echoes the URL (it has the token)."""
        info = self.call("getFile", {"file_id": file_id})
        if info.get("file_size", 0) > MAX_MEDIA:
            raise TelegramError("file too large (limit %d MB)"
                                % (MAX_MEDIA // 1048576))
        url = "https://api.telegram.org/file/bot%s/%s" % (
            self.token, info["file_path"])
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read(MAX_MEDIA + 1)[:MAX_MEDIA]
        except (urllib.error.URLError, OSError) as e:
            raise TelegramError("download failed: %s" % type(e).__name__)

    def send_photo(self, chat_id, path, caption=""):
        boundary = "----ec" + os.urandom(8).hex()
        with open(path, "rb") as f:
            data = f.read()
        parts = []
        for k, v in (("chat_id", str(chat_id)), ("caption", caption[:900])):
            parts.append(("--%s\r\nContent-Disposition: form-data; "
                          "name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, k, v)).encode("utf-8"))
        parts.append(("--%s\r\nContent-Disposition: form-data; name="
                      "\"photo\"; filename=\"shot.png\"\r\nContent-Type: "
                      "image/png\r\n\r\n" % boundary).encode())
        parts.append(data)
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        req = urllib.request.Request(
            self.api % (self.token, "sendPhoto"), data=b"".join(parts),
            headers={"Content-Type":
                     "multipart/form-data; boundary=" + boundary})
        try:
            urllib.request.urlopen(req, timeout=60).read()
        except urllib.error.HTTPError as e:
            raise TelegramError("sendPhoto: HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise TelegramError("sendPhoto: %s" % type(e).__name__)

    def send_voice(self, chat_id, path, duration=0):
        boundary = "----ec" + os.urandom(8).hex()
        with open(path, "rb") as f:
            data = f.read()
        parts = []
        for k, v in (("chat_id", str(chat_id)),
                     ("duration", str(int(duration)))):
            parts.append(("--%s\r\nContent-Disposition: form-data; "
                          "name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, k, v)).encode("utf-8"))
        parts.append(("--%s\r\nContent-Disposition: form-data; name="
                      "\"voice\"; filename=\"reply.ogg\"\r\n"
                      "Content-Type: audio/ogg\r\n\r\n"
                      % boundary).encode())
        parts.append(data)
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        req = urllib.request.Request(
            self.api % (self.token, "sendVoice"), data=b"".join(parts),
            headers={"Content-Type":
                     "multipart/form-data; boundary=" + boundary})
        try:
            urllib.request.urlopen(req, timeout=60).read()
        except urllib.error.HTTPError as e:
            raise TelegramError("sendVoice: HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise TelegramError("sendVoice: %s" % type(e).__name__)

    def typing(self, chat_id):
        try:
            self.call("sendChatAction", {"chat_id": chat_id,
                                         "action": "typing"})
        except TelegramError:
            pass


class TypingKeepAlive:
    """Keep Telegram's typing indicator alive while a reply is prepared.

    Telegram clears the indicator after about 5 seconds, so it is
    re-sent every `every` seconds until the context exits (reply sent
    or error). Use as: with TypingKeepAlive(client, chat_id): work()
    """

    def __init__(self, client, chat_id, every=4.0):
        import threading
        self.client = client
        self.chat_id = chat_id
        self.every = every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            self.client.typing(self.chat_id)
            self._stop.wait(self.every)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=2)
        return False


def poll_forever(client, handler, stop=None, sleep=time.sleep,
                 media_handler=None, callback_handler=None):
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
            cbq = parse_callback(upd) if callback_handler else None
            if cbq is not None:
                try:
                    callback_handler(*cbq)
                except Exception as e:
                    print("[telegram callback error: %s]"
                          % type(e).__name__)
                continue
            parsed = parse_update(upd)
            if parsed is None:
                media = parse_media(upd) if media_handler else None
                if media is not None:
                    try:
                        media_handler(*media)
                    except Exception as e:
                        print("[telegram media error: %s]"
                              % type(e).__name__)
                continue
            user_id, chat_id, text, _ = parsed
            if looks_like_secret(text):
                # An OAuth address carries a one-time code and a pasted key
                # is a secret: remove the message from the chat right away
                # (it is already in memory to handle).
                mid = (upd.get("message") or {}).get("message_id")
                if mid is not None:
                    client.delete_message(chat_id, mid)
            try:
                handler(user_id, chat_id, text)
            except Exception as e:
                print("[telegram handler error: %s]" % type(e).__name__)
