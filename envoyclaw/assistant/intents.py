"""Everyday phrases (Banglish or English) mapped straight to the right
command, with no model call. This is the fast path for the things he asks
most; anything it does not recognise goes to the model router, so wording
never has to be exact. Commands stay as a fallback.

Standard library only.
"""

import re

URL = re.compile(r"(?i)(https?://\S+|\b[a-z0-9-]+\.[a-z]{2,10}\b)")
SITE_WORD = re.compile(r"(?i)\b(sites?|websites?|site ?gul\w*|saitgul\w*|"
                       r"website ?gul\w*)\b")
LIST_WORD = re.compile(r"(?i)\b(list|ki ?ki|koto ?ta|koyta|which|what|"
                       r"show|dekhao|dekhi|bolo|de|dao|dau|all|sob|"
                       r"koyta)\b")
ACTION_WORD = re.compile(r"(?i)\b(backup|seo|audit|check|health|down|up|thik|"
                         r"cholche|chalu|screenshot|ranking|traffic|"
                         r"speed|slow)\b")
STATUS = re.compile(r"(?i)\b(ki obostha|obostha|kemon cholche|"
                    r"ki hocche|progress|status report|"
                    r"kaj ki ki hocche)"
                    r"\b")
TASKS = re.compile(r"(?i)\b(pending|baki|open|bakita|onging|ongoing)\b.*"
                   r"\b(kaj|tasks?)\b|\b(kaj|tasks?)\b.*\b(baki|pending|"
                   r"list|koto|ki ?ki)\b")
JOBS = re.compile(r"(?i)\b(scheduled|schedule|jobs?|reminders?)\b.*"
                  r"\b(list|ki ?ki|ache|dekhao|show|koto)\b")
HELP = re.compile(r"(?i)(ki ki korte paro|ki korte paro|tumi ki ki par|"
                  r"ki ki parbe|tomar kaj ki|tumi ki ki kaj|"
                  r"what can you do|what do you do|what you can do|"
                  r"what are you able|your (features|abilities|"
                  r"capabilities)|help koro|commands? ki)")
GSC_CONNECT = re.compile(
    r"(?i)\b(search ?console|gsc)\b.*\b(connect|jor+o|joro|lagao|setup|"
    r"set ?up|link|chalu)\b|\bconnect\b.*\b(search ?console|gsc)\b")
GSC_RANK_Q = re.compile(
    r"(?i)\bgoogle\b.*\b(koto|kon|kemon|what|which)\b.*\b(number|"
    r"position|rank\w*|ache)\b|\b(koto|kon)\s*(number|position)\b.*"
    r"\bgoogle\b")
GH_DEPLOY = re.compile(r"(?i)\bdeploy\b")
GH_ASK = re.compile(
    r"(?i)\b(koro|kor|kore\s+dao|korte|start|chalao|chalu|please|dao|dau)\b")
GH_QUESTION = re.compile(
    r"(?i)\b(hoyeche|hoyechhe|hoyni|keno|kivabe|kibhabe|kobe|status|"
    r"ki\s+holo|ki\s+hoise|ki\s+hoyeche)\b")
GH_STOP = frozenset("""
site sites website app eta ota ei oi ta ti sob all koro kor korte kore
please abar aaj kal main branch code jodi ekhon gh github repo repository
te e hoyeche hoyni keno kivabe ki how what the a an is it to do me my
server vps deploy chalu start korte hobe dao e te er oi ei github
hoyeche hoyechhe koro kor korte
""".split())

# The bot's own repo: "envoyclaw deploy koro" means this repo.
SELF_REPOS = ("envoyclaw", "envoy-claw", "envoy claw")

COMMIT_Q = re.compile(
    r"(?i)\bcommit\w*\b[^.\n]{0,30}\b(ki|koto|ache|achhe|dekhao|show|"
    r"list|recent|last|latest|history)\b|"
    r"\b(ki|koto|last|latest|recent)\b[^.\n]{0,20}\bcommit\w*\b")
COMMIT_OTHER = re.compile(r"(?i)\b(undo|revert|rollback|deploy|message|"
                          r"commit koro|commit kore)\b")

SEO_PROBLEM = re.compile(
    r"(?i)\bseo\b[^.\n]{0,40}\b(problem|somossa|shomossa|issue|bhul|vul|"
    r"ki\s+hoise|ki\s+hoyeche|ki\s+hocche|ki\s+holo|ki\s+korte\s+hobe|"
    r"ki\s+korbo|improve|keno)\b|"
    r"\b(problem|somossa|shomossa|issue)\b[^.\n]{0,40}\bseo\b")


def _repo_for_deploy(low):
    """The repo name in "github e envoyclaw repo te deploy koro"."""
    for name in SELF_REPOS:
        if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(name), low):
            return "envoyclaw"
    m = re.search(r"(?i)\b([a-z0-9][a-z0-9_.-]{1,40})\s+(?:repo|repository)"
                  r"\b", low)
    if m and m.group(1).lower() not in GH_STOP:
        return m.group(1)
    m = re.search(r"(?i)\b(?:repo|repository)\s+([a-z0-9][a-z0-9_.-]{1,40})"
                  r"\b", low)
    if m and m.group(1).lower() not in GH_STOP:
        return m.group(1)
    for word in reversed(re.findall(r"[a-z0-9][a-z0-9_.-]{1,40}", low)):
        if word not in GH_STOP:
            return word
    return None


BACKUP_ALL = re.compile(
    r"(?i)\bbackup\b.*\b(sob|shob|all|every|sab)\b.*\b(sites?|"
    r"site ?gul\w*|website\w*)\b|\b(sob|shob|all|every|sab)\b.*\b(sites?"
    r"|site ?gul\w*|website\w*)\b.*\bbackup\b")
REMEMBER = re.compile(r"(?i)^\s*(mone rakho|mone rekho|yaad rakho|"
                      r"note kore rakho|remember that)\s*[:,-]?\s*(.+)$")
UP = re.compile(r"(?i)\b(thik ache|up ache|down ache|down na|cholche|"
                r"chalu ache|working|ok ache|live ache|is it up|is it "
                r"down|is up|is down|up\?|alive)\b|"
                r"\b(down|up|alive)\s*\??\s*$")
REMIND_BN = re.compile(
    r"(?i)(?:amake\s+)?(\d+)\s*(minutes?|mins?|minute|ghonta|ghanta|"
    r"hours?|hrs?|din|days?)\s*(?:por[eo]?|pore|baad|later)\s+(.+?)\s*"
    r"(?:ta\s+)?(?:mone koriye (?:dio|dao|dau)|mone koriye|mone "
    r"korie dio|remind (?:me)?)\s*$")
UNIT = {"minute": "minutes", "minutes": "minutes", "min": "minutes",
        "mins": "minutes", "ghonta": "hours", "ghanta": "hours",
        "hour": "hours", "hours": "hours", "hr": "hours", "hrs": "hours",
        "din": "days", "day": "days", "days": "days"}


STUDY_ADD = re.compile(r"(?i)^\s*(?:study(?: koro)?|porashona koro|shikho|learn about|"
                       r"read up on)\s*[:,-]?\s*(.{3,80}?)\s*$")
STUDY_LIST = re.compile(r"(?i)(ki ki shikhecho|ki ki porcho|what are you "
                        r"studying|what have you learned|study list)")
STUDY_SUBS = ("add", "list", "show", "now", "url", "remove", "stop",
              "status")


def _site_url(low, hints):
    for name, url in hints.items():
        if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(
                name.lower()), low):
            return url
    return None


ALL_OK = re.compile(r"(?i)\b(sob|all|every|sab)\b.*\b(sites?|site ?gul\w*|"
                    r"website ?s?)\b.*\b(thik|ok|up|down|cholche|chalu|"
                    r"working|health)\b|\b(sites?|site ?gul\w*)\b.*\b("
                    r"thik ache|sob thik|all ok|all up|all good)\b")
BRIEFING = re.compile(r"(?i)\b(briefing|morning report|daily report|"
                      r"subah ka report|aajker report|sokaler report|"
                      r"report dao|report de)\b")
WATCH = re.compile(r"(?i)^\s*(watch|monitor|nojor rakho|dhekho|dekho)\s+"
                   r"([a-z0-9.-]+\.[a-z]{2,10})\s*$")


def match(text, hints=None):
    """Canonical command text, or None when no everyday phrase fits."""
    t = (text or "").strip()
    low = t.lower()
    words = low.split()
    if not t or len(words) > 14:
        return None
    m = REMEMBER.match(t)
    if m:
        return "remember " + m.group(2).strip()
    m = REMIND_BN.search(t)
    if m:
        unit = UNIT.get(m.group(2).lower(), "minutes")
        return "remind me in %s %s to %s" % (m.group(1), unit,
                                             m.group(3).strip())
    if STUDY_LIST.search(low) and len(words) <= 6:
        return "study list"
    m = STUDY_ADD.match(t)
    if m and m.group(1).split()[0].lower() not in STUDY_SUBS:
        return "study add " + m.group(1)
    if GSC_CONNECT.search(low):
        return "gsc connect"
    if GSC_RANK_Q.search(low):
        for name in (hints or {}):
            if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(
                    name.lower()), low) and "." not in name:
                return "gsc queries " + name
    if COMMIT_Q.search(low) and not COMMIT_OTHER.search(low):
        repo = _repo_for_deploy(low)
        return "gh commits" + (" " + repo if repo else "")
    if GH_DEPLOY.search(low) and GH_ASK.search(low) \
            and not GH_QUESTION.search(low):
        repo = _repo_for_deploy(low)
        return "gh deploy" + (" " + repo if repo else "")
    if SEO_PROBLEM.search(low):
        url = _site_url(low, hints or {})
        return "seo problem" + (" " + url if url else "")
    if BACKUP_ALL.search(low):
        return "backup all"
    if HELP.search(low):
        return "capabilities"
    if BRIEFING.search(low) and len(words) <= 6:
        return "monitor briefing"
    if ALL_OK.search(low) and not URL.search(low):
        return "monitor check"
    m = re.match(r"(?i)^\s*(watch|monitor|nojor rakho)\s+([a-z0-9.-]+\."
                 r"[a-z]{2,10})\s*$", t)
    if m:
        return "monitor add " + m.group(2)
    has_url = bool(URL.search(low))
    site_url = _site_url(low, hints or {})
    if UP.search(low) and (has_url or site_url):
        target = URL.search(low).group(0) if has_url else site_url
        return "health " + target
    if SITE_WORD.search(low) and LIST_WORD.search(low) \
            and not has_url and not ACTION_WORD.search(low):
        return "sites"
    if len(words) <= 8 and not has_url:
        if STATUS.search(low):
            return "status"
        if TASKS.search(low):
            return "tasks"
        if JOBS.search(low):
            return "jobs"
    return None
