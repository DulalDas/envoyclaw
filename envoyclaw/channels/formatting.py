"""Telegram formatting: real bold and real lists, never literal stars.

The model writes light markdown (**lead-in**, numbered lines, dashes).
Telegram shows markdown only when a parse mode is set, so the text is
converted to Telegram's HTML here: escaped first, then bolded, so nothing
in his own words can break the markup. Bengali is left untouched.
"""

import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
_BOLD2 = re.compile(r"(?<!\*)\*([^*\n]{1,80})\*(?!\*)")
_UNDER = re.compile(r"__(.+?)__", re.S)
_BULLET = re.compile(r"^\s*[-*•]\s+")


def _bold(text):
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _UNDER.sub(r"<b>\1</b>", text)
    text = _BOLD2.sub(r"<b>\1</b>", text)
    return text


def to_html(text):
    """Plain model text -> Telegram HTML. Safe for Bengali and for code."""
    raw = str(text or "")
    out = []
    for line in raw.split("\n"):
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        # fenced code is shown as-is, escaped, never bolded
        if stripped.startswith("```") or stripped.startswith("    "):
            out.append("<pre>%s</pre>" % html.escape(line))
            continue
        if _BULLET.match(line):
            line = _BULLET.sub("\u2022 ", line, count=1)
        out.append(_bold(html.escape(line, quote=False)))
    return "\n".join(out)


def plain(text):
    """The same text with the markdown markers removed, for a fallback."""
    raw = str(text or "")
    raw = _BOLD.sub(r"\1", raw)
    raw = _UNDER.sub(r"\1", raw)
    raw = _BOLD2.sub(r"\1", raw)
    return _BULLET.sub("\u2022 ", raw)


def has_structure(text):
    """True when the reply is a list or has a bold lead-in."""
    raw = str(text or "")
    lines = [ln for ln in raw.split("\n") if ln.strip()]
    numbered = sum(1 for ln in lines if re.match(r"^\s*\d+[.)]\s+", ln))
    bullets = sum(1 for ln in lines if _BULLET.match(ln))
    return numbered >= 2 or bullets >= 2 or bool(_BOLD.search(raw))


_LEAD = re.compile(r"^\*\*.+?\*\*")


def number_lines(text):
    """Bold-lead-in lines with no numbers become a numbered list."""
    lines = str(text or "").split("\n")
    body = [ln for ln in lines if ln.strip()]
    if len(body) < 2:
        return text
    if any(re.match(r"^\s*[0-9\u09e6-\u09ef]+[.)]\s+", ln) for ln in body):
        return text
    if sum(1 for ln in body if _LEAD.match(ln.strip())) < 2:
        return text
    out, n = [], 0
    for ln in lines:
        if _LEAD.match(ln.strip()):
            n += 1
            out.append("%d. %s" % (n, ln.strip()))
        else:
            out.append(ln)
    return "\n".join(out)
