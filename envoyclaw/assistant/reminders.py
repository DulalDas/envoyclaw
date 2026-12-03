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
