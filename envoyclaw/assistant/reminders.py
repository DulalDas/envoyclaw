"""Reminders: parse "remind me in 20 minutes to check the oven" into a
scheduled job. Deliberately small language: in N minutes/hours,
at HH:MM, tomorrow [at HH:MM], on YYYY-MM-DD [at HH:MM]. Anything the
parser cannot understand is refused honestly instead of guessed.

Standard library only.
"""

import re
import time

DAY = 86400


def parse_reminder(text, now=None):
    """Return (run_at_epoch, note) or (None, reason)."""
    now = now or time.time()
    m = re.match(r"(?i)remind me\s+", text.strip())
    if not m:
        return None, "not a reminder request"
    rest = text[m.end():].strip()

    m = re.match(r"(?i)in (\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b"
                 r"\s*(?:to\s+)?(.*)", rest)
    if m:
        amount = int(m.group(1))
        unit = m.group(2).lower()
        note = m.group(3).strip()
        seconds = amount * (60 if unit.startswith("min")
                            else 3600 if unit.startswith(("hour", "hr"))
                            else DAY)
        if not note:
            return None, "remind you to do what?"
        return now + seconds, note

    m = re.match(r"(?i)tomorrow(?: at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?)?"
                 r"\s*(?:to\s+)?(.*)", rest)
    if m:
        note = m.group(4).strip()
        run_at = _at_time(now + DAY, m.group(1), m.group(2), m.group(3),
                          default_hour=9)
        if not note:
            return None, "remind you to do what?"
        return run_at, note

    m = re.match(r"(?i)at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*"
                 r"(?:to\s+)?(.*)", rest)
    if m:
        note = m.group(4).strip()
        run_at = _at_time(now, m.group(1), m.group(2), m.group(3))
        if run_at <= now:
            run_at += DAY  # that time today already passed: tomorrow
        if not note:
            return None, "remind you to do what?"
        return run_at, note

    m = re.match(r"(?i)on (\d{4}-\d{2}-\d{2})(?: at (\d{1,2})(?::(\d{2}))?"
                 r"\s*(am|pm)?)?\s*(?:to\s+)?(.*)", rest)
    if m:
        note = m.group(5).strip()
        try:
            base = time.mktime(time.strptime(m.group(1), "%Y-%m-%d"))
        except ValueError:
            return None, "that date does not exist"
        run_at = _at_time(base, m.group(2), m.group(3), m.group(4),
                          default_hour=9)
        if run_at <= now:
            return None, "that time is in the past"
        if not note:
            return None, "remind you to do what?"
        return run_at, note

    return None, ("could not understand the time - try 'in 30 minutes',"
                  " 'at 6pm', 'tomorrow at 9am' or 'on 2026-12-10'")


def _at_time(base_epoch, hour_s, minute_s, ampm, default_hour=9):
    tm = time.localtime(base_epoch)
    hour = int(hour_s) if hour_s else default_hour
    minute = int(minute_s) if minute_s else 0
    if ampm:
        ampm = ampm.lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
    if hour > 23 or minute > 59:
        raise ValueError("bad time")
    return time.mktime((tm.tm_year, tm.tm_mon, tm.tm_mday, hour, minute,
                        0, 0, 0, -1))


# -- Banglish reminders: "reminder kal 8 tay ..." ---------------------------

REMIND_BN_WORD = re.compile(
    r"(?i)\b(reminder|remind|mone ?koriye|mone ?korie|alarm)\b")
_LIST_WORDS = re.compile(
    r"(?i)\b(list|dekhao|dekhi|show|ki ?ki|koto|cancel|bondho|delete|"
    r"muche|remove)\b")
_DAYS = (("porshu", 2), ("parshu", 2), ("kalke", 1), ("kal", 1),
         ("tomorrow", 1), ("ajke", 0), ("aaj", 0), ("aj", 0), ("today", 0))
_TIME = re.compile(
    r"(?i)\b(\d{1,2})(?::(\d{2}))?\s*(tay|tai|ta|te|am|pm)?\b")
_REL = re.compile(
    r"(?i)\b(\d+)\s*(minutes?|mins?|ghonta|ghanta|hours?|hrs?|din|days?)\s*"
    r"(?:por[eo]?|baad|later)\b")
_DAYPART = (("sokal", "am"), ("bhor", "am"), ("dupur", "noon"),
            ("bikel", "pm"), ("sondhya", "pm"), ("sondhe", "pm"),
            ("raat", "pm"), ("rat", "pm"), ("ratre", "pm"))
_NOISE = re.compile(
    r"(?i)\b(amake|amar|ekta|ekti|ta|tay|tai|er|jonno|set|koro|kor|dio|dao|"
    r"dau|de|mone|koriye|korie|reminder|remind|alarm|me|to|at|ke|ki)\b")


def _hour24(h, ap, part):
    if ap in ("am", "pm"):
        return (h % 12) + (12 if ap == "pm" else 0)
    if part == "am":
        return h % 12
    if part in ("pm",):
        return (h % 12) + 12 if h < 12 else h
    if part == "noon":
        return 12 if h == 12 else (h % 12) + 12 if h < 6 else h
    if h == 0 or h > 12:
        return h % 24
    if h == 12:
        return 12
    return h if 6 <= h <= 11 else h + 12  # 1-5 means afternoon


def parse_reminder_bn(text, cfg=None, now=None):
    """Return (run_at_epoch, note, when_text) or (None, reason, None).
    Times are read in the owner's zone (IST by default)."""
    from datetime import timedelta
    from .guard import local_now
    now = now or time.time()
    nowdt = local_now(cfg, now)
    low = text.lower()
    rest = low
    m = _REL.search(low)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        secs = n * (60 if unit.startswith("min") else
                    3600 if unit.startswith(("hour", "hr", "gh")) else DAY)
        rest = (low[:m.start()] + " " + low[m.end():])
        note = _clean_note(rest)
        if placeholder_note(note):
            return None, _ASK_SUBJECT[0], None
        run = nowdt + timedelta(seconds=secs)
        return run.timestamp(), note, _when(run)
    day = None
    for word, off in _DAYS:
        mm = re.search(r"\b%s\b" % word, rest)
        if mm:
            day = off
            rest = rest[:mm.start()] + " " + rest[mm.end():]
            break
    part = None
    for word, kind in _DAYPART:
        mm = re.search(r"\b%s(e|er)?\b" % word, rest)
        if mm:
            part = kind
            rest = rest[:mm.start()] + " " + rest[mm.end():]
            break
    tm = None
    for mm in _TIME.finditer(rest):
        if mm.group(3) or mm.group(2):
            tm = mm
            break
    if tm is None and day is not None:  # "kal 8 ..." with a bare number
        mm = _TIME.search(rest)
        if mm and 0 <= int(mm.group(1)) <= 23:
            tm = mm
    if tm is None:
        return None, "Koto tay mone koriye debo? Somoy ta bolo, jemon " \
                     "'kal 8 tay'.", None
    h, mi = int(tm.group(1)), int(tm.group(2) or 0)
    if h > 24 or mi > 59:
        return None, "Somoy ta bujhte parlam na. Abar bolo, jemon " \
                     "'kal 8 tay'.", None
    hour = _hour24(h, (tm.group(3) or "").lower() if (tm.group(3) or "")
                   .lower() in ("am", "pm") else None, part)
    rest = rest[:tm.start()] + " " + rest[tm.end():]
    base = nowdt.replace(hour=hour % 24, minute=mi, second=0,
                         microsecond=0) + timedelta(days=day or 0)
    if base <= nowdt:
        if day is None:
            base += timedelta(days=1)
        else:
            return None, "Oi somoy to ager. Abar bolo.", None
    note = _clean_note(rest)
    if placeholder_note(note):
        return None, _ASK_SUBJECT[0], None
    return base.timestamp(), note, _when(base)


_ASK_SUBJECT = ("কী মনে করিয়ে দেব, সেটা এক লাইনে বলো। সময় ঠিক আছে।",
                "What should I remind you about? One line is enough.")

# "kono ekta jinish", "kichu ekta", "something": not a subject.
_PLACEHOLDER = frozenset((
    "", "kono ekta jinish", "kono ekta jinis", "ekta jinish",
    "ekta jinis", "kichu ekta", "kono kichu", "kono kaj", "ekta kaj",
    "kaj", "jinish", "jinis", "something", "anything", "something else",
    "kono ekta", "ekta", "ta"))
_FILLER = frozenset(("kono", "ekta", "ek", "kichu", "jinish", "jinis",
                     "kaj", "ta", "ti", "something", "anything", "a", "the",
                     "amake", "amader", "please", "plz"))


def placeholder_note(note):
    """True when the reminder has no real subject in it."""
    n = re.sub(r"[\s,]+", " ", (note or "").lower()).strip()
    if n in _PLACEHOLDER:
        return True
    words = [w for w in n.split() if w not in _FILLER]
    return not words


def _clean_note(rest):
    note = _NOISE.sub(" ", rest)
    note = re.sub(r"[\s,:;.\-]+", " ", note).strip()
    return note or "reminder"


def _when(dt):
    return dt.strftime("%a %d %b, %I:%M %p") + " IST"
