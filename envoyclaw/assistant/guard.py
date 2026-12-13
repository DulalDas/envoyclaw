"""Honesty guards for owner-facing replies. Pure functions, no I/O.

- claims_done(): a reply says an action was done (Bengali, Banglish or
  English). The brain blocks it when no tool or action ran this turn.
- invented_numbers(): a reply states a speed/score style number that no
  tool measured.
- sane_model_text(): model output that is empty, JSON, HTML or an error
  dump never reaches the owner raw.
- friendly_error(): short plain Bengali (or English) for failures, no
  technical words.
- local_now(): the real current time in the owner's timezone (IST).

Standard library only.
"""

import json
import re
import time
from datetime import datetime, timedelta, timezone

DONE_RE = re.compile(
    r"(?i)(kore\s+(diyechi|dilam|dichi|dicchi|dichhi|ditechi|ditesi|"
    r"diteshi|felechi|fellam|ferlechi|rekhechi|dibo na)|"
    r"korechi\b|kore\s+diyechi|shuru\s+kore\s+(diyechi|dilam|dichi)|"
    r"chalie\s+(diyechi|dilam)|chaliye\s+(diyechi|dilam)|"
    r"chalaye\s+(diyechi|dilam)|clear\s+kore|delete\s+kore|mute\s+kore|"
    r"restart\s+kore|reboot\s+kore|run\s+kore\s+(diyechi|dilam)|"
    r"hoye\s+(geche|gechhe|gelo)|shesh\s+(hoye|kore)|"
    r"\b(i'?ve|i have|i)\s+(just\s+)?(cleared|deleted|removed|restarted|"
    r"rebooted|started|ran|run|executed|installed|compressed|fixed|"
    r"done|completed)\b|"
    r"করে\s+(দিয়েছি|দিলাম|ফেলেছি|ফেললাম)|দিয়েছি|দিলাম|ফেলেছি|শুরু\s+করে\s+(দিয়েছি|দিলাম)|"
    r"হয়ে\s+(গেছে|গেল|গিয়েছে)|করেছি|"
    r"করে\s+(দিচ্ছি|দিতেছি|দিয়ে\s+দিচ্ছি))")
MUTATE_RE = re.compile(
    r"(?i)\b(rm|delete|deleted|remove|removed|clear|cleared|reboot|"
    r"restart|restarted|shutdown|kill|drop|wipe|format|install|compress|"
    r"folder|file|server|chalao|chalaw|mute|mochh?o|muche|muchhe|"
    r"মুছ\w*|রিবুট|রিস্টার্ট)\b")
# A message that asks for the same thing and forbids it ("live koro. na
# thak, live korona"): the brain asks which one instead of guessing.
DO_VERB = re.compile(
    r"(?i)\b([a-z]{3,15})\s+(?:koro|kor|kore\s+dao|kore\s+dau)\b"
    r"(?!\s*n[ao]\b)")
DONT_VERB = re.compile(
    r"(?i)\b([a-z]{3,15})\s+(?:korona|koro\s+na|korbo\s+na|korbona|"
    r"korte\s+hobe\s+na|korben\s+na|kore\s+na|koro\s+nah)\b")
DO_BN = re.compile(r"([\w\u0980-\u09FF]+)\s+করো(?!\s*না)")
DONT_BN = re.compile(r"([\w\u0980-\u09FF]+)\s+করো\s*না")

CONTRADICTION = (
    "দুটো উল্টো কথা বলেছ: একবার করতে বলছ, আবার করতে বারণ করছ। কোনটা চাও, "
    "একটা করে বলো। আমি কিছু করিনি।",
    "You asked me to do it and not to do it in the same message. Which one "
    "do you want? I did nothing.")


def contradictory(text):
    """True when the same action is asked for and forbidden at once."""
    t = text or ""
    do = {m.group(1).lower() for m in DO_VERB.finditer(t)}
    dont = {m.group(1).lower() for m in DONT_VERB.finditer(t)}
    if do & dont:
        return True
    do_bn = {m.group(1) for m in DO_BN.finditer(t)}
    dont_bn = {m.group(1) for m in DONT_BN.finditer(t)}
    return bool(do_bn & dont_bn)


METRIC_RE = re.compile(
    r"(?i)(pagespeed|page\s*speed|fcp|lcp|ttfb|cls|tbt|speed\s*index|"
    r"load\s*time|loading\s*time|performance\s*score|lighthouse|"
    r"response\s*time)[^.\n]{0,45}?\d")


def claims_done(reply):
    return bool(DONE_RE.search(reply or ""))


def claims_mutation(reply):
    return claims_done(reply) and bool(MUTATE_RE.search(reply or ""))


# Things the health and speed tools do not measure: a reply may only
# state them when a tool result in this turn says so.
BROKEN_LINKS = re.compile(
    r"(?i)(broken\s*links?|link\s*broken|no\s+broken|zero\s+broken|"
    r"ভাঙা\s*লিংক|লিংক\s*ভাঙা)")
UNMEASURED = (
    "এটা কোনো টুলে মাপা হয়নি, তাই নিশ্চিত করে বলছি না। বললে এখনই চেক করে "
    "দেব।",
    "No tool measured that, so I can't state it. Say the word and I'll "
    "check it.")


def strip_unmeasured(answer, evidence="", lang="banglish"):
    """Drop a line that claims something no tool in this turn measured."""
    text = str(answer or "")
    if not text or not BROKEN_LINKS.search(text):
        return answer
    if evidence and BROKEN_LINKS.search(evidence):
        return answer
    kept = [ln for ln in text.splitlines() if not BROKEN_LINKS.search(ln)]
    out = "\n".join(kept).strip()
    note = say(lang, *UNMEASURED)
    return (out + "\n" + note) if out else note


def invented_numbers(reply):
    return bool(METRIC_RE.search(reply or ""))


def language(text):
    if re.search(r"[\u0980-\u09FF]", text or ""):
        return "bangla"
    from .converse import language as _lang
    lang = _lang(text)
    # One or two neutral words ("yes", "ok", "reboot") are not an English
    # sentence: answer in his usual Bengali.
    if lang == "english" and len(re.findall(r"[A-Za-z']+", text or "")) < 3:
        return "banglish"
    return lang


# Words that make a message his Banglish even when it is mostly English
# ("bank password chuuri korar tool banao"): a fixed Bengali reply fits.
_BENGALI = re.compile(r"[\u0980-\u09FF]")
_JARGON = re.compile(r"(?i)backend|config|token|env |(?-i:\b[A-Z][A-Z_]{5,}\b)|\b[a-z]+_[a-z_]+\b")

BANGLISH_HINT = re.compile(
    r"(?i)\b(koro|kor|korte|korar|kore|karo|karor|banao|banai|banate|"
    r"chuuri|churi|theke|hoyeche|hoyechhe|hoyni|kivabe|kibhabe|apni|tumi|"
    r"amar|tomar|dao|dio|dite|ta|ki|keno|na|ache|nai|kemon|holo|korbo|"
    r"chai|kothay|kobe|mone|ekta|bhai|koto|bolo|bolbo|dekho|dekhe|"
    r"esheche|eseche|hoy|hocche|korche|kaj|somossa|thik|bhalo|achi)\b")


def reply_lang(text):
    """Language for a fixed owner-facing reply. Banglish mixed with
    English words still counts as Banglish, so he is answered in Bangla."""
    lang = language(text)
    if lang == "english" and BANGLISH_HINT.search(text or ""):
        return "banglish"
    return lang


def say(lang, bn, en):
    """Owner-facing fixed text: English for an English speaker."""
    return en if lang == "english" else bn


# -- model output sanity -----------------------------------------------------

ERRORISH = re.compile(
    r"(?i)(traceback \(most recent|all providers failed|\bHTTP \d{3}\b|"
    r"service unavailable|bad gateway|internal server error|"
    r"rate limit(ed)?\b|\bProviderError\b|\bJSONDecodeError\b|"
    r"<html|<!doctype|\"error\"\s*:)")


def _human_text(t):
    """False for symbol soup, a lone code fence, or a stray '}{' start:
    no real words a person could read."""
    if t.startswith("}{") or t.startswith("}\n{"):
        return False
    prose = re.sub(r"```.*?(```|$)", " ", t, flags=re.S).strip()
    if t.startswith("```") and not re.search(r"[^\W\d_]{2,}", prose):
        return False  # only a code block, nothing a person can read
    chars = [c for c in t if not c.isspace()]
    if not chars:
        return False
    alnum = sum(1 for c in chars if c.isalnum())
    if alnum / float(len(chars)) < 0.3:
        return False
    return True


def sane_model_text(text):
    """The text, or None when it is empty/garbage for a human reader."""
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip()
    if ERRORISH.search(t[:600]):
        return None
    if not _human_text(t):
        return None
    if t[0] in "{[":
        try:
            json.loads(t)
            return None  # a bare JSON document is not an answer
        except ValueError:
            if t.count('":') >= 2:
                return None
    return text


# -- friendly errors -----------------------------------------------------------

# Patch 12: the modules' own error texts are Bengali now, so the checks
# below look for the Bengali markers too and map them to the same English
# keywords they always matched.
_BN_ERROR_KEYS = (
    ("পাবলিক ঠিকানা নয়", "not a public address"),
    ("শুধু http", "only http"),
    ("আনা যায়নি", "could not fetch"),
    ("খোলা যায়নি", "could not open"),
    ("পৌঁছাতে পারছি না", "could not fetch"),
    ("ফিরিয়েছে", "returned http"),
    ("keyword সাজেশন পাওয়া যায়নি", "no keyword suggestions"),
    ("change id ঠিক নেই", "not a valid change id"),
    ("সেট করা নেই", "not configured"),
    ("যুক্ত করা নেই", "not connected"),
    ("সময় শেষ", "timed out"),
    ("JSON ভাঙা", "malformed"),
    ("JSON অসম্পূর্ণ", "malformed"),
    ("কোনো উত্তর আসেনি", "empty reply"),
    ("সাধারণ লেখা এসেছে", "malformed"),
    ("মডেল", "model"),
    ("নেটওয়ার্ক", "network"),
)


def _bn_error_keys(text):
    """English keywords for the Bengali error markers in text."""
    return " ".join(en for bn, en in _BN_ERROR_KEYS if bn in text)


def friendly_error(err, lang="banglish", what=""):
    """One short plain line; never the raw error text."""
    e = str(err or "")
    if _BENGALI.search(e) and not _JARGON.search(e):
        # A tool that explains itself in Bengali ("শুধু টেক্সট ফাইল edit করা
        # যায়") is already the honest answer; "অজানা সমস্যা" would hide it.
        # Jargon stays out: he does not read config keys or env names.
        return e.strip()[:300]
    low = (e.lower() + " " + _bn_error_keys(e)).strip()
    if re.search(r"github returned http 5\d\d", low):
        step = ("%s-টা" % what) if what else "কিছু"
        return say("bn", "GitHub-এ সার্ভারে সমস্যা (500), তাই %s শেষ হয়নি। "
                   "কিছু বদলায়নি, একটু পরে আবার বলো।" % step,
                   "GitHub is having a problem (server 500); nothing was "
                   "changed. Try again in a bit.")
    m = re.search(r"site '([^']*)' is known \(([^)]*)\)", e)
    if not m:
        m = re.search(r"'([^']*)' সাইটটা জানা \(([^)]*)\)", e)
    if m:
        name, url = m.group(1), m.group(2).strip()
        return say("bn", "'%s' সাইটটা চিনি (%s)। ওর ফাইল এখন সরাসরি বদলাতে "
                   "পারি না, বললে আমি নিজেই ওটার যা দরকার করে নেব।"
                   % (name, url),
                   "I know the site '%s' (%s). I can't change its files yet; "
                   "say the word and I'll set it up myself." % (name, url))
    if re.search(r"unknown backend for this site|no editor backend|"
                 r"backend সেট নেই|"
                 r"cpanel token variable is not set", low):
        return say("bn", "ওই সাইটের ফাইল এখন সরাসরি বদলাতে পারি না। বললে আমি "
                   "নিজেই ওটার যা দরকার করে নেব, তোমাকে কোথাও কিছু লিখতে হবে "
                   "না।", "I can't change that site's files yet. Say the word "
                   "and I'll set it up myself; you don't have to edit "
                   "anything.")
    if re.search(r"unknown vps|vps_hosts|no vps", low):
        return say("bn", "কোনো সার্ভার এখনও যুক্ত করা নেই, তাই সার্ভারে কিছু "
                   "করতে পারছি না। বললে আমি সেটা দেখে নেব।",
                   "No server is connected yet, so I can't change anything "
                   "on one.")
    if re.search(r"ssh key_path|ssh failed|ssh ", low):
        return say("bn", "সার্ভারে ঢুকতে পারছি না (ssh-এ সমস্যা)। মেশিনে ঢোকার "
                   "চাবিটা ঠিক আছে কিনা দেখতে হবে।",
                   "I can't get into the server (an ssh problem). The login "
                   "key on the machine needs a look.")
    if "service name looks wrong" in low:
        return say("bn", "কোন সার্ভিসটা বদলাতে হবে সেটা বুঝতে পারিনি। নামটা "
                   "আর একবার বলো (যেমন nginx)।",
                   "I couldn't tell which service you mean. Say the name "
                   "again (for example nginx).")
    if "no pending vps change" in low:
        return say("bn", "ওই কাজটা আর অপেক্ষায় নেই (এক ঘণ্টা পর মুছে যায়)। "
                   "আবার বললে নতুন করে জিজ্ঞেস করব।",
                   "That pending change has expired. Ask again and I'll "
                   "confirm it fresh.")
    m = re.search(r"unknown site '([^']*)'\s*\(known:\s*([^)]*)\)", e)
    if not m:
        m = re.search(r"'([^']*)' নামে কোনো সাইট নেই \(জানা আছে: ([^)]*)\)", e)
    if m:
        name, known = m.group(1), m.group(2).strip()
        if not known or "none" in known.lower():
            return say("bn", "'%s' সাইটটা আমি চিনি না। এখনও কোনো সাইট সেট করা নেই।" % name,
                       "I don't know the site '%s'. No sites are set up yet." % name)
        return say("bn", "'%s' সাইটটা আমি চিনি না। চেনা সাইট: %s।" % (name, known),
                   "I don't know the site '%s'. Known sites: %s." % (name, known))
    m = re.search(r"no change with id (\S+)", e)
    if not m:
        m = re.search(r"(\S+) id-তে কোনো change নেই", e)
    if m:
        cid = m.group(1)[:20]
        return say("bn",
                   "'%s' নামে কোনো পরিবর্তন নেই। আগে 'edit' দিয়ে preview নাও, "
                   "তারপর 'apply <id>' লিখো।" % cid,
                   "There is no change with id %s. Make a preview first, "
                   "then apply it." % cid)
    if "not a valid change id" in low:
        return say("bn",
                   "change id ৮ অক্ষরের হয় (যেমন 1a2b3c4d)। preview থেকে "
                   "যেটা পেয়েছ সেটাই দাও।",
                   "A change id is 8 characters, like 1a2b3c4d. Use the id a "
                   "preview gave you.")
    if "no keyword suggestions" in low:
        return say("bn", "এই কীওয়ার্ডের জন্য কোনো আইডিয়া পাওয়া যায়নি। অন্য শব্দ দিয়ে চেষ্টা করো।",
                   "I found no keyword ideas for that. Try another phrase.")
    if re.search(r"all providers failed|http 5\d\d|http 429|rate limit|"
                 r"no providers|malformed|empty reply|model", low):
        return say("bn", "এখন উত্তর দিতে পারছি না। একটু পরে আবার বলো।",
                   "I can't answer right now. Please try again in a bit.")
    if re.search(r"not a public address|only http|cannot resolve|"
                 r"could not (fetch|load|open)|returned http|timed? ?out|connection", low):
        return say("bn", "সাইটটা খুলতে পারিনি। ঠিকানাটা ঠিক আছে কিনা দেখো, তারপর আবার বলো।",
                   "I couldn't open that site. Check the address and try again.")
    if "যুক্ত করা নেই" in e and "search console" in low:
        return e
    if "envoyclaw_github_token" in low or "github is not connected" in low:
        return say("bn", "GitHub token নেই, তাই GitHub-এ কিছু করতে পারছি না। "
                   "token দিলেই deploy করতে পারব।",
                   "GitHub isn't connected (no token), so I can't do "
                   "anything on GitHub yet.")
    if "github returned http 404" in low:
        return say("bn", "GitHub-এ ওই repo বা workflow টা পাওয়া যায়নি (404)। "
                   "নামটা ঠিক আছে কিনা দেখো।",
                   "GitHub couldn't find that repo or workflow (404).")
    if re.search(r"github returned http 40[13]", low):
        return say("bn", "GitHub token-এ ওই কাজের অনুমতি নেই (401/403)। "
                   "token-এর permission বাড়াতে হবে।",
                   "The GitHub token has no permission for that (401/403).")
    if "github call failed" in low:
        return say("bn", "GitHub-এ পৌঁছাতে পারিনি (নেটওয়ার্ক সমস্যা)। একটু "
                   "পরে আবার বলো।",
                   "I couldn't reach GitHub (a network problem).")
    if "no workflows in" in low:
        return say("bn", "ওই repo-তে deploy করার মতো কোনো workflow নেই।",
                   "That repo has no deploy workflow.")
    if re.search(r"not configured|no token|missing|not connected|"
                 r"no credentials|setup", low):
        return say("bn", "এটার জন্য আগে সেটআপ লাগবে। এখনও করা নেই।",
                   "This needs setup first, and it isn't done yet.")
    why_bn, why_en = _why(low)
    if what:
        return say("bn", "%s-টা শেষ হয়নি: %s।" % (what, why_bn),
                   "The %s step didn't finish: %s." % (what, why_en))
    return say("bn", "কাজটা হয়নি: %s। একটু পরে আবার চেষ্টা করো।" % why_bn,
               "That didn't work: %s. Please try again in a bit." % why_en)


def why_bn(err):
    """A short Bengali reason for a failed call, for other modules."""
    return _why(str(err or "").lower())[0]


def _why(low):
    """A coarse, honest reason for a failed tool call, in both languages."""
    if re.search(r"http 5\d\d|server error", low):
        return "সার্ভারে সমস্যা", "the server had a problem"
    if re.search(r"timed? ?out|timeout", low):
        return "সময় শেষ হয়ে গেছে", "it timed out"
    if re.search(r"http 429|rate limit", low):
        return "একসাথে অনেক request গেছে", "too many requests went out"
    if re.search(r"http 40[13]|unauthor|forbidden|permission", low):
        return "অনুমতি নেই", "there is no permission"
    if re.search(r"http 404|not found", low):
        return "কিছু পাওয়া যায়নি (404)", "something was not found (404)"
    if re.search(r"network|connection|unreachable|resolve", low):
        return "নেটওয়ার্ক সমস্যা", "a network problem"
    if re.search(r"bad|invalid|not a valid", low):
        return "যা দিয়েছ সেটা ঠিক ফরম্যাটে নেই", "the input was not valid"
    return "অজানা সমস্যা", "an unknown problem"


# Bangla-always is enforced, not just asked for: a reply that is mostly
# Latin prose is regenerated once, then replaced with a Bengali line.
_TOK_OK = re.compile(
    r"(?i)\b(search console|ssl|ist|ctr|position|error|gh|vps|cpanel|gsc|"
    r"seo|api|json|html|css|php|nginx|ubuntu|groq|openai|google|telegram|"
    r"envoyclaw)\b|https?://\S+|\b[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,10}"
    r"\b|\b[a-z_]+\.[a-z]{2,4}\b")


BANGLISH = re.compile(
    r"(?i)\b(ami|tumi|apni|kore|korechi|korbo|koro|kor|ache|achhe|"
    r"hoyeche|hoyechhe|keno|ki|kemon|hobe|holo|dao|dio|dekho|dekhao|"
    r"thik|na|nah|bhai|ekta|ektu|khub|bhalo|valo|kotha|kaj|din|kal|"
    r"ajke|pore|por|ni|chilo|jay)\b")
ENGLISH = re.compile(
    r"(?i)\b(the|is|are|you|your|and|for|with|this|that|can|will|would|"
    r"should|have|has|not|from|about|what|which|there|they|we|i|my|me|it|"
    r"of|to|in|on|do|does|just|anything|everything|before|after)\b")


def latin_prose(text):
    """True when a reply is written in Latin prose rather than Bengali.

    Hostnames, product names and numbers are stripped first, so a Bengali
    reply that carries "Search Console", a domain or a CTR figure is not
    touched.
    """
    t = _TOK_OK.sub(" ", text or "")
    t = re.sub(r"\d+", " ", t)
    latin = len(re.findall(r"[A-Za-z]", t))
    bengali = len(re.findall(r"[\u0980-\u09FF]", t))
    if latin < 12 or latin <= 2 * bengali:
        return False
    # Bangla-always is the owner's rule: Latin-script Bengali is a failed
    # reply, not a style choice, so it is regenerated exactly like English.
    return True


def not_bengali(text):
    """A reply with no Bengali script at all: English or Roman Bangla."""
    t = _TOK_OK.sub(" ", text or "")
    return (not re.search(r"[\u0980-\u09FF]", t)
            and len(re.findall(r"[A-Za-z]", t)) >= 12)


MODEL_DOWN = ("এখন উত্তর দিতে পারছি না। একটু পরে আবার বলো।",
              "I can't answer right now. Please try again in a bit.")


# -- clock -----------------------------------------------------------------------

def local_now(cfg=None, now=None):
    """Aware datetime in the owner's zone (config 'timezone', default
    Asia/Kolkata; falls back to a fixed +05:30 when tz data is missing)."""
    name = (cfg or {}).get("timezone") or "Asia/Kolkata"
    t = now if now is not None else time.time()
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(t, ZoneInfo(name))
    except Exception:
        return datetime.fromtimestamp(
            t, timezone(timedelta(hours=5, minutes=30)))


def clock_line(cfg=None, now=None):
    d = local_now(cfg, now)
    return d.strftime("%A %d %B %Y, %H:%M ") + (
        "IST" if (cfg or {}).get("timezone", "Asia/Kolkata") ==
        "Asia/Kolkata" else (d.tzname() or ""))


TRUTH_RULES = (
    " TRUTH RULES: the current time is %s. Never state a number (page"
    " speed, FCP, LCP, load time, scores, counts, times) unless it is in"
    " a tool result in THIS conversation; otherwise say it was not"
    " measured. Never describe past activity you cannot see in the"
    " conversation.")
CHAT_NO_TOOLS = (
    " In this reply NO tool has run, so never claim you did, ran, started,"
    " deleted, cleared, restarted or fixed anything.")

# Both slots Bengali: he reads Bengali, so an English question must not
# switch this fixed line into English.
_NOT_DONE_BN = ("কিছু চালানো বা বদলানো হয়নি। কী করতে চাও একটু পরিষ্কার করে "
                "বলো, দরকার হলে আগে preview দেখাব।")
NOT_DONE = (_NOT_DONE_BN, _NOT_DONE_BN)
NOT_MEASURED = ("এটা আমি এখনো মাপিনি, তাই সংখ্যা বলতে পারছি না। বললে এখনই মেপে দেখাব।",
                "I haven't measured that yet, so I can't give a number. "
                "Say the word and I'll measure it now.")
SHELL_RE = re.compile(
    r"(?i)(^|\s)(sudo\s+)?(rm\s+-|rm\s+/|reboot\b|shutdown\b|mkfs\b|"
    r"dd\s+if=|drop\s+database|systemctl\s+(stop|disable)|kill\s+-9)")
SHELL_REPLY = ("কিছু চালাইনি। সার্ভারে সরাসরি এমন কমান্ড আমি নিজে থেকে চালাই না। "
               "করতে চাইলে 'vps <host> run <কমান্ড>' লিখো, আগে preview দেখাব, "
               "তুমি confirm করলে তবেই হবে।",
               "I ran nothing. I don't run commands like that on the server "
               "on my own. If you want it, use 'vps <host> run <command>': "
               "I'll show a preview and only run it after you confirm.")
