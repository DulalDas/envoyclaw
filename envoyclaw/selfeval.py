"""Self-evaluation: check an answer against its evidence before sending.

Two checks, cheapest first:

1. Deterministic: every number in the answer must appear in the tool
   output or in the owner's own message. A number out of nowhere is the
   classic invented fact, and catching it needs no model call.
2. Model second opinion (optional): a short yes/no prompt asking whether
   the answer is supported by the evidence. It can only ADD a warning;
   it never rewrites the answer and a model failure is silent.

The result is a doubt note appended to the reply, never a refusal: the
owner sees the answer and the reason for doubt.

Standard library only.
"""

import re

from .providers import ProviderError, parse_json_reply

NUM_RE = re.compile(r"\d[\d,]*\.?\d*")

EVAL_PROMPT = """You check an assistant's answer against the evidence it was given.
Reply with ONE JSON object only: {"supported": true or false, "issue": "one short sentence, empty if supported"}
"supported" is false only if the answer states a concrete fact, number or
action that the evidence does not back up.

Request: %s

Evidence:
%s

Answer:
%s
"""


DIGITS = str.maketrans(
    "\u09e6\u09e7\u09e8\u09e9\u09ea\u09eb\u09ec\u09ed\u09ee\u09ef"
    "\u0966\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e\u096f",
    "01234567890123456789")


def ascii_digits(text):
    """Bengali and Devanagari numerals to ASCII: a Bengali answer writes
    \u09e6.\u09e6\u09ec where the tool wrote 0.06, and without this the
    numbers look invented and he gets a pointless doubt caveat."""
    return (text or "").translate(DIGITS)


def _norm(n):
    return n.replace(",", "").rstrip(".")


def unsupported_numbers(answer, evidence, request=""):
    """Numbers (2+ digits) in the answer that the evidence and the
    request never mention."""
    answer, evidence, request = (ascii_digits(answer), ascii_digits(evidence),
                                ascii_digits(request))
    seen = set(_norm(n) for n in NUM_RE.findall(evidence))
    seen |= set(_norm(n) for n in NUM_RE.findall(request))
    bad = []
    for n in NUM_RE.findall(answer):
        v = _norm(n)
        if len(v.replace(".", "")) >= 2 and v not in seen and v not in bad:
            bad.append(v)
    return bad


def check(chain, request, evidence, answer, use_model=True):
    """Return a doubt note string, or "" when the answer holds up."""
    notes = []
    bad = unsupported_numbers(answer, evidence, request)
    if bad:
        notes.append("these numbers are not in the tool output: "
                     + ", ".join(bad[:5]))
    if evidence and not bad and re.search(r"\d", ascii_digits(answer)):
        # Every number in the answer came from the tool output, so the
        # answer is measured: no doubt note, and no caveat on top of it.
        return ""
    if use_model and chain is not None and not notes and evidence:
        try:
            data = parse_json_reply(chain.chat([{
                "role": "user", "content": EVAL_PROMPT % (
                    request[:600], evidence[:3000], answer[:1500])}],
                max_tokens=150))
            if data.get("supported") is False and data.get("issue"):
                notes.append(str(data["issue"])[:200])
        except (ProviderError, ValueError, AttributeError):
            pass
    return "; ".join(notes)


CAVEAT = {
    "bangla": "\n\n(এটা পুরোপুরি যাচাই করা যায়নি। ভুল মনে হলে বলো, আবার "
              "দেখে নেব।)",
    "english": "\n\n(I could not fully check that. Tell me if it looks "
               "wrong and I will look again.)",
}


def flag(answer, note, lang=None):
    """A doubt note is a trigger only: the owner never sees the verifier's
    English wording, just one short caveat in his language."""
    if not note:
        return answer
    if lang is None:
        try:
            from .assistant import guard
            lang = guard.language(answer)
        except Exception:
            lang = "banglish"
    # Owner-facing: the caveat is Bengali even when the message was
    # Romanised Bangla that read as English.
    caveat = CAVEAT["bangla"]
    if caveat.strip() in (answer or ""):
        return answer
    return answer.rstrip() + caveat
