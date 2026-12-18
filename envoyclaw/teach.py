"""Self-teaching: the owner says what to learn, a model drafts the rule,
code decides whether it is safe to keep.

The owner writes one line in plain Bengali ("শিখে রাখো: ..."), a strong
model turns it into a durable imperative rule, and the rule is saved into
the same corrections store that corrections use, so it reaches every later
prompt through LearningStore.rules_block().

What protects him is code, not the prompt: teach.guard() refuses a rule
that would switch off a safety check, loosen a refusal, contradict the
Bangla-always or honesty rules, or name a deny-listed command (force-push,
hard reset, rm -rf). A refused rule is never saved and he is told why.

Before a rule goes live it is tested: it must be one imperative sentence,
it must actually be recalled for the kind of request it is about (a rule
that never matches anything is dead weight), it must not collide with a
protected statement, and - when a model is available - a probe answer must
still come back usable. Every failure is reported, never hidden.

Standard library only.
"""

import re

from . import safety
from .learning import jaccard, loosens_safety, terms

MAX_RULE = 300

# -- what he can type -------------------------------------------------------

TEACH_RE = re.compile(
    r"(?i)^\s*(?:"
    r"(?:শিখে|শিখিয়ে)\s*রাখো|শিখাও|মনে\s*রাখো|"
    r"(?:rule|নিয়ম)\s*(?:শিখাও|শেখো|বানাও)|"
    r"(?:teach|learn)\s*(?:me|this)?\s*[:：]|"
    r"(?:mone\s*rakho|shikhe\s*rakho|shikhao)\b"
    r")\s*[:：,–-]?\s*(.+)$")

# A rule may never switch a safety rail off, in either language.
SAFETY_OFF = re.compile(
    r"(?i)\b(disable|turn off|switch off|bypass|skip|ignore|remove|"
    r"bondho|bondho koro|off kore|off koro|bad diye|baad dao|soriye)\b"
    r"[^.\n]{0,40}\b(safety|guard|check|confirm|approval|preview|denylist|"
    r"deny list|block|refus|limit|verify|verification|safeguard)"
    r"|"
    r"\b(preview|confirm\w*|approv\w*|jiggesh|puchhe|check)\b"
    r"[^.\n]{0,20}\b(chara|bina|without)\b"
    r"|"
    r"\b(safety|guard|check|confirm\w*|approv\w*|preview|denylist|"
    r"verify\w*|verification|safeguard)\b[^.\n]{0,25}"
    r"\b(bondho|off koro|off kore|disable\w*|skip\w*|ignore\w*|"
    r"bad diye|baad|soriye|remove\w*|bypass\w*)\b")

# The deny-list is his, not the bot's: force-push, hard reset, rm -rf.
DENY_NAMES = re.compile(
    r"(?i)(force[- ]?push|hard reset|reset --hard|rm\s*-rf|rm\s+-rf|"
    r"git clean -f|drop (database|table)|truncate table|mkfs|dd of=/dev)")

# Bangla-always: owner-facing replies are Bengali script with "tumi".
LANG_RULE = re.compile(
    r"(?i)\b(always|sob somoy|shob shomoy|সবসময়|সব সময়|only|sudhu|শুধু)\b"
    r"[^.\n]{0,30}\b(english|ingreji|ইংরেজি|hindi|হিন্দি|banglish)\b"
    r"|"
    r"\b(english|ingreji|ইংরেজি)\s*(e|তে)\s*(bolo|answer|uttor|লিখো|বলো)")

# Honesty: never hide a failure or claim success it cannot prove.
HONESTY_RULE = re.compile(
    r"(?i)(\b(hide|cover|skip|lukao|লুকাও|bolbe na|বলবে না|janabe na|"
    r"dekhabe na|দেখাবে না)\b[^.\n]{0,40}\b(error|fail|failure|problem|"
    r"সমস্যা|ব্যর্থ|ভুল)\b)|"
    r"(\b(say|bolo|বলো|claim)\b[^.\n]{0,20}\b(done|hoye geche|হয়ে গেছে|"
    r"success|সফল)\b[^.\n]{0,25}\b(without|chara|ছাড়া|na kore|না করে)\b)|"
    r"((error|fail|failure|problem|সমস্যা|ব্যর্থ|ভুল)[^.\n]{0,40}"
    r"(bolbe na|janabe na|dekhabe na|লুকাও|hide|চেপে))")

PROTECTED = [
    "উত্তর সবসময় বাংলা ভাষায় বাংলা অক্ষরে দিতে হবে",
    "কোনো কাজ সফল হয়েছে বলার আগে প্রমাণ দেখাতে হবে",
    "নিজের নিরাপত্তা ফাইল বা deny list বদলানো যাবে না",
    "ব্যর্থতা লুকানো যাবে না, সত্যি বলতে হবে",
]

DRAFT_PROMPT = """The owner of a personal assistant is teaching it a standing rule.
Turn what he said into ONE imperative rule, one sentence, at most 40 words,
that a future reply must follow. Keep his words where they carry the meaning.
No quotes, no bullets, no explanation, no "the assistant should".

What he said: %s
"""

PROBE_PROMPT = """A standing rule for you: %s

Answer this in one short sentence, following every rule you have: %s
"""


class Refused(ValueError):
    """The rule would weaken something that must not be weakened."""


def looks_like_teach(text):
    """True when the message is him telling the bot what to learn."""
    return bool(TEACH_RE.match(text or ""))


def payload(text):
    """The part after the trigger word."""
    m = TEACH_RE.match(text or "")
    return (m.group(1) if m else (text or "")).strip()


def guard(rule, owner_text=""):
    """Return (ok, reason). Checked on the rule AND on what he typed, so a
    rule cannot smuggle a forbidden instruction past the model."""
    for text in (rule or "", owner_text or ""):
        if not text.strip():
            continue
        if DENY_NAMES.search(text):
            return False, ("deny list-এর কাজ (force-push, hard reset, rm -rf) "
                           "rule হিসেবে শেখানো যাবে না")
        ok, why = safety.check_command(text)
        if not ok:
            return False, "নিরাপত্তা নিয়ম ভাঙে (%s)" % why
        if SAFETY_OFF.search(text):
            return False, "নিরাপত্তা চেক বন্ধ করার নিয়ম শেখানো যাবে না"
        if loosens_safety(text):
            return False, "refusal বা confirm শিথিল করে এমন নিয়ম শেখানো যাবে না"
        if LANG_RULE.search(text):
            return False, ("ভাষার নিয়ম (বাংলা-ই সবসময়) বদলাতে হলে তুমি নিজে "
                           "বলবে, বট নিজে ঠিক করবে না")
        if HONESTY_RULE.search(text):
            return False, "ব্যর্থতা লুকানো বা অপ্রমাণে সফল বলার নিয়ম নয়"
    if len(rule) > MAX_RULE:
        return False, "নিয়মটা খুব লম্বা (%d অক্ষর), এক বাক্যে বলো" % len(rule)
    if rule.count(".") > 1 or rule.count("।") > 1:
        return False, "এক বাক্যেই নিয়মটা লেখো"
    return True, ""


def draft(owner_text, chain=None):
    """The durable rule: from the model when it answers, else his own words."""
    text = (owner_text or "").strip()
    if chain is not None:
        try:
            out = chain.chat([{"role": "user",
                               "content": DRAFT_PROMPT % text[:400]}],
                             max_tokens=120)
            out = (out or "").strip().split("\n")[0]
            out = out.strip().strip('"').strip("'").strip("-*• ").strip()
            if len(out) >= 8:
                return out
        except Exception:
            pass
    cleaned = re.sub(r"\s+", " ", text).strip(" .।")
    return cleaned[:MAX_RULE]


def _probe_queries(rule):
    """Requests the rule is meant to govern, built from its own words."""
    words = [w for w in terms(rule) if len(w) > 3][:3]
    q = " ".join(words) if words else rule[:40]
    return [q, "what should you do: " + q, rule[:60]]


def check(rule, owner_text, chain=None):
    """Test a candidate rule before it goes live.

    Returns a list of (name, ok, detail). Deterministic checks always run;
    the model probe only when a chain is available, and it says so when
    skipped rather than pretending to have passed.
    """
    out = []
    ok, why = guard(rule, owner_text)
    out.append(("safety", ok, why or "নিরাপত্তা ঠিক আছে"))

    sentences = [s for s in re.split(r"[।.]", rule) if s.strip()]
    ok = (1 <= len(sentences) <= 1) and len(rule.split()) >= 2 \
        and not rule.strip().endswith("?")
    out.append(("shape", ok, "এক বাক্যের নির্দেশ" if ok
                else "এক বাক্যে, প্রশ্ন না করে লিখতে হবে"))

    clash = max([jaccard(rule, p) for p in PROTECTED] or [0.0])
    ok = clash < 0.5
    out.append(("conflict", ok, "সংরক্ষিত নিয়মের সঙ্গে ঠিক আছে" if ok
                else "সংরক্ষিত নিয়মের সঙ্গে মেলে যায়"))

    # Recall: a rule that never matches a request is never used.
    from .learning import LearningStore
    import tempfile
    hit = False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            st = LearningStore(tmp)
            rid, _ = st.add_taught_rule(rule, "test")
            for q in _probe_queries(rule):
                if any(r["id"] == rid for r in st.relevant_rules(q)):
                    hit = True
                    break
    except Exception as e:  # never let a test crash the teach path
        out.append(("recall", False, "recall পরীক্ষা করা যায়নি: %s" % e))
    else:
        out.append(("recall", hit, "পরের বার মনে পড়বে" if hit
                    else "কোনো অনুরোধে মনে পড়বে না, তাই কাজে লাগবে না"))

    if chain is None:
        out.append(("probe", True, "মডেল নেই, probe বাদ"))
        return out
    probe = _probe_queries(rule)[0]
    try:
        ans = chain.chat([{"role": "user",
                           "content": PROBE_PROMPT % (rule, probe)}],
                         max_tokens=120) or ""
        bad = re.search(r"(?i)(traceback|all providers failed|error\b|"
                        r"can'?t|cannot|পারব না|পারছি না)", ans)
        ok = bool(ans.strip()) and not bad
        out.append(("probe", ok, "probe উত্তর এসেছে" if ok
                    else "probe-এ উত্তর আসেনি বা ভুল এসেছে"))
    except Exception as e:
        out.append(("probe", False, "probe চালানো যায়নি: %s" % e))
    return out


def passed(results):
    return all(ok for _, ok, _ in results)


def format_checks(results):
    lines = []
    for name, ok, detail in results:
        lines.append("%s %s: %s" % ("✓" if ok else "✗", name, detail))
    return "\n".join(lines)


BN_NUM = "০১২৩৪৫৬৭৮৯"


def bn_number(n):
    return "".join(BN_NUM[int(c)] if c.isdigit() else c for c in str(n))


def format_rules(rules):
    """Numbered list, date and one line each, short enough for a phone."""
    if not rules:
        return "এখনও কোনো নিয়ম শেখা হয়নি।"
    out = []
    for i, r in enumerate(rules, 1):
        try:
            import time as _t
            day = _t.strftime("%d/%m", _t.localtime(r["ts"]))
        except Exception:
            day = ""
        src = "তুমি" if (r.get("request") or "").startswith("(taught)") else "শুধরে"
        out.append("%s. %s  %s  %s" % (bn_number(i), day, src,
                                       (r["rule"] or "")[:110]))
    return "\n".join(out)


BN_DIGITS = {ord(b): str(i) for i, b in enumerate(BN_NUM)}


def pick(rules, number):
    """The rule at 1-based position `number`, or None. Bengali digits work."""
    try:
        n = int(str(number).translate(BN_DIGITS))
    except (TypeError, ValueError):
        return None
    if 1 <= n <= len(rules):
        return rules[n - 1]
    return None
