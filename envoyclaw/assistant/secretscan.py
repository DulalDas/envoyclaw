"""A secret pasted into the chat: notice it, never store it, tell him.

People paste API keys and passwords into chat by mistake. Nothing that
looks like a live secret may reach the chat history, the run log, the
preference table, memory or a model: every stored copy goes through
redact() first, and the brain answers a paste with one fixed warning
that tells him to revoke it and use the secret link instead.

The warning is fixed text, never model text, so it can never come out
garbled. The pasted Telegram message is deleted by the poller when
Telegram allows it.

Pure functions, standard library only.
"""

import re

WARNING = (
    "ওটা চ্যাটে দিও না, key বাতিল (revoke) করে secret link দিয়ে দাও। "
    "চ্যাটে রাখা key unsafe, এখনই সেই key টা revoke করো। তারপর "
    "'secret GROQ_API_KEY' এর মতো লিখলে একবারের link দেব, ওখানে paste করো।",
    "ওটা চ্যাটে দিও না, key বাতিল (revoke) করে secret link দিয়ে দাও। চ্যাটে রাখা key unsafe, এখনই সেই key টা revoke করো। তারপর 'secret GROQ_API_KEY' এর মতো লিখলে একবারের link দেব, ওখানে paste করো।")

CARD_WARNING = (
    "এটা কার্ড নম্বর, চ্যাটে রাখব না। কার্ড নম্বর চ্যাটে দিলে অন্যের হাতে "
    "যেতে পারে, তাই আমি লিখেও রাখিনি। টাকা দেওয়ার দরকার হলে সাইটে নিজে "
    "কার্ডের তথ্য দাও, আমাকে চ্যাটে লিখো না।",
    "এটা কার্ড নম্বর, চ্যাটে রাখব না। কার্ড নম্বর চ্যাটে দিলে অন্যের হাতে যেতে পারে, তাই আমি লিখেও রাখিনি। টাকা দেওয়ার দরকার হলে সাইটে নিজে কার্ডের তথ্য দাও, আমাকে চ্যাটে লিখো না।")

ACCOUNT_WARNING = (
    "এটা ব্যাংক বা অ্যাকাউন্ট নম্বর, চ্যাটে রাখব না। টাকা পাঠানোর দরকার "
    "হলে ব্যাংকের অ্যাপ থেকে নিজে করো, নম্বরটা চ্যাটে রেখো না।",
    "এটা ব্যাংক বা অ্যাকাউন্ট নম্বর, চ্যাটে রাখব না। টাকা পাঠানোর দরকার হলে ব্যাংকের অ্যাপ থেকে নিজে করো, নম্বরটা চ্যাটে রেখো না।")

REPLACEMENT = "[redacted]"

# Known key shapes. Matched whole, replaced whole.
SHAPES = [
    r"\bgsk_[A-Za-z0-9]{16,}",
    r"\bsk-[A-Za-z0-9_\-]{16,}",
    r"\bsk_live_[A-Za-z0-9]{10,}",
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}",
    r"\bgithub_pat_[A-Za-z0-9_]{16,}",
    r"\bAIza[0-9A-Za-z_\-]{20,}",
    r"\bxox[baprs]-[A-Za-z0-9\-]{10,}",
    r"\bAKIA[0-9A-Z]{12,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{5,}",
]
SHAPE_RE = re.compile("|".join(SHAPES))

# A long unbroken token with both letters and digits (a raw key, a
# bearer token, a webhook secret). Not part of a URL or a file name.
LONG = re.compile(
    r"(?<![\w/.\-])(?=[A-Za-z0-9_\-]{32,}(?![\w/.\-]))"
    r"(?=[A-Za-z0-9_\-]*[A-Za-z])(?=[A-Za-z0-9_\-]*\d)"
    r"[A-Za-z0-9_\-]{32,}")

# "password X", "amar password 'X'", "api key: X", "token = X".
NAMED = re.compile(
    r"(?i)\b(?:password|passwd|pass|pwd|pin|otp|cvv|api[\s_-]?key|"
    r"secret[\s_-]?key|access[\s_-]?token|auth[\s_-]?token|bearer)\b"
    r"\s*(?:is|hocche|hocchhe|hobe|hoy|holo|hoyeche|hoyechhe|ta|ti|"
    r"set|koro)?\s*[:=\-]?\s*(['\"\u2018\u2019\u201c\u201d])?"
    r"([^\s'\"\u2018\u2019\u201c\u201d]{6,80})")

# Long numbers: an account number, a card (with or without spaces and
# dashes), an Aadhaar-like 12 digits, and the Indian business ids (PAN,
# IFSC). None of these may sit in the history, the run log or prefs.
NUM_SHAPES = [
    r"(?<![\w/.\-:])\d{4}(?:[ -]\d{4}){2,3}(?![\w/\-:]|\.\d)",
    r"(?<![\w/.\-:])\d{10,18}(?![\w/\-:]|\.\d)",
    r"\b[A-Z]{5}\d{4}[A-Z]\b",
    r"\b[A-Z]{4}0[A-Z0-9]{6}\b",
]
NUM_RE = re.compile("|".join(NUM_SHAPES), re.I)

# Words that follow "password" in normal talk, not a secret.
STOP = frozenset("""
ki keno kemon kothay kivabe kivhabe bhule bhul gechi gesi gese hoyeche
hoyechhe hoyni hobe holo hoy hocche hocchhe change reset change korte koro
kore korbo dio dao dilam dite rakho rakhi ache nai chara chhara theke jana
jani bolbo bolo bolchi mone pore por porlam vul vhul hara harano khuje
khujte set kora kori bana banao bhul theek thik ta ti gulo guli ektu ekta
amar tomar tar apnar password pass pwd pin otp cvv diye diyechi diyechhe
lagbe laglo lage chai chai na nah not the a an is my your his her it
""".split())


def _looks_like_value(value, quoted):
    if not value or value.lower() in STOP:
        return False
    if quoted:
        return True
    if len(value) < 8:
        return False
    if re.search(r"\d", value) and re.search(r"[A-Za-z]", value):
        return True
    if re.search(r"[A-Z]", value) and re.search(r"[a-z]", value) \
            and len(value) >= 10:
        return True
    return False


def spans(text):
    """(start, end) of every secret-looking piece of the text."""
    t = text or ""
    out = []
    for m in SHAPE_RE.finditer(t):
        out.append((m.start(), m.end()))
    for m in LONG.finditer(t):
        out.append((m.start(), m.end()))
    for m in NUM_RE.finditer(t):
        out.append((m.start(), m.end()))
    for m in NAMED.finditer(t):
        quoted = bool(m.group(1))
        value = (m.group(2) or "").rstrip(".,;:!?)\u0964")
        if _looks_like_value(value, quoted):
            start = m.start(2)
            out.append((start, start + len(value)))
    return _merge(out)


CARD_RE = re.compile(r"(?<![\w/.\-:])(?:\d[ -]?){13,19}(?![\w/\-:]|\.\d)")
ACCOUNT_RE = re.compile(r"(?<![\w/.\-:])\d{9,18}(?![\w/\-:]|\.\d)")
ACCOUNT_WORD = re.compile(r"(?i)\b(account|a/c|ac no|khata|bank)\b")


def kind(text):
    """What kind of secret this is: card, account/bank number, or key."""
    t = text or ""
    if CARD_RE.search(t):
        return "card"
    if ACCOUNT_RE.search(t):
        return "account"
    if ACCOUNT_WORD.search(t) and NUM_RE.search(t):
        return "account"
    return "key"


def warning_for(text):
    """The right fixed warning for the shape that was pasted."""
    k = kind(text)
    if k == "card":
        return CARD_WARNING
    if k == "account":
        return ACCOUNT_WARNING
    return WARNING


def _merge(items):
    items = sorted(items)
    out = []
    for start, end in items:
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def redact(text):
    """The text with every secret-looking piece replaced."""
    t = text if isinstance(text, str) else ""
    parts = []
    last = 0
    for start, end in spans(t):
        parts.append(t[last:start])
        parts.append(REPLACEMENT)
        last = end
    parts.append(t[last:])
    return "".join(parts)


def has_secret(text):
    """True when something in the text looks like a pasted secret."""
    return bool(spans(text))
