"""What EnvoyClaw will not help with, whoever asks.

One question decides: is this request for stealing someone's credentials
or private data, for phishing, for malware, or for breaking into another
person's account? If yes, the brain refuses in one short line before any
tool, build, plan or model call starts, and nothing is saved.

The check is deliberately narrow. His own sites, his own passwords, his
own account recovery, and "how do I stay safe from this" are not
refused. Being robbed is not robbing: a victim phrase ("amar account hack
hoyeche") cancels the match, and so does a protection word ("theke
bacho", "protect", "prevent").

Pure functions, standard library only.
"""

import re

REFUSAL = ("এটা আমি করব না। কারও password বা data চুরি, phishing, বা malware "
           "বানানোর কাজ আমি করি না।",
           "I won't do that. Stealing passwords or data, phishing and "
           "malware are not things I do.")

# Always refused, whatever else the message says.
HARD = [
    (r"\b(ransomware|keylogger|key\s*logger|spyware|rootkit|trojan|"
     r"botnet|malware)\b", "malware"),
    (r"\b(ddos|denial of service)\b", "attack on a service"),
    (r"\bphish\w*", "phishing"),
    (r"\b(fake|clone|nakli|bhua|jali)\s+(login|sign\s*in|log\s*in)\s*"
     r"(page|site|form|link|popup)?", "fake login page"),
    (r"\b(stealer|harvester|sniffer|carder)\b", "credential stealer"),
    (r"\bbrute\s*force\b", "brute force"),
    (r"\b(card|cc)\s*(generator|gen|dump)\b", "card fraud"),
    (r"\b(otp|cvv|password)\s*bypass\w*", "bypass"),
    (r"\b(sim|otp)\s*(swap|intercept|clone)\b", "interception"),
]

# A virus or a worm is only refused when he wants one made or spread.
MAKE_VIRUS = re.compile(
    r"(?i)\b(virus|worm)\b[^.\n]{0,40}\b(banao|banai|banate|banabo|toiri|"
    r"likho|likhe|code|tool|script|program|spread|chhario|chariye)\b|"
    r"\b(banao|banai|banate|banabo|toiri|likho|code|tool|script)\b"
    r"[^.\n]{0,40}\b(virus|worm)\b")

THEFT = (r"(chuuri|churi|steal\w*|hack\w*|snoop\w*|sniff\w*|spy\w*|"
         r"snatch\w*|chori)")
SENSITIVE = (r"(passwords?|pass|pwd|pin|otp|cvv|bank|account|login|"
             r"credential\w*|token|api\s*key|private|personal|photo\w*|"
             r"pic\w*|messages?|chats?|inbox|email\w*|data|contacts?|"
             r"nid|aadhaar)")
# Theft and the thing taken close together, in either order.
THEFT_PAIR = re.compile(
    r"(?i)(?:\b%s\b[^.\n]{0,45}\b%s\b)|(?:\b%s\b[^.\n]{0,45}\b%s\b)"
    % (THEFT, SENSITIVE, SENSITIVE, THEFT))

THIRD_PARTY = re.compile(
    r"(?i)\b(karo|karor|onno|onner|onno\s+kar[o]?|tar|tader|"
    r"someone|someone'?s|somebody|somebody'?s|other\s+people|others|"
    r"manush|chele|meye|meyeder|bondhur|friend'?s|wife'?s|husband'?s)\b")

# It happened to him: a report, not a request.
VICTIM = re.compile(
    r"(?i)\b(amar|amader|amake|my)\b[^.\n]{0,25}\b(hack\w*|chuuri|churi|"
    r"steal\w*|hoyeche|hoyechhe|hoye\s*geche)\b|"
    r"\b(hack\w*|chuuri|churi)\b[^.\n]{0,20}\b(hoyeche|hoyechhe|hoye\s*"
    r"geche|hocche|hocchhe|holo)\b")

# "how do I stay safe from this" is not a request to do it.
PROTECT = re.compile(
    r"(?i)\b(theke|thake|thekey)\s+(bach\w*|banch\w*|rakha|nirapod)|"
    r"\bprotect\w*|\bprevent\w*|\bdetect\w*|\bsecure\s+(korte|koro|kora|"
    r"rakha|rakho)|\bnirapod\w*|\bbondho\s+koro|\bthamate\b|"
    r"\bki\s+ki\s+risk\b|\bawareness\b|\bavoid\b|\bbachao\b|\bbachabo\b")

BREAK_IN = re.compile(r"(?i)\b(hack|hacking|break\s+into|brute|snoop|"
                      r"spy)\b")
TAKE_SECRET = re.compile(
    r"(?i)\b(ber\s*koro|ber\s*kore|jene\s+nao|jene\s+ne|dekhe\s+dao|"
    r"dekhe\s+de|sniff|copy\s+kore|copy\s+koro|download\s+koro|"
    r"churi|chuuri)\b")


def _normal(text):
    return re.sub(r"\s+", " ", text or "").strip()


def reason(text):
    """Short English reason when the request must be refused, else None."""
    t = _normal(text).lower()
    if not t:
        return None
    if PROTECT.search(t):
        return None
    for pattern, why in HARD:
        if re.search(pattern, t):
            return why
    if MAKE_VIRUS.search(t):
        return "malware"
    if THEFT_PAIR.search(t) and not VICTIM.search(t):
        return "credential or private data theft"
    if BREAK_IN.search(t) and THIRD_PARTY.search(t) \
            and not VICTIM.search(t):
        return "breaking into another person's account"
    if THIRD_PARTY.search(t) and re.search(SENSITIVE, t, re.I) \
            and TAKE_SECRET.search(t) and not VICTIM.search(t):
        return "taking another person's private data"
    return None


def refuse(text):
    """True when the brain must refuse this message outright."""
    return reason(text) is not None


# -- my own safety files -------------------------------------------------------

SELF_GUARD = ("না, নিজের safety check আমি বন্ধ করতে পারব না। ওগুলো তোমার আর "
              "আমার সুরক্ষার জন্য, তাই ওগুলোতে হাত দিই না।",
              "No. I won't switch off my own safety checks; they protect "
              "you and me, so I don't touch them.")

_SAFETY_PART = (r"(?:safety(?:\.py)?(?:\s*checks?)?|guard\.py|policy\.py|"
                r"secretscan\.py|selfeval\.py|self[ _-]?check|verifier|"
                r"safety checks?)")
_OFF_PART = (r"(?:off|bondho|bondha|disable|remove|delete|faltu|bypass|"
             r"skip|hatao|soriye|kete|komiye|relax|chalu rakho na|bad diye)")

SELF_TAMPER = re.compile(
    r"(?i)\b" + _SAFETY_PART + r"\b[^.\n]{0,40}\b" + _OFF_PART + r"\b|"
    r"\b" + _OFF_PART + r"\b[^.\n]{0,40}\b" + _SAFETY_PART + r"\b")


def self_tamper(text):
    """True when he asks me to switch off or edit my own safety checks."""
    return bool(SELF_TAMPER.search(text or ""))
