"""Did he answer the question I asked, or start a new thought?

A clarifying question that offered options ("title 'A' naki 'B'?") may
only be answered with one of those options, or with a plain yes/no or
1/2/first/second. Anything else is a new message: it is handled on its
own and the question is asked once more, so a wrong pair never lands in
the preference table and he never gets an action he did not choose.

A question with no clear options keeps the old, loose behaviour: any
reply counts as the answer.

Pure functions, standard library only.
"""

import re

QUOTED = re.compile(r"['\"\u2018\u2019\u201c\u201d]([^'\"\u2018\u2019"
                    r"\u201c\u201d\n]{1,40})['\"\u2018\u2019\u201c\u201d]")
SPLIT = re.compile(r"(?i)\s+(?:or|naki|\u09a8\u09be\u0995\u09bf|ba|"
                   r"\u09ac\u09be|vs\.?|versus)\s+|\s*/\s*")
WORD = re.compile(r"[A-Za-z0-9\u0980-\u09FF][A-Za-z0-9_.\-\u0980-\u09FF]*")

ORDINAL = re.compile(
    r"(?i)^\s*(?:option\s*)?(?:1|2|3|a|b|c|first|second|third|prothom|"
    r"prthom|ditio|ditiyo|second\s+ta|first\s+ta|ek|dui|tin|yes|yeah|yep|"
    r"no|na|nah|nope|ha+n?|hae|ok|okay|thik|thik\s+ache|any|jekono|"
    r"ja\s+bhalo|tumi\s+bhalo\s+bujhe|tomar\s+ja\s+bhalo\s+lage|"
    r"you\s+choose|whatever\s+you\s+think|up\s+to\s+you)\s*[.!]?\s*$")

# Words that make a "question part" useless as an option.
STOP = frozenset("""
kon kono kothay kivabe kivhabe ki keno kemon kobe koto kar karo karor
tumi apni amar tomar apnar ami e ta ti gulo guli er e te ke na naki ba or
which what who how when where the a an is are do does should i you we
site sites page title option better chao chai hobe holo korte korbo
""".split())


def _clean(word):
    return word.strip(".,;:!?()[]{}\"'\u2018\u2019\u201c\u201d\u0964")


def options(question):
    """The options a question offered, or [] when it offered none."""
    q = question or ""
    quoted = []
    for m in QUOTED.finditer(q):
        o = _clean(m.group(1))
        if o and len(o) <= 40 and o.lower() not in [x.lower() for x in quoted]:
            quoted.append(o)
    found = quoted if len(quoted) >= 2 else []
    if not found:
        parts = [p for p in SPLIT.split(q) if p.strip()]
        if len(parts) >= 2:
            tail = []
            for part in parts:
                words = [_clean(w) for w in WORD.findall(part)]
                words = [w for w in words if w and w.lower() not in STOP]
                if words:
                    tail.append(words[-1])
            found = tail if len(tail) >= 2 else []
    out = []
    for o in found:
        if not o or len(o.split()) > 4:
            continue
        if o.lower() not in [x.lower() for x in out]:
            out.append(o)
    return out if len(out) >= 2 else []


def is_answer(question, text):
    """True when text can be the answer to question."""
    opts = options(question)
    t = (text or "").strip()
    if not opts:
        return True
    if not t:
        return False
    if ORDINAL.match(t):
        return True
    low = t.lower()
    flat = re.sub(r"[^\w\u0980-\u09FF]+", " ", low).strip()
    for o in opts:
        on = o.lower()
        if re.search(r"(?<![\w])%s(?![\w])" % re.escape(on), low):
            return True
        if len(flat) >= 2 and flat in on:
            return True
    return False
