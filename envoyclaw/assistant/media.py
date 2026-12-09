"""Image understanding and voice notes, via the owner's Gemini key.

- Images go through the OpenAI-compatible chat endpoint as a data URI
  (the same provider chain used for chat).
- Voice notes are sent to Gemini's native generateContent with inline
  audio (OGG/Opus from Telegram is accepted there) and come back as a
  transcript, which the brain then answers like a typed message.
- There is no voice reply: no free, dependable text-to-speech is
  available from standard-library code, so replies stay text.

The API key is read from the environment variable named in the first
Gemini provider of config.json; errors never echo URLs or keys.

Standard library only.
"""

import base64
import json
import os
import urllib.error
import urllib.request

NATIVE = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"


class MediaError(IOError):
    pass


QA_PROMPT = (
    "You are reviewing a screenshot of a website or app for visual and "
    "usability bugs. List only problems you can actually see: overlapping "
    "or cut-off text, broken or missing images, misaligned or overflowing "
    "elements, unreadable contrast, error messages, empty areas that "
    "look like failed loading, layout that looks broken for the apparent "
    "screen size. For each: what, where on the screen, and a likely fix "
    "if obvious. If it looks fine, say so. Do not guess at things you "
    "cannot see. Be concise. Reply in the language the user wrote in")
QA_WORDS = ("bug", "problem", "issue", "error", "wrong", "broken", "ghalat",
            "gondogol", "thik", "check", "review", "screenshot", "dekho",
            "dekh", "look", "bhul", "vul", "layout", "design", "ui")


def image_prompt(caption):
    """A caption that asks about problems gets the bug-spotting prompt;
    any other question is passed through; no caption means describe."""
    c = (caption or "").strip()
    if not c:
        return ""
    low = c.lower()
    if any(w in low for w in QA_WORDS):
        return QA_PROMPT + ". The user wrote: " + c
    return c


def describe_image(chain, data, mime, question=""):
    question = image_prompt(question)
    uri = "data:%s;base64,%s" % (mime or "image/jpeg",
                                 base64.b64encode(data).decode())
    q = question.strip() or ("Describe this image. If it contains text, "
                             "transcribe it. Be concise.")
    from ..providers import ProviderError
    try:
        return chain.chat([{"role": "user", "content": [
            {"type": "text", "text": q},
            {"type": "image_url", "image_url": {"url": uri}}]}],
            max_tokens=700)
    except ProviderError as e:
        raise MediaError("the model could not read the image: %s" % e)


def gemini_provider(cfg):
    for p in cfg.get("providers", []):
        if "generativelanguage" in p.get("base_url", ""):
            return p
    return None


def transcribe(cfg, data, mime, env=None, http=None):
    env = os.environ if env is None else env
    p = gemini_provider(cfg)
    if p is None:
        raise MediaError("voice notes need a Gemini provider in config")
    key = env.get(p.get("api_key_env", ""), "")
    if not key:
        raise MediaError("the Gemini key is not set on this machine")
    body = json.dumps({"contents": [{"parts": [
        {"text": "Transcribe this voice note exactly, in the language "
                 "spoken (Bangla stays in Bangla script or romanised as "
                 "spoken). Output only the transcript."},
        {"inline_data": {"mime_type": (mime or "audio/ogg").split(";")[0],
                         "data": base64.b64encode(data).decode()}}]}]
    }).encode()
    model = p.get("model", "gemini-2.5-flash")
    req = urllib.request.Request(NATIVE % model, data=body, headers={
        "Content-Type": "application/json", "x-goog-api-key": key})
    try:
        if http:
            out = http(req)
        else:
            with urllib.request.urlopen(req, timeout=90) as r:
                out = json.loads(r.read().decode())
        return out["candidates"][0]["content"]["parts"][0]["text"].strip()
    except urllib.error.HTTPError as e:
        raise MediaError("transcription failed: HTTP %d" % e.code)
    except (urllib.error.URLError, OSError, ValueError, KeyError,
            IndexError):
        raise MediaError("transcription failed")
