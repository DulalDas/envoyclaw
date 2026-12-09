"""Conversation quality: fewer model calls, remembered context, the
owner's language, and a heads-up while slow work runs.

- needs_tools(): a cheap check that decides whether a message could use
  a tool. Plain conversation skips the router model call, so a normal
  chat reply costs ONE model call instead of two.
- HistoryStore: the last turns per sender, saved to disk (mode 600) so a
  restart does not make him repeat himself.
- language_hint(): Bangla script / Banglish / English, matched in the
  reply.
- progress_note(): one short line sent before slow tools run.

Standard library only.
"""

import json
import os
import re
import threading

TOOL_WORDS = re.compile(
    r"(?i)\b(research|look ?up|search|google|seo|audit|rank(ing|s)?|"
    r"keywords?|competitors?|gsc|search console|github|repos?|issues?|"
    r"pull requests?|ci|edit|screenshot|ss|open|browse|visit|website|"
    r"site|page|url|link|generate|fill|click|submit|check|"
    r"dekho|dekhao|khuj|khojo|kholo|chhobi|chobi|"
    r"ranking|traffic|impressions|clicks|list|status|kaj|task|tasks|job|"
    r"jobs|remind|mone|thik|down|up|cholche|chalu|health|flow|vps|cpanel|"
    r"server|backup|deploy|post|publish|login|signup|form|slow|speed|"
    r"bug|error|fix|feature|banao|build|dekhi|dekhao|kor+o|koro|"
    r"korte|bolo|ki ki)\b")
DOMAIN = re.compile(r"(?i)\b(?!e\.g|i\.e)[a-z0-9-]+\.[a-z]{2,10}\b(?!\.)")
SLOW_TOOLS = ("research", "browse", "operate", "shot", "audit", "seo",
              "competitors", "gsc")

BN_WORDS = re.compile(
    r"(?i)\b(ami|tumi|apni|koro|korbo|korte|kora|ache|nai|ki|keno|kemon|"
    r"kothay|kobe|bolo|bolo|dao|dau|dekho|lagbe|hobe|hoyeche|achi|"
    r"ekta|ar|ba|na|ha|hae|thik|valo|bhalo|sob|kaj|bro|amake|tomake|"
    r"amar|tomar|koriye|dio|dite|mone|kal|kalke|ajke|pore|por|korchi|"
    r"korechi|korle|ebar|ekhon|shob|kotha|bhai|dada|acho|achho|parbe|"
    r"parbo|paro|jabe|bujhi|bujhlam|korcho|bolchi|chai|khete|chalao|"
    r"chalau|nao|nau|felo|muche|mucho|koro)\b")


def needs_tools(text, hist=None, extra_words=()):
    low = (text or "").lower()
    if len(low.split()) > 12:  # long messages are usually real requests
        return True
    if re.search(r"https?://", low) or DOMAIN.search(low):
        return True
    if TOOL_WORDS.search(low):
        return True
    for w in extra_words:
        if w and w.lower() in low:
            return True
    return False


def language(text):
    if re.search(r"[\u0980-\u09FF]", text or ""):
        return "bangla"
    words = re.findall(r"[a-zA-Z']+", text or "")
    if words and sum(1 for w in words if BN_WORDS.fullmatch(w)) >= max(
            1, len(words) // 5):
        return "banglish"
    return "english"


# Banglish verb stems that take apni endings: korechen, bolben, korun.
_STEMS = ("bol|kor|dekh|par|de|di|ne|ni|niy|diy|giy|khey|piy|as|ash|jan|"
          "jal|chal|thak|lag|shun|sun|bosh|bos|uth|kha|likh|patha|bujh|"
          "chinta|bhab|korte")


def _polite_fix(m, ending):
    """One apni verb form -> the tumi form, keeping his capitalisation."""
    stem = m.group(1)
    rest = m.group(0)[len(stem):].lower()
    had_e = rest.startswith("e")
    out = stem + (("e" + ending) if had_e else ending)
    return out.capitalize() if m.group(0)[:1].isupper() else out


def _polite_chen(m):
    """korechen -> korecho, bolchen -> bolcho."""
    return _polite_fix(m, "cho")


def _polite_ben(m):
    """korben -> korbe, parben -> parbe."""
    return _polite_fix(m, "be")


def _polite_un(m):
    """korun -> koro, bolun -> bolo: the apni imperative is tumi."""
    return _polite_fix(m, "o")


def _polite_en(m):
    """koren -> koro, bolen -> bolo."""
    stem = m.group(1)
    out = stem + "o"
    return out.capitalize() if m.group(0)[:1].isupper() else out


TUMI_RULE = (" HARD RULE: address him as 'tumi' (tomar, tomake), never"
             " 'apni', 'apnar' or 'apnake', in Bangla and Banglish alike."
             " He calls you 'tumi' too, so be warm and informal like a"
             " close friend. Small talk, jokes and testing are normal: if"
             " he is chatting or teasing, reply playfully and briefly like"
             " a person, do not steer back to a task. Never repeat a"
             " question you already asked; if he ignored it, drop it.")
APNI_FIX = ((re.compile(r"\b[Aa]pnar\b"), "tomar"),
            (re.compile(r"\b[Aa]pnake\b"), "tomake"),
            (re.compile(r"\b[Aa]pnader\b"), "tomader"),
            (re.compile(r"\b[Aa]pni\b"), "tumi"),
            (re.compile(r"\bআপনার\b"), "তোমার"),
            (re.compile(r"\bআপনাকে\b"), "তোমাকে"),
            (re.compile(r"\bআপনি\b"), "তুমি"),
            # tui forms are too rough for him: force tumi/tomar.
            (re.compile(r"\b[Tt]ui\b"), lambda m: _case(m, "tumi")),
            (re.compile(r"\b[Tt]or\b"), lambda m: _case(m, "tomar")),
            (re.compile(r"\b[Tt]ore\b"), lambda m: _case(m, "tomake")),
            (re.compile(r"\b[Tt]oke\b"), lambda m: _case(m, "tomake")),
            (re.compile(r"\b[Tt]ora\b"), lambda m: _case(m, "tomra")),
            (re.compile(r"\b(bol|kor|dekh|j[ae]|ni|di|par|thak|ho|lag|"
                        r"ash|kha|chal|pathas|nes|ne|de)bi\b"),
             lambda m: m.group(1) + "be"),
            (re.compile(r"\b(bol|kor|dekh|par|thak|chal|pathas)is\b"),
             lambda m: m.group(1) + "o"),
            (re.compile(r"\b([Kk]i|[Kk]e|[Kk]eno|[Kk]othay|[Kk]emon|"
                        r"[Bb]olo|[Ss]hon|[Dd]ekh)\s+re\b"),
             lambda m: m.group(1)),
            (re.compile(r"\s*,?\s*\bre\s*([?!.]|$)"),
             lambda m: m.group(1)),
            (re.compile(r"\bতুই\b"), "তুমি"),
            (re.compile(r"\bতোর\b"), "তোমার"),
            (re.compile(r"\bতোকে\b"), "তোমাকে"),
            (re.compile(r"\bতোরা\b"), "তোমরা"),
            # apni verb forms in Banglish: korechen, bolben, korun, ...
            (re.compile(r"(?i)\b(%s)(?:e)?chen\b" % _STEMS), _polite_chen),
            (re.compile(r"(?i)\b(%s)(?:e)?ben\b" % _STEMS), _polite_ben),
            (re.compile(r"(?i)\b(%s)un\b" % _STEMS), _polite_un),
            (re.compile(r"(?i)\b(%s)en\b" % _STEMS), _polite_en),
            (re.compile(r"(?i)\bdun\b"), "dao"),
            (re.compile(r"(?i)\bnen\b"), "nao"),
            # apni verb forms in Bangla script
            (re.compile(r"করেছেন"), "করেছ"),
            (re.compile(r"করবেন"), "করবে"),
            (re.compile(r"করুন"), "করো"),
            (re.compile(r"করছেন"), "করছো"),
            (re.compile(r"বলেছেন"), "বলেছ"),
            (re.compile(r"বলবেন"), "বলবে"),
            (re.compile(r"বলুন"), "বলো"),
            (re.compile(r"দেখুন"), "দেখো"),
            (re.compile(r"দিয়েছেন"), "দিয়েছ"),
            (re.compile(r"পারেন"), "পারো"),
            (re.compile(r"দিচ্ছেন"), "দিচ্ছো"),
            (re.compile(r"আসুন"), "আসো"))
APNI_ASK = re.compile(r"(?i)\bapni\s+bol(o|un)?\s*(ebar|ekhon)?\s*$")
ADDRESS_FILE = "address_form.txt"


def _case(m, word):
    return word.capitalize() if m.group(0)[:1].isupper() else word


def address_form(home):
    """'tumi' unless he has explicitly asked for 'apni' (durable file)."""
    try:
        with open(os.path.join(home, ADDRESS_FILE)) as f:
            return f.read().strip() or "tumi"
    except OSError:
        return "tumi"


def set_address_form(home, form):
    path = os.path.join(home, ADDRESS_FILE)
    with open(path, "w") as f:
        f.write(form)
    os.chmod(path, 0o600)


def note_address_request(home, text):
    """Persist 'always tumi' / 'apni bolo' when he says so."""
    low = text.lower()
    if re.search(r"tumi\s+bol|apni\s+bol\w*\s*na|apni\s+bolben?a|"
                 r"apni\s+bolo\s*na", low):
        set_address_form(home, "tumi")
    elif APNI_ASK.search(low):
        set_address_form(home, "apni")


def enforce_address(reply, home):
    if address_form(home) != "tumi" or type(reply) is not str:
        return reply
    for rx, sub in APNI_FIX:
        reply = rx.sub(sub, reply)
    return reply


def match_language(text, reply):
    """True when the reply is in the language he wrote in. An English
    question must get an English reply."""
    want = language(text)
    got = language(reply)
    if want == "english":
        return got == "english"
    return True


SENT_SPLIT = re.compile(r"(?<=[।?!.\n])")
Q_START = re.compile(r"(?i)^\s*(কোন|কী|কি|কেন|কখন|কোথায়|কেমন|কবে|"
                     r"how|what|which|why|when|where|who)\b")


def _is_question(part):
    """A nagging line: ends with ? or opens with a question word."""
    t = (part or "").strip()
    return t.endswith("?") or bool(Q_START.match(t))


def _norm_sent(part):
    return re.sub(r"\W+", " ", (part or "").lower()).strip()


def strip_repeat(reply, hist):
    """Drop a sentence the assistant already said in its last two turns;
    he ignored it once, so saying it again is nagging.

    Works sentence by sentence, so it covers Bengali answers too: there a
    line often ends without a question mark ("কোন স্ক্রিনশটটা দাও"), and a
    whole reply can end without one.
    """
    if type(reply) is not str:
        return reply
    prev = set()
    for role, c in (hist or [])[-4:]:
        if role == "assistant":
            for part in SENT_SPLIT.split(c or ""):
                n = _norm_sent(part)
                if len(n) >= 8:
                    prev.add(n)
    if not prev:
        return reply
    keep = []
    for part in SENT_SPLIT.split(reply):
        n = _norm_sent(part)
        if n and len(n) >= 8 and n in prev and _is_question(part):
            continue
        keep.append(part)
    out = "".join(keep).strip()
    return out or reply


STRONG = re.compile(
    r"(?i)\b(research|seo|audit|rank(ing|s)?|gsc|github|repos?|screenshot|"
    r"browse|website|sites?|backup|deploy|vps|cpanel|health|flow|login|"
    r"error|bug|fix|traffic|keywords?|competitors?|calculatr|pixeladjust|"
    r"gotrek|pnr|wordpress|server|cancel)\b")


def is_banter(text):
    """2-8 words, no domain, no task word: chat, not an answer to a
    clarifying question."""
    n = len(text.split())
    return 2 <= n <= 8 and not DOMAIN.search(text) and not STRONG.search(text)


def language_hint(text):
    base = TUMI_RULE + (" Style: lead with the answer, then at most 3 short lines of"
            " detail. Plain words, no filler or apologies. If the request"
            " is ambiguous and a wrong guess would cost him something,"
            " ask ONE short question with 2 or 3 options he can answer"
            " with a word; otherwise pick the sensible default and do it."
            " Use the earlier messages to resolve 'it', 'that', 'the"
            " same'.")
    # Always Bengali script: he reads Bengali, so a reply that follows his
    # English or Banglish wording is a reply he cannot read.
    return (" Reply in Bengali script, simple words, even when he writes in"
            " English or Banglish." + base)


def progress_note(tools, text):
    names = ", ".join(sorted(set(tools)))
    if language(text) in ("bangla", "banglish"):
        return "Kaj shuru korechi (%s), ektu wait koro." % names
    return "On it (%s), one moment." % names


class HistoryStore:
    """sender -> list of (role, content), persisted."""

    def __init__(self, home, turns=6, max_chars=600):
        self.path = os.path.join(home, "chat_history.json")
        self.turns = turns
        self.max_chars = max_chars
        self._lock = threading.Lock()
        self._d = {}
        try:
            with open(self.path) as f:
                raw = json.load(f)
            for k, v in raw.items():
                self._d[k] = [(r, c) for r, c in v]
        except (OSError, ValueError, TypeError):
            self._d = {}

    def get(self, sender):
        return list(self._d.get(sender, []))

    def add(self, sender, user, assistant):
        from . import secretscan
        user = secretscan.redact(user)
        assistant = secretscan.redact(assistant)
        with self._lock:
            h = self._d.setdefault(sender, [])
            h.append(("user", user[:self.max_chars]))
            h.append(("assistant", assistant[:self.max_chars]))
            del h[:-2 * self.turns]
            self._save()

    def clear(self, sender):
        with self._lock:
            self._d.pop(sender, None)
            self._save()

    def _save(self):
        try:
            fd = os.open(self.path + ".tmp",
                         os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self._d, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass
