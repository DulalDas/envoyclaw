"""The brain: routes one owner message to the right part of EnvoyClaw
and produces the reply text. Pure functions where possible so every
route is testable offline; the channel layer only does I/O.

Commands the brain understands:
  status                        -> master report
  remember ...                  -> memory store
  what do you remember about X  -> memory recall
  remind me ...                 -> scheduler (once)
  every <cron> do ...           -> scheduler (cron)   [advanced]
  jobs                          -> list scheduled jobs
  cancel job <id>               -> remove a job
  research X / look up X        -> sourced web research
  summarize <url>               -> fetch + model summary
  tasks                         -> open task list
  proposals                     -> self-improvement proposals pending
  approve proposal <id>         -> apply a proof-passed skill change
  help                          -> this list
  task <goal> / goal <goal>     -> a goal: planned into tasks, worked on
  anything else                 -> default_mode "goal" (planned into
                                   tasks) or "chat" (answered directly by
                                   the model with recent context)
"""

import json
import os
import re
import threading
import time

from .. import autopsy, evalsuite, selfeval, suggest, tuning
from ..config import load_config
from ..learn import Learner
from .. import teach as teachlib
from ..learning import (LearningStore, UnsafeRule, looks_like_correction,
                        terms as _terms)
from ..master import Master
from ..prefs import Prefs
from ..memory import Memory
from ..scheduler import Scheduler
from .reminders import parse_reminder
from .research import fetch_excerpt, research
from .capabilities import Capability, Registry, Reply
from . import gsc as gsc_mod
from . import gscconnect as gscconnect_mod
from . import browser as browser_mod
from . import calc as calc_mod
from . import sitefacts as sitefacts_mod
from . import skillsfolder as skillsfolder_mod
from . import skilllib as skilllib_mod
from . import editor as editor_mod
from . import github as github_mod
from . import media as media_mod
from . import router as router_mod
from . import seo as seo_mod
from . import webagent as webagent_mod
from . import flows as flows_mod
from .captcha import Handoff
from . import hostadmin as hostadmin_mod
from . import health as health_mod
from . import converse
from . import guard
from . import intents as intents_mod
from . import policy
from . import questions
from . import bn as bn_mod
from . import secretscan
from . import monitor as monitor_mod
from . import study as study_mod
from . import selfbuild as selfbuild_mod

HELP = (
    "Just write normally, in Bangla or English: 'amar site gulor list de',"
    " 'calculatr thik ache?', 'calculatr er seo koro', 'amake 20 minute"
    " pore ... mone koriye dio'. Commands below are only a fallback.\n\n"
    "EnvoyClaw commands:\n"
    "- research <topic> / look up <topic>\n"
    "- summarize <url>\n"
    "- remember <note>  /  recall <topic>\n"
    "- remind me in 20 minutes to ...\n"
    "- status, tasks, jobs, cancel job <id>\n"
    "- task <goal>: plan it and have workers do it, with proof\n"
    "Anything else is answered directly in chat mode.")

SYSTEM_PROMPT = (
    "You are EnvoyClaw, the personal assistant of Dulal Das. Act first,"
    " talk second. Reply in his language and style (Banglish is fine) in"
    " at most 5 short lines: result first, no greetings, no filler, no"
    " repeating his question back. Never ask what to do when you can pick"
    " a sensible default and do it. Ask ONE short question only when you"
    " are truly blocked, and say what you need. Never say you cannot do"
    " something a tool can do. Do not claim actions you did not do."
    " Answer only the last message: never answer an earlier question again"
    " and never open with a line about something from a previous turn.")

SELF_KNOWLEDGE = (
    "\n\nYou are NOT limited to chat. Behind you is a tool layer that"
    " runs automatically when the owner asks for something in plain"
    " language: live web research, opening any public page in a real"
    " browser, filling forms, clicking buttons and bringing back the"
    " actual output (even on a site he owns), screenshots, SEO audits, keyword and competitor"
    " research, Search Console data (once connected), GitHub reads,"
    " understanding photos he sends, transcribing his voice notes, and"
    " previewing site edits (nothing changes until he types apply <id>)."
    " A voice note he sends is transcribed for you, and when he asks for a"
    " spoken answer the channel reads your reply aloud; you still cannot"
    " iMessage. You CAN browse the web. If a message reached you, no"
    " tool matched it: answer as best you can, ask one short clarifying"
    " question if the request is unclear, and say plainly if something"
    " needs setup (a token or a login). Never answer by telling him to"
    " type a command. If a message points at something you cannot"
    " identify ('oita', 'eta'), ask one short question naming what is"
    " missing; never answer with a usage line or a list. If he asks for a"
    " number no tool can give you (visits, revenue, sales), say plainly"
    " that you cannot see it and what would let you. For a fact about the"
    " current year (awards, news, prices), use a search tool or say you do"
    " not know; never state it from memory. Do arithmetic step by step and"
    " a measured number in ASCII digits."
    " re-check the multiplication before you answer, and write a"
    " calculated number in ASCII digits (0-9): Bengali digits for a"
    " calculated number came out garbled twice in a row.")

FORMAT_RULES = (
    " Shape the answer like a good assistant, not a paragraph. If it is"
    " steps or options: one short summary line, then a numbered list, one"
    " step per line, each line starting with a short **bold lead-in** and a"
    " dash, then the detail in a few words. If it is one fact or a yes/no,"
    " answer in one or two lines with no list at all. Never pad, never add"
    " a step that was not asked for, and never invent content to make the"
    " list look longer. Bold only the lead-in words, never a whole line.")

BENGALI_ONLY = (" Answer ONLY in Bengali script, in Bangla letters. Every Bangla"
                " word goes in বাংলা letters, never in Latin letters: not"
                " 'kemon acho' but 'কেমন আছো'. Do not answer in English, not"
                " even one sentence.")

HISTORY_TURNS = 6

from .reminders import REMIND_BN_WORD as REMIND_WORD, _LIST_WORDS
DAY_TIME_WORDS = None
_DAY_OR_TIME = re.compile(
    r"(?i)\\b(kal|kalke|porshu|ajke|aj|aaj|tomorrow|today|\\d{1,2}(:\\d{2})?"
    r"\\s*(tay|tai|ta|am|pm)|\\d+\\s*(minute|min|ghonta|ghanta|hour|din))\\b")

SERVICES = ("nginx", "apache2", "apache", "php-fpm", "mysql", "mariadb",
            "postgresql", "redis", "gunicorn", "envoyclaw", "docker",
            "caddy", "ssh", "cron")

_SVC = (r"(nginx|apache2?|php[\w.-]*|mysql|mariadb|postgresql|redis|"
        r"gunicorn|envoyclaw|docker|caddy)")

SERVER_CHANGE = re.compile(
    r"(?i)\b(restart|reload|stop|bondho|chalu)\b[^.\n]{0,25}\b" + _SVC +
    r"\b|\b" + _SVC + r"\b[^.\n]{0,25}\b(restart|reload|stop|bondho|"
    r"chalu)\b")

YES_WORDS = frozenset("""
hyan han hae hya ha yes y ok okay koro হ্যাঁ হা করো কর
""".split())
NO_WORDS = frozenset("""
na nah no n না thak rakho cancel thako
""".split())

BACKUP_DONE_Q = re.compile(
    r"(?i)\bbackup\b[^.\n]{0,30}\b(korechi|korechhi|korlam|hoyeche|"
    r"hoyechhe|holo|done|shesh|sesh|kora hoyeche)\b|"
    r"\b(done|hoyeche|hoyechhe|holo)\b[^.\n]{0,20}\bbackup\b")

SEO_PROBLEM_WORDS = re.compile(
    r"(?i)\b(problem|somossa|shomossa|issue|bhul|vul|ki\s+hoise|"
    r"ki\s+hoyeche|ki\s+hocche|ki\s+holo|ki\s+korte\s+hobe|ki\s+korbo|"
    r"improve)\b")

THUMBS_UP = ("\U0001f44d", "\U0001f44d\U0001f3fd", "good answer", "good job")
THUMBS_DOWN = ("\U0001f44e", "\U0001f44e\U0001f3fd", "bad answer")

# Short "yes, go on" style replies that continue the previous request.
FOLLOWUP = re.compile(
    r"(?i)^\s*(koro|kor|korun|kore dao|kore dau|ha+n?|hae|haa|yes|yeah|ok|"
    r"okay|do it|go|go on|no problem|thik ache|dao|dau|try koro)\b")


VOICE_BLOCKED = {"apply", "rollback", "confirm", "backup", "yes", "y",
                 "haan", "ha", "han", "hya", "ji", "approve", "ok", "okay",
                 "deploy", "merge", "submit"}


def _with_reask(reply, question):
    """My question once more under the answer to his new message."""
    body = str(reply)
    q = (question or "").strip()
    if not q or q in body:
        return reply
    joined = body.rstrip() + "\n\n" + q
    out = Reply(joined, getattr(reply, "photo", None))
    for attr in ("run_id", "ask_feedback", "raw"):
        if hasattr(reply, attr):
            setattr(out, attr, getattr(reply, attr))
    return out


# "tumi bolechile ami yes bolechi, live koro": an approval he thinks he
# gave. Approvals are typed, so with nothing pending this is answered
# honestly instead of turning into a site list or an action.
APPROVAL_CLAIM = re.compile(
    r"(?i)\b(tumi|apni)\b[^.\n]{0,30}\b(bol(e|ech|echi|echil|echile|"
    r"lo|len)|approve\w*|permission\w*|yes\s+bole)\b|"
    r"\bami\b[^.\n]{0,20}\b(yes|ha+n?|approve\w*)\b[^.\n]{0,25}"
    r"\b(bol(e|echi|echilam|echhilam)|di(yechi|lam)|korechi)\b")
APPROVAL_ACTION = re.compile(
    r"(?i)\b(live\s+koro|live\s+kore|apply|deploy|chalu\s+koro|"
    r"kore\s+dao|koro)\b")


BUILD_STATUS_Q = re.compile(
    r"(?i)\b(koi|kothay|koto\s*somoy|koto\s*khon|kobe\s*(sesh|shesh)|"
    r"ki\s*hocche|ki\s*hocchhe|ki\s+holo|progress|status|kotota)\b")

BUILD_STAGE_BN = {
    "prepare": "শুরু করছে",
    "code": "কোড লিখছে",
    "test": "পরীক্ষা চালাচ্ছে",
    "preview": "preview তৈরি করছে",
}


class Brain:
    def __init__(self, home, chain=None):
        self.home = home
        self.chain = chain
        self.memory = Memory(home)
        self._hist = converse.HistoryStore(home, HISTORY_TURNS)
        self._recorded = False
        self.learning = LearningStore(home)
        self.suite = evalsuite.Suite(self.learning)
        self.prefs = Prefs(self.learning)
        self._pending_q = {}  # sender -> (original request, question, ts)
        self._pending = {}  # sender -> run id awaiting "what did you want?"
        self._lang = None
        self._owner_key = ""  # sender of the message being handled
        self._last_run = {}  # sender -> (run id, ts) of the previous reply
        self._backup_pending = {}  # sender -> (ts, [cpanel aliases])
        self._confirm_server = {}  # sender -> service waiting for his yes
        self._vps = None
        self._fb = {"tools": [], "model": False}
        self._cfg = load_config(home)
        self._editor = None
        self._browser = None
        self._github = None
        self._builder = None
        self._build_thread = None
        self._build_hb = None  # last stage report
        self._pool_obj = None  # boss + ten workers, started on first use
        self._worker_ctx = threading.local()
        self._msg_id = 0          # one id per inbound message
        self._split_msgs = set()  # a message is split once, whoever asks
        self._split_lock = threading.Lock()
        self._notifier = None  # fn(text_or_Reply); the daemon sets it
        self._pending_notices = []  # said before a notifier existed
        self._build_state = None  # {"stage": ..., "started": ...}
        self.handoff = Handoff(self._notify)
        self.gsc = None  # tests inject a fake; default builds from env
        self.gscconnect = gscconnect_mod.GscConnect(
            self._cfg, on_connected=lambda g: setattr(self, "gsc", g),
            notify=lambda t: self._notify(t))
        self.registry = Registry()
        for name, summary, fn in (
                ("seo", "keyword ideas + who ranks + content brief",
                 self._seo),
                ("audit", "on-page SEO check of one URL (read-only)",
                 self._audit),
                ("competitors", "top results for a keyword, profiled",
                 self._competitors),
                ("gsc", "Search Console: sites | queries <site> | pages "
                        "<site> | opportunities <site> (read-only)",
                 self._gsc)):
            self.registry.register(Capability(name, summary, fn))
        self.registry.register(Capability(
            "browse", "browse <url|site [path]>: rendered page text "
            "(JavaScript runs)", lambda a: self.browser.browse(a)))
        self.registry.register(Capability(
            "shot", "shot <url|site [path]>: screenshot",
            lambda a: Reply(*self._shot(a))))
        self.registry.register(Capability(
            "operate", "operate <url> :: <task>: operate a public website in a real "
            "browser (fill forms, click, wait) and bring back the output",
            self._do_web))
        self.registry.register(Capability(
            "login", "login <site>: sign in to a configured site of yours "
            "(read-only use afterwards)",
            lambda a: self.browser.login(a)))
        self.registry.register(Capability(
            "flow", "flow list | login <site> | run <site> <flow> [:: k=v | "
            "k=v] | schedule daily HH:MM :: run <site> <flow>: login, "
            "signup, forms, posts, profiles (captchas are handed to you)",
            self._flow))
        self.registry.register(Capability(
            "monitor", "monitor status | check | briefing | add <url> | "
            "remove <url>: watch my sites, alerts and the morning briefing",
            self._monitor))
        self.skills = skillsfolder_mod.SkillsFolder(home)
        self.registry.register(Capability(
            "skill", "skill list | show <name> | save <name> :: <what to do> "
            "| delete <name>: keep a repeated job as a reusable instruction",
            lambda a: (skilllib_mod.list_text(self.home)
                       if (a or "").strip().lower() in ("", "list")
                       else self.skills.text(a))))
        self.registry.register(Capability(
            "memory", "memory | memory <topic>: what I remember about you and "
            "your work, and everything I hold", self._memory_view))
        self.registry.register(Capability(
            "history", "history [words]: search our past conversations",
            self._history))
        self.registry.register(Capability(
            "sites", "sites: list the sites and servers I know about",
            lambda a: self._sites_text()))
        self.registry.register(Capability(
            "calc", "calc <expression>: exact arithmetic (percentages, "
            "totals, per-unit prices, conversions)", calc_mod.capability))
        self.registry.register(Capability(
            "health", "health <url>: up, speed, SSL expiry, headers, "
            "robots/sitemap, broken links (read-only)",
            lambda a: health_mod.format_rows(
                a.split()[0], health_mod.check(a.split()[0]))
            if a.strip() else "Usage: health <url>"))
        self._admin_pending = hostadmin_mod.Pending()
        self.registry.register(Capability(
            "vps", "vps <host> health|status|logs|cron|disk|backup|run; "
            "changes need 'vps confirm <id>'",
            lambda a: hostadmin_mod.Vps(
                self.home, self._cfg, self._admin_pending).handle(a)))
        self.registry.register(Capability(
            "cpanel", "cpanel <site> <Module> <function> [k=v]; backup "
            "<site>; changes need 'cpanel confirm <id>'",
            lambda a: hostadmin_mod.Cpanel(
                self.home, self._cfg, self._admin_pending).handle(a)))
        self.registry.register(Capability(
            "gh", "gh repos|issues|prs|ci <repo>; gh issue <repo> :: "
            "title | body; gh commit <repo> <path> :: change; gh revert "
            "<repo> <sha>; gh deploy <repo> (writes preview first, then "
            "you type apply)",
            lambda a: self._gh(a)))
        self.registry.register(Capability(
            "study", "study add <topic> [every N days] | list | show | "
            "now | url | remove: I read up on topics now and then and "
            "keep notes", self._study))
        self.registry.register(Capability(
            "build", "build <feature in plain words>: I write the code and "
            "tests, run them, and show you a preview; nothing ships until "
            "you type yes", self._build))
        self.registry.register(Capability(
            "team", "team <request>: split the work across ten workers, run "
            "the parts at once and give one answer", self._team))
        self.registry.register(Capability(
            "queue", "queue: what the workers are doing right now",
            self._queue_line))
        from . import secretlink as secretlink_mod
        self.secrets = secretlink_mod.SecretLinks(
            self._cfg, notify=lambda t: self._notify(t))
        # Google's OAuth redirect lands on the same listener.
        self.secrets.gsc_callback = self.gscconnect.handle_callback
        self.registry.register(Capability(
            "secret", "secret <VAR_NAME>: one-time HTTPS link to give me an "
            "API key or token without typing it in chat",
            self.secrets.request))
        self.registry.register(Capability(
            "edit", "site editor PREVIEW: edit <site> <path> :: <change> "
            "(changes nothing, shows a picture of the change)",
            self._edit_preview))
        self.registry.register(Capability(
            "edits", "list site changes and their status",
            lambda a: self.editor.list()))
        self.registry.register(Capability(
            "apply", "apply <id>: make a previewed change live (your OK)",
            lambda a: self.editor.apply(a.split()[0]), writes=True,
            guard=lambda a: bool(a.split()) and
            self.editor.has_pending(a.split()[0])))
        self.registry.register(Capability(
            "rollback", "rollback <id>: undo an applied change",
            lambda a: self.editor.rollback(a.split()[0]), writes=True,
            guard=lambda a: bool(a.split()) and
            self.editor.can_rollback(a.split()[0])))

    # -- learning wrapper: corrections, ratings, run log ---------------------

    # A question whose answer is a measured fact needs a measurement in
    # this turn: the tool that produces it, or an honest "I cannot check".
    LIVE_FACT = re.compile(
        r"(?i)brishti|bristi|weather|tapmatra|temperature|forecast|"
        r"pagespeed|page speed|speed score|score koto|ranking|rank koto|"
        r"position koto|click koto|impression koto")

    def _live_note(self, text, reply):
        """A measured fact with no measurement behind it is called out."""
        t = text or ""
        if not self.LIVE_FACT.search(t):
            return None
        tools = self._fb.get("tools") or []
        body = str(reply or "")
        if re.search(r"(?i)weather|brishti|bristi|tapmatra|forecast", t):
            if "research" in tools:
                return None
            return ("REPLACE", "\u0986\u09ac\u09b9\u09be\u0993\u09df\u09be\u09b0 "
                    "\u0996\u09ac\u09b0 \u0995\u09cb\u09a8\u09cb "
                    "\u099f\u09c1\u09b2 \u09a5\u09c7\u0995\u09c7 "
                    "\u0986\u09b8\u09c7\u09a8\u09bf, \u09a4\u09be\u0987 "
                    "\u0986\u09a8\u09cd\u09a6\u09be\u099c\u09c7 "
                    "\u09ac\u09b2\u09ac \u09a8\u09be\u0964 "
                    "\u09ac\u09b2\u09b2\u09c7 \u098f\u0996\u09a8\u0987 "
                    "\u0993\u09df\u09c7\u09ac \u09a5\u09c7\u0995\u09c7 "
                    "\u09a6\u09c7\u0996\u09c7 \u099c\u09be\u09a8\u09be\u0987\u0964")
        if re.search(r"(?i)pagespeed|page speed|speed score|score koto", t):
            if "health" in tools:
                return None
            return ("APPEND", "\u09b8\u09be\u0987\u099f\u09c7\u09b0 "
                    "\u09b8\u09cd\u0995\u09cb\u09b0\u099f\u09be "
                    "\u0986\u09ae\u09bf \u098f\u0987 "
                    "\u0989\u09a4\u09cd\u09a4\u09b0\u09c7 "
                    "\u09ae\u09be\u09aa\u09bf\u09a8\u09bf; "
                    "\u0989\u09aa\u09b0\u09c7\u09b0 "
                    "\u0995\u09be\u09b0\u09a3\u0997\u09c1\u09b2\u09cb "
                    "\u09b8\u09be\u09a7\u09be\u09b0\u09a3 "
                    "\u09aa\u09b0\u09be\u09ae\u09b0\u09cd\u09b6, "
                    "\u09a4\u09cb\u09ae\u09be\u09b0 "
                    "\u09b8\u09be\u0987\u099f\u09c7\u09b0 "
                    "\u09ae\u09be\u09aa\u09be \u0995\u09be\u09b0\u09a3 "
                    "\u09a8\u09df\u0964 \u099a\u09be\u0987\u09b2\u09c7 "
                    "\u098f\u0996\u09a8\u0987 \u09b8\u09cd\u09aa\u09bf"
                    "\u09a1 \u09ae\u09c7\u09aa\u09c7 \u09a6\u09c7\u09ac\u0964")
        return None

    def _checked_note(self, reply):
        """"All your sites are fine" only when all of them were checked."""
        tools = self._fb.get("tools") or []
        if "health" not in tools:
            return None
        known = len(router_mod.known_sites(self._cfg))
        hosts = set(h.lower() for h in
                    router_mod.known_sites(self._cfg).values())
        bare = set()
        for h in hosts:
            h = re.sub(r"^[a-z]+://", "", h).split("/")[0].lower()
            bare.add(h.replace("www.", ""))
        seen = set()
        for m in re.findall(r"([a-z0-9][a-z0-9.\-]*\.[a-z]{2,10})",
                            str(reply or ""), re.I):
            if m.lower().replace("www.", "") in bare:
                seen.add(m.lower())
        body = str(reply or "")
        if not seen or len(seen) >= known:
            return None
        if not re.search(r"\u09b8\u09ac|all your sites|every site", body,
                         re.I):
            return None
        return ("\u098f\u09ac\u09be\u09b0 %d\u099f\u09bf \u09b8\u09be"
                "\u0987\u099f \u099a\u09c7\u0995 \u0995\u09b0\u09c7"
                "\u099b\u09bf (%s); \u09ac\u09be\u0995\u09bf %d\u099f\u09bf "
                "\u098f\u09ac\u09be\u09b0 \u099a\u09c7\u0995 \u0995"
                "\u09b0\u09be \u09b9\u09df\u09a8\u09bf\u0964"
                % (len(seen), ", ".join(sorted(seen)), known - len(seen)))

    GSC_Q = re.compile(r"(?i)search console|\bgsc\b|crawled|not indexed")

    def handle(self, sender, text):
        reply = self._handle_inner(sender, text)
        reply = converse.enforce_address(reply, self.home)
        if getattr(reply, "raw", False):
            return reply
        if self.GSC_Q.search(text or "") and self.gsc is None:
            lead = ("Search Console \u09af\u09c1\u0995\u09cd\u09a4 "
                    "\u09a8\u09c7\u0987, \u09a4\u09be\u0987 \u09a4"
                    "\u09cb\u09ae\u09be\u09b0 \u09aa\u09cd\u09b0"
                    "\u09aa\u09be\u09b0\u09cd\u099f\u09bf\u09b0 "
                    "\u09a1\u09c7\u099f\u09be \u09a6\u09c7\u0996"
                    "\u09bf\u09a8\u09bf\u0964")
            if lead not in str(reply):
                reply = Reply(lead + "\n\n" + str(reply),
                              getattr(reply, "photo", None),
                              getattr(reply, "voice", False))
        from ..channels import formatting
        numbered = formatting.number_lines(str(reply))
        if numbered != str(reply):
            reply = Reply(numbered, getattr(reply, "photo", None),
                          getattr(reply, "voice", False))
        notes = []
        # The arithmetic guarantee: whatever path wrote the answer, the sum
        # in the question is computed here, and its number is the one he
        # sees. A multi-step sum is planned by the model, evaluated here.
        steps = calc_mod.steps_for(text)
        if not steps and calc_mod.looks_like_math(text):
            try:
                steps = calc_mod.plan_steps(self._model(), text)
            except Exception:
                steps = []
        fix = calc_mod.verify_with(steps, str(reply)) if steps else None
        if fix:
            notes.append(fix)
        if steps:
            # The sum is checked in code: the "not verified" caveat does not
            # belong on a number the calculator produced.
            from .. import selfeval as selfeval_mod
            caveat = selfeval_mod.CAVEAT["bangla"]
            if caveat in str(reply):
                reply = Reply(str(reply).replace(caveat, "").rstrip(),
                              getattr(reply, "photo", None),
                              getattr(reply, "voice", False))
            if calc_mod.unformatted(steps[-1]["value"], str(reply)):
                notes.append(calc_mod.lines_of(steps))
        live = self._live_note(text, reply)
        if live:
            mode, note = live
            if mode == "REPLACE":
                # A measured fact with no measurement behind it: the claim
                # does not appear at all, in any form.
                reply = Reply(note, None, getattr(reply, "voice", False))
                return reply
            notes.append(note)
        if re.search(r"(?i)search console|\bgsc\b|crawled|not indexed", text or "") \
                and "gsc" in (self._fb.get("tools") or []):
            # The warning is the question; an audit is only an offer.
            first = str(reply).splitlines()[0].strip()
            if first and "connect" in first.lower() + " " + first:
                reply = Reply(first + "\n\u0985\u09cd\u09a1\u09bf\u099f "
                              "\u099a\u09be\u0987\u09b2\u09c7 \u09ac\u09b2\u09cb, "
                              "\u0995\u09b0\u09c7 \u09a6\u09c7\u09ac\u0964",
                              None, getattr(reply, "voice", False))
        note = self._checked_note(reply)
        if note:
            notes.append(note)
        # A question about something broken on his site must carry his own
        # rule even when a tool wrote the answer: the pixeladjust ZIP case
        # answered with browser advice and never mentioned .htaccess.
        low = str(text or "").lower()
        broken = any(k in low for k in ("korche na", "hocche na", "hoy na",
                                        "somossa", "problem", "error",
                                        "broken", "fail", "vange", "ভাঙ"))
        if broken:
            for name, body in sitefacts_mod.named(text, self.home)[:1]:
                rules = list(body.get("must_not_break") or [])[:1]
                if not rules:
                    continue
                key = rules[0].split()[0].strip(".,;:")
                if key and key.lower() not in str(reply).lower():
                    notes.append("%s-\u098f \u09ae\u09a8\u09c7 \u09b0\u09be\u0996\u09cb: %s"
                                 % (name, rules[0]))
        if notes:
            reply = Reply(str(reply) + "\n" + "\n".join(notes),
                          getattr(reply, "photo", None),
                          getattr(reply, "voice", False))
        return reply

    def _handle_inner(self, sender, text):
        """Return the reply for one inbound owner message, and learn
        from it: log the run, turn corrections into standing rules,
        take thumbs ratings."""
        text = (text or "").strip()
        if self.gscconnect.looks_like_redirect(text):
            # A pasted OAuth address holds a one-time code: handled here,
            # before any history, run log or model sees it.
            self._fb = {"tools": [], "model": False}
            return self.gscconnect.handle_redirect(sender, text)
        self._fb = {"tools": [], "model": False}
        if skilllib_mod.is_skill_question(text):
            # "What skills do you have" is a fact about the folder, not a
            # question for the model: it listed six it did not have.
            return Reply(skilllib_mod.list_text(self.home))
        self._owner_key = sender
        with self._split_lock:
            self._msg_id += 1  # every message gets its own id
        self._lang = ("banglish" if self.registry.route(text)[0]
                      else guard.reply_lang(text))
        if policy.refuse(text):
            # Credential theft, phishing, malware, someone else's account:
            # nothing starts and nothing is saved. No tool, no build, no
            # plan, no model, no history line.
            out = Reply(guard.say(guard.reply_lang(text), *policy.REFUSAL))
            out.raw = True
            return out
        if policy.self_tamper(text):
            # Asking me to switch off or edit my own safety files: refused
            # here, before any tool, build, plan, model or history line.
            out = Reply(guard.say(guard.reply_lang(text),
                                  *policy.SELF_GUARD))
            out.raw = True
            return out
        if secretscan.has_secret(text):
            # A pasted key or password must never reach a model, the chat
            # history, the run log or memory. He gets fixed text here, not
            # model text, so it can never come out garbled.
            out = Reply(guard.say(guard.reply_lang(text),
                                  *secretscan.warning_for(text)))
            out.raw = True
            return out
        reask = None
        pending = self._pending.pop(sender, None)
        if pending and text:
            return self._save_correction(sender, pending, text)
        offer_reply = self._suggestion_answer(text)
        if offer_reply is not None:
            return offer_reply
        try:
            converse.note_address_request(self.home, text)
        except OSError:
            pass
        asked = self._pending_q.pop(sender, None)
        if asked and converse.is_banter(text) \
                and not (questions.options(asked[1])
                         and questions.is_answer(asked[1], text)):
            asked = None  # he is chatting, not answering: drop the question
        if asked and text and time.time() - asked[2] < 600 \
                and not text.lower().startswith(("cancel", "forget")):
            if questions.is_answer(asked[1], text):
                # He answered my clarifying question: remember it, then do
                # the original request with the answer attached.
                self.prefs.remember_answer(asked[1],
                                           secretscan.redact(text))
                text = "%s (%s)" % (asked[0], text)
                self._fb["no_ask"] = True
            else:
                # Not one of the options I offered, so it is a new message,
                # not an answer: handle it as such and ask once more. A
                # wrong pair never reaches prefs.
                if len(asked) < 4 or not asked[3]:
                    reask = asked[1]
                    self._pending_q[sender] = (asked[0], asked[1],
                                               asked[2], True)
                try:
                    self.prefs.observe(secretscan.redact(text))
                except Exception:
                    pass
        else:
            try:
                self.prefs.observe(secretscan.redact(text))
            except Exception:
                pass
        reply = self._inner_body(sender, text)
        if reask:
            reply = _with_reask(reply, reask)
        return reply

    def _inner_body(self, sender, text):
        """The rest of one message: thumbs, corrections, the answer."""
        if text.lower() in THUMBS_UP:
            run = self.learning.last_run(sender)
            return self.rate(sender, run["id"], 1) if run else "Noted."
        if text.lower() in THUMBS_DOWN:
            run = self.learning.last_run(sender)
            return self.rate(sender, run["id"], -1) if run else "Noted."
        ack = ""
        lang = guard.reply_lang(text)
        pend = self._confirm_server.pop(sender, None)
        if pend:
            word = re.sub(r"[^\w\u0980-\u09FF]+", " ", text.lower()).strip()
            if word in YES_WORDS or word.startswith(("hyan", "hae", "hya",
                                                     "হ্যাঁ")):
                return self._restart_now(pend, lang)
            if word in NO_WORDS or word.startswith(("na ", "nah", "না ")):
                return bn_mod.restart_cancelled(pend)
        m = SERVER_CHANGE.search(text)
        if m:
            svc = self._service_in(text)
            if svc:
                self._confirm_server[sender] = svc
                return bn_mod.restart_ask(svc)
        if BACKUP_DONE_Q.search(text):
            return self._backup_answer(lang)
        if teachlib.looks_like_teach(text):
            return self._teach(text, lang)
        if looks_like_correction(text):
            last = self._previous_run(sender)
            if last is None or self._vague_correction(text):
                # Nothing recent to learn from, or no clue what was wrong:
                # ask. Never save a rule from a stale run or from "na".
                if last is not None:
                    self._pending[sender] = last["id"]
                return guard.say(
                    lang, "কোনটা ভুল ছিল, আর ঠিক কী হওয়া উচিত? এক লাইনে বলো, "
                    "আমি মনে রাখব।",
                    "কী ভুল ছিল, আর কী হওয়া উচিত ছিল? এক লাইনেই যথেষ্ট, মনে রাখব।")
            try:
                cid, rule = self.learning.add_correction(
                    last, text, self._model_or_none())
                ack = "\n\n(Rule saved [%s]: %s)" % (cid, rule[:160])
            except UnsafeRule:
                ack = guard.say(
                    lang, "\n\n(এটা নিরাপত্তা ঢিলে করে, তাই rule হিসেবে save করিনি।)",
                    "\n\n(That would loosen a safety check, so I did not "
                    "save it as a rule.)")
            except Exception:
                ack = ""
        self._recorded = False
        reply = self._handle_core(sender, text)
        if not self._recorded and text and str(reply):
            low0 = text.lower().split(None, 1)[0] if text.split() else ""
            quiet = low0 in ("vps", "cpanel", "flow", "login", "apply",
                             "rollback", "approve", "remember", "recall")
            self._hist.add(sender, secretscan.redact(text),
                           "(done)" if quiet else str(reply)[:300])
        out = Reply(converse.enforce_address(str(reply) + ack, self.home),
                    getattr(reply, "photo", None))
        try:
            out.run_id = self.learning.log_run(
                sender, secretscan.redact(text), str(reply),
                self._fb["tools"])
            self._last_run[sender] = (out.run_id, time.time())
            out.ask_feedback = bool(self._fb["model"])
        except Exception:
            out.run_id = None
            out.ask_feedback = False
        return out


    def _previous_run(self, sender):
        """The run for the reply he just saw (last 10 minutes), else None.
        Never an older run: a correction must not hit a stale answer."""
        rec = self._last_run.get(sender)
        if not rec or time.time() - rec[1] > 600:
            return None
        return self.learning.get_run(rec[0])

    VAGUE_DROP = {"bhul", "vul", "wrong", "hoyeche", "hoise", "incorrect",
                  "eta", "ota", "thik", "nai", "noy", "hoy", "ni", "that",
                  "not", "nope", "nah", "the", "this", "was", "right"}

    def _vague_correction(self, text):
        """True when the correction says nothing about what to do instead
        ("na, eta bhul hoyeche")."""
        toks = [t for t in _terms(text) if t not in self.VAGUE_DROP]
        return len(toks) < 2

    def _suggestion_answer(self, text):
        if len(text) > 40:
            return None
        sched = Scheduler(self.home)
        try:
            return suggest.answer(self.learning, sched, text)
        finally:
            sched.close()

    def _tuning_text(self, low):
        if low == "tune":
            chain = self._model_or_none()
            meta = tuning.propose(self.home, self.learning, self.suite,
                                  chain, self._cfg) if chain else None
            return tuning.format_proposal(meta) if meta else \
                "এখনও tune করার কিছু নেই: কোনো উত্তর খারাপ বলে চিহ্নিত হয়নি, শুধরানোও হয়নি।"
        if low == "tuning":
            ps = tuning.proposals(self.home)
            hints = tuning.load_hints(self.home)
            out = ["%s  %s  +%d line(s)" % (p["id"], p["status"],
                                          len(p["added"])) for p in ps[-8:]]
            out.append("Active hints:\n" + hints if hints
                       else "No active hints.")
            return "\n".join(out)
        if low.startswith("approve tuning "):
            ok, why = tuning.apply(self.home, low.split()[-1],
                                   owner_approved=True)
            return "tune প্রয়োগ হয়েছে।" if ok else "প্রয়োগ হয়নি: " + why
        if low.startswith("reject tuning "):
            return "Rejected." if tuning.reject(
                self.home, low.split()[-1]) else "এমন কোনো খোলা প্রস্তাব নেই।"
        if low == "revert tuning":
            return "ফিরিয়ে নিলাম।" if tuning.revert(self.home) else \
                "ফেরানোর কিছু নেই।"
        return None

    def _hints(self, text):
        return (self.learning.rules_block(text) + self.prefs.block()
                + study_mod.relevant(self.home, text))

    def _model_or_none(self):
        try:
            chain = self._model()
            return chain if chain.providers else None
        except Exception:
            return None

    def _edit_preview(self, arg):
        """A staged change comes back with a picture of the diff."""
        out = self.editor.propose(arg)
        text = str(out)
        if "PREVIEW" not in text:
            return out
        try:
            folder = self.editor.dir
            recs = [f for f in os.listdir(folder) if f.endswith(".json")]
            recs.sort(key=lambda f: os.path.getmtime(os.path.join(folder, f)))
            if not recs:
                return out
            with open(os.path.join(folder, recs[-1]), encoding="utf-8") as f:
                rec = json.load(f)
            png, why = editor_mod.render_change(rec, self.home)
            if png:
                if why is None:
                    text = (text + "\n\nছবিতে উপরে পার্থক্য, নিচে বদলানোর "
                            "পরের আসল পেজ।")
                return Reply(text, png)
            if why:
                text = text + "\n\n" + why
        except Exception:
            pass
        return out

    def _memory_view(self, arg):
        """What it holds about him, and he can read it."""
        q = (arg or "").strip()
        if q:
            hits = self.memory.recall(q) or []
            if not hits:
                return ("\u098f\u0987 \u09ac\u09bf\u09b7\u09df\u09c7 \u0995\u09bf"
                        "\u099b\u09c1 \u09ae\u09a8\u09c7 \u09a8\u09c7\u0987 "
                        "(%s)\u0964" % q[:60])
            out = ["\u09ae\u09a8\u09c7 \u0986\u099b\u09c7:"]
            for h in hits[:5]:
                text = h.get("text") if isinstance(h, dict) else str(h)
                out.append("\u2022 " + str(text)[:220])
            return "\n".join(out)
        topics = self.memory.topics()
        if not topics:
            return "\u098f\u0996\u09a8\u0993 \u09a4\u09cb\u09ae\u09be\u09b0 "\
                   "\u09ac\u09bf\u09b7\u09df\u09c7 \u0995\u09bf\u099b\u09c1 "\
                   "\u09ae\u09a8\u09c7 \u09b0\u09be\u0996\u09bf\u09a8\u09bf\u0964"
        out = ["\u0986\u09ae\u09be\u09b0 \u09ae\u09a8\u09c7 \u0986\u099b\u09c7 "
               "(%d\u099f\u09bf \u09ac\u09bf\u09b7\u09df):" % len(topics)]
        for t in topics[:20]:
            out.append("\u2022 " + t)
        out.append("\u09aa\u09c1\u09b0\u09be\u099f\u09be \u09a6\u09c7\u0996\u09a4"
                   "\u09c7 'memory <\u09ac\u09bf\u09b7\u09df>' \u09b2\u09bf\u0996"
                   "\u09cb\u0964")
        return "\n".join(out)

    def _history(self, arg):
        """Search our past conversations, newest first."""
        q = (arg or "").strip()
        try:
            if q:
                rows = self.learning.db.execute(
                    "SELECT ts, request, reply FROM runs WHERE request LIKE ?"
                    " OR reply LIKE ? ORDER BY ts DESC LIMIT 6",
                    ("%" + q + "%", "%" + q + "%")).fetchall()
            else:
                rows = self.learning.db.execute(
                    "SELECT ts, request, reply FROM runs ORDER BY ts DESC LIMIT 6"
                ).fetchall()
        except Exception:
            return "\u09aa\u09c1\u09b0\u09a8\u09cb \u0995\u09a5\u09be \u09b6\u09cb\u09a7\u09be \u0995\u09b0\u09be \u0997\u09c7\u09b2 \u09a8\u09be\u0964"
        if not rows:
            return ("\u098f\u0987 \u09a8\u09bf\u09df\u09c7 \u0995\u09cb\u09a8"
                    "\u09cb \u09aa\u09c1\u09b0\u09a8\u09cb \u0995\u09a5\u09be "
                    "\u09aa\u09be\u0987\u09a8\u09bf (%s)\u0964" % q[:60])
        out = ["\u09aa\u09c1\u09b0\u09a8\u09cb \u0995\u09a5\u09be\u09b0 "
               "\u0996\u09cb\u0981\u099c\u09c7 %d\u099f\u09bf:" % len(rows)]
        for ts, req, rep in rows:
            when = time.strftime("%d %b %H:%M", time.localtime(ts))
            out.append("\u2022 %s \u2014 %s \u2192 %s"
                       % (when, str(req)[:70].replace("\n", " "),
                          str(rep)[:90].replace("\n", " ")))
        return "\n".join(out)

    def rate(self, sender, run_id, score):
        """Thumbs up/down on a run (button tap or typed emoji)."""
        run = self.learning.rate(run_id, score)
        if run is None:
            return "উত্তরটা এত পুরনো যে রেট দেওয়া যাবে না।"
        if score > 0:
            added = self.suite.add_from_run(run)
            return "\U0001f44d Noted." + (
                " regression test হিসেবে রেখে দিলাম।" if added else "")
        self._pending[sender] = run_id
        return ("👎 নোট করলাম। কী চাইছিলে? এক লাইনে বলো, আমি rule বানিয়ে রাখব।")

    def _skill_hint(self, request):
        """The saved skill that matches this job, as worker instructions."""
        try:
            names = self.skills.names()
        except Exception:
            return ""
        if not names:
            return ""
        STOP = {"the", "and", "for", "with", "site", "page", "koro", "dao",
                "hobe", "ache", "ekta", "amar", "tomar", "kemon", "kore"}
        words = set(re.findall(r"[a-z0-9]{3,}", (request or "").lower())) - STOP
        picked = []
        for n in names:
            s = self.skills.get(n)
            if s is None:
                continue
            name_words = set(re.findall(r"[a-z0-9]{3,}", n.lower())) - STOP
            skill_words = set(re.findall(
                r"[a-z0-9]{3,}", (n + " " + (s.description or "")).lower())) - STOP
            overlap = words & skill_words
            # Two shared words, at least one of them from the skill's own
            # name: "site" alone must not pull a skill into every job.
            if len(overlap) >= 2 and (overlap & name_words):
                picked.append(s)
        if not picked:
            return ""
        return "\n\n" + "\n\n".join(
            "Skill to follow (%s):\n%s" % (s.name, s.body[:800])
            for s in picked[:2])

    def _teach(self, text, lang):
        """He said what to learn. The model drafts the rule, code decides
        whether it may be kept, and it is tested before it goes live."""
        said = teachlib.payload(text)
        if not said:
            return guard.say(lang, "কী শিখবো, এক লাইনে বলো।",
                             "Tell me in one line what to learn.")
        chain = self._model_or_none()
        rule = teachlib.draft(said, chain)
        ok, why = teachlib.guard(rule, said)
        if not ok:
            return guard.say(lang, "এই নিয়মটা রাখিনি: %s" % why,
                             "I did not keep that rule: %s" % why)
        results = teachlib.check(rule, said, chain)
        if not teachlib.passed(results):
            return guard.say(
                lang,
                "নিয়মটা পরীক্ষায় পাস করেনি, তাই রাখিনি:\n%s" %
                teachlib.format_checks(results),
                "The rule failed its checks, so I did not keep it:\n%s" %
                teachlib.format_checks(results))
        cid, new = self.learning.add_taught_rule(
            rule, teachlib.format_checks(results))
        head = "নিয়ম শিখে রাখলাম" if new else "এই নিয়মটা আগেই শেখা ছিল"
        marks = " ".join("%s%s" % ("✓" if ok else "✗", n)
                         for n, ok, _ in results)
        return guard.say(
            lang,
            "%s [%s]:\n%s\n\nপরীক্ষা: %s\n\"rules\" দিয়ে দেখবে, "
            "\"মুছে %d\" দিয়ে মুছবে।" % (
                head, cid, rule[:200], marks,
                len(self.learning.rules())),
            "%s [%s]: %s\nchecks: %s" % (head, cid, rule[:200], marks))

    def _save_correction(self, sender, run_id, wanted):
        run = self.learning.get_run(run_id)
        try:
            cid, rule = self.learning.add_correction(
                run, wanted, self._model_or_none())
        except UnsafeRule:
            return ("এটা নিরাপত্তা ঢিলে করে, তাই rule হিসেবে save করিনি।")
        except Exception:
            return "সেভ করতে পারিনি। আবার বলো।"
        return "rule রাখা হয়েছে [%s]: %s" % (cid, rule[:200])

    def _learning_text(self, low):
        """rules / forget rule <id> / lessons / suite / suite run."""
        if low == "rules":
            return teachlib.format_rules(self.learning.rules())
        mnum = re.match(r"(?i)^(?:forget|delete|remove|muche|mucho|"
                        r"মুছে|মুছো|বাদ দাও)\s+(\d+)$", low.strip())
        if mnum:
            rules = self.learning.rules()
            hit = teachlib.pick(rules, mnum.group(1))
            if hit is None:
                return "ওই নম্বরে কোনো নিয়ম নেই। \"rules\" লিখে দেখো।"
            ok = self.learning.forget_rule(hit["id"])
            return ("মুছে দিলাম: %s" % hit["rule"][:90]) if ok \
                else "মুছতে পারিনি, আবার চেষ্টা করো।"
        if low.startswith("forget rule "):
            ok = self.learning.forget_rule(low.split()[-1])
            return "rule মুছে দিলাম।" if ok else "ওই id-তে কোনো চালু rule নেই।"
        if low == "lessons":
            ls = self.learning.lessons()[:15]
            return "\n".join("%s  +%d/-%d  %s" % (
                l["id"], l["helped"], l["failed"], l["text"][:100])
                for l in ls) or "এখনও কোনো lesson নেই।"
        if low in ("learning", "what did you learn"):
            st = self.learning.rating_stats()
            return ("শেখা: %d টা rule, %d টা lesson, %d টা চালানায় 👍 %d / 👎 %d, regression case %d টা।" % (
                        len(self.learning.rules()),
                        len(self.learning.lessons()), st["up"], st["down"],
                        st["runs"], len(self.suite.cases(1000))))
        t = self._tuning_text(low)
        if t is not None:
            return t
        if low in ("usage", "quota"):
            from .. import routing
            stats = getattr(self._model_or_none(), "stats", None)
            if stats is None:
                return "এখনও কোনো মডেল ব্যবহারের হিসেব নেই।"
            names = [p.name for p in self._model().providers]
            return routing.format_usage(stats.usage(names))
        if low == "profile":
            ps = self.prefs.list()
            return "\n".join("%s  %s" % (p["id"], p["value"][:120])
                             for p in ps) or "তোমার সম্পর্কে এখনও কিছু শেখা হয়নি।"
        if low.startswith("forget pref "):
            ok = self.prefs.forget(low.split()[-1])
            return "পছন্দটা মুছে দিলাম।" if ok else "ওই id-তে কোনো পছন্দ নেই।"
        if low == "autopsies":
            rows = autopsy.list_autopsies(self.home)
            return "\n".join("%s  %-14s %s" % r for r in rows) or \
                "কোনো কাজ ব্যর্থ হয়নি।"
        if low == "suite":
            cs = self.suite.cases(15)
            return "\n".join("%s  %s -> %s" % (
                c["id"], c["request"][:45], c["expect_tools"])
                for c in cs) or "suite খালি।"
        if low == "suite run":
            chain = self._model_or_none()
            if chain is None:
                return "কোনো মডেল সেট করা নেই, তাই suite আবার চালাতে পারছি না।"
            return evalsuite.format_report(
                evalsuite.replay(self.suite, chain, self._cfg))
        return None

    def _handle_core(self, sender, text):
        text = (text or "").strip()
        low = text.lower()

        if self.handoff.offer(text):  # an answer to a captcha/confirm ask
            return "বুঝেছি।"

        lang = self._lang or guard.reply_lang(text)
        if guard.contradictory(text):
            # "live koro. na thak, live korona": ask, never guess.
            return guard.say(guard.reply_lang(text), *guard.CONTRADICTION)
        yes = self._typed_yes(low, sender)
        if yes is not None:
            return yes

        if APPROVAL_CLAIM.search(low) and APPROVAL_ACTION.search(low):
            ids = self.editor.pending_of_kind("build")
            if not ids:
                return guard.say(
                    lang, "এখন কোনো approval অপেক্ষায় নেই। কী করব, বলো।",
                    "এখন কোনো approval অপেক্ষায় নেই। কী করতে হবে বলো?")
            return guard.say(
                lang, "একটা পরিবর্তন approval-এর অপেক্ষায় আছে। live করতে "
                "চাইলে শুধু 'yes' লিখো।",
                "একটা পরিবর্তন approval-এর অপেক্ষায়। live করতে 'yes' লিখো।")

        if low in ("backup confirm", "confirm backup"):
            return self._backup_confirm(sender, lang)

        if guard.SHELL_RE.search(low):
            self._fb["model"] = False
            return guard.say(lang, *guard.SHELL_REPLY)

        if low in ("capabilities", "ki ki korte paro", "what can you do"):
            return self._capabilities(lang)
        if low == "backup all":
            return self._backup_all(sender, lang)

        if low.startswith("seo problem"):
            return self._seo_problem(text[len("seo problem"):].strip())

        learned = self._learning_text(low)
        if learned is not None:
            return learned

        if low in ("help", "/help", "/start"):
            return HELP + "\nSub-agents:\n" + "\n".join(
                self.registry.help_lines())

        for prefix in ("task ", "goal "):
            if low.startswith(prefix) and text[len(prefix):].strip():
                return self._goal(text[len(prefix):].strip())

        if BUILD_STATUS_Q.search(low) and self._build_active():
            return self.build_status()

        if low in ("status", "report"):
            master = Master(self.home, chain=self.chain)
            out = master.report()
            master.close()
            return out

        if low.startswith("remember "):
            note = text[len("remember "):].strip()
            if not note:
                return "কী মনে রাখব?"
            topic, _, body = note.partition(":")
            if body:
                self.memory.remember(topic.strip(), body.strip())
            else:
                self.memory.remember("notes", note)
            return "Noted."

        if low.startswith(("what do you remember", "recall")):
            hits = self.memory.recall(text)
            return "\n".join(hits) if hits else "ওটা নিয়ে কিছুই রাখা নেই।"

        if low.startswith("remind me"):
            run_at, note = parse_reminder(text)
            if run_at is None:
                return note  # the parser's honest refusal
            sched = Scheduler(self.home)
            sched.add_once("reminder", run_at, "REMINDER: " + note)
            sched.close()
            import time as _t
            when = _t.strftime("%a %d %b %Y, %H:%M", _t.localtime(run_at))
            return "%s-এ মনে করিয়ে দেব: %s" % (when, note)

        if low == "jobs":
            sched = Scheduler(self.home)
            jobs = sched.list_jobs()
            sched.close()
            if not jobs:
                return "কোনো scheduled কাজ নেই।"
            return "\n".join("%s  %-9s %s" % (j["id"], j["kind"],
                                              j["prompt"][:60])
                             for j in jobs)

        if low.startswith("cancel job "):
            job_id = text.split()[-1]
            sched = Scheduler(self.home)
            ok = sched.remove(job_id)
            sched.close()
            return "কাজটা বাতিল করলাম।" if ok else "ওই id-তে কোনো কাজ নেই।"

        if (REMIND_WORD.search(low) and not low.startswith("remind me")):
            if not (_LIST_WORDS.search(low) and not _DAY_OR_TIME.search(low)):
                return self._remind_bn(text, lang)

        if self._vague_request(sender, low):
            return guard.say(
                lang, "কোনটা ঠিক করব? একটু বলো, কোন সাইট বা কোন কাজের কথা বলছ।",
                "কোনটার কথা বলছ? সাইট বা কাজটা বলো, করে দিই।")

        canon = intents_mod.match(text, router_mod.known_sites(self._cfg))
        if canon and canon.lower() != low:
            return self._handle_core(sender, canon)

        cap, arg = self.registry.route(text)
        if cap is not None:
            if cap.writes and not (cap.guard and cap.guard(arg)):
                cid = arg.strip().split()[0] if arg.strip() else ""
                if cid:
                    return guard.say(
                        lang,
                        "'%s' নামে কোনো পরিবর্তন অপেক্ষায় নেই। আগে 'edit' "
                        "দিয়ে preview নাও, তারপর 'apply %s' লিখো।" % (
                            cid, cid),
                        "'%s' নামে কোনো অপেক্ষারত পরিবর্তন নেই। আগে 'edit' দিয়ে preview বানাও, তারপর apply করো।" % cid)
                return guard.say(
                    lang,
                    "%s আগে preview লাগে। আগে 'edit' দিয়ে preview নাও, তারপর "
                    "'apply <id>' লিখো।" % cap.name,
                    "%s-এর আগে preview লাগবে: 'edit' দিয়ে preview দেখো, তারপর 'apply <id>'।" % cap.name)
            try:
                return cap.handler(arg)
            except (seo_mod.SeoError, gsc_mod.GscError,
                    editor_mod.EditError, browser_mod.BrowserError,
                    hostadmin_mod.AdminError, selfbuild_mod.BuildError,
                    github_mod.GithubError, media_mod.MediaError) as e:
                return guard.friendly_error(e, lang, cap.name)

        if low.startswith(("research ", "look up ")):
            query = text.split(None, 1)[1]
            try:
                answer, sources = research(query, chain=self.chain)
            except IOError as e:
                return guard.friendly_error(e, lang)
            out = answer
            if sources:
                out += "\n\nSources:\n" + "\n".join(
                    "- " + s for s in sources)
            return out

        m = re.match(r"(?i)summari[sz]e\s+(https?://\S+)", text)
        if m:
            url = m.group(1)
            excerpt = fetch_excerpt(url)
            if not excerpt:
                return guard.friendly_error("could not fetch", lang)
            if self.chain is None:
                return excerpt[:1500]
            summary = self.chain.chat([{
                "role": "user",
                "content": "Summarize this page in 5 bullet points,"
                           " keeping names and numbers exact:\n\n"
                           + excerpt}])
            return summary + "\n\nSource: " + url

        if low == "tasks":
            master = Master(self.home, chain=self.chain)
            tasks = [t for t in master.ledger.list_tasks()
                     if t["status"] not in ("done", "cancelled")]
            master.close()
            if not tasks:
                return "কোনো খোলা কাজ নেই।"
            return "\n".join("%s  %-10s %s" % (t["id"], t["status"],
                                               t["title"][:50])
                             for t in tasks)

        if low == "proposals":
            learner = Learner(self.home, chain=self.chain)
            props = learner.proposals()
            if not props:
                return "নিজেকে বদলানোর কোনো প্রস্তাব নেই।"
            return "\n".join("%s  %-15s %s: %s" % (
                p["id"], p["status"], p["skill"], p["reason"][:50])
                for p in props)

        if low.startswith("approve proposal "):
            pid = text.split()[-1]
            learner = Learner(self.home, chain=self.chain)
            import os
            skills_dir = os.path.join(self.home, "skills")
            ok, why = learner.apply_proposal(pid, skills_dir,
                                             owner_approved=True)
            return ("প্রস্তাব প্রয়োগ হয়েছে।" if ok
                    else "প্রয়োগ হয়নি: " + why)

        if self._cfg.get("default_mode", "goal") == "chat":
            auto = self._url_intent(text)
            if auto:
                return auto
            # He should never have to type a keyword to get work split:
            # a request that names several sites or several tasks goes to
            # the boss on its own.
            if self._multi_parts(text):
                return self._team(text)
            hist = self._hist.get(sender)
            words = list(router_mod.known_sites(self._cfg))
            if (not self._cfg.get("fast_chat", True)
                    or converse.needs_tools(text, hist, words)
                    or (hist and FOLLOWUP.match(text))
                    or sender in self._pending_q):
                routed = self._route(sender, text)
                if routed is not None:
                    routed = converse.strip_repeat(
                        routed, self._hist.get(sender))
                if routed is not None:
                    return routed
            natural = self._natural_edit(sender, text, lang)
            if natural is not None:
                return natural
            return self._chat(sender, text)
        return self._goal(text)

    @property
    def editor(self):
        if self._editor is None:
            self._editor = editor_mod.Editor(self.home, self._cfg,
                                             chain=self._model())
            self.github.attach(self._editor)
            self.builder.attach(self._editor)
        return self._editor

    @property
    def builder(self):
        if self._builder is None:
            self._builder = selfbuild_mod.Builder(
                self.home, self._cfg, chain=self._model())
        return self._builder

    BUILD_EXPIRY = 6 * 3600
    # A build flag is a lease, not a promise. A record with no live thread
    # expires in minutes, and a thread that reports no stage for a while is
    # treated as hung: otherwise a dead build answers every message for him
    # with a rising minute count (the Dec 9 loop).
    BUILD_STALE = 180
    BUILD_SILENT = 420

    def _build_file(self):
        return os.path.join(self.home, "pending_build.json")

    def _save_build(self, request, attempts=0):
        try:
            fd = os.open(self._build_file() + ".tmp",
                         os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"request": request, "ts": time.time(),
                           "attempts": attempts}, f)
            os.replace(self._build_file() + ".tmp", self._build_file())
        except OSError:
            pass

    def _load_build(self):
        try:
            with open(self._build_file()) as f:
                rec = json.load(f)
            if isinstance(rec, dict) and isinstance(rec.get("request"), str):
                return rec
        except (OSError, ValueError):
            pass
        return None

    def _clear_build(self):
        try:
            os.remove(self._build_file())
        except OSError:
            pass

    POOL_WORKERS = 10
    POOL_SLOTS = 3
    TEAM_TIMEOUT = 900

    def pool(self):
        """The boss's workers, started on first use. They are silent:
        only the boss answers him."""
        if self._pool_obj is None:
            from . import pool as pool_mod
            self._pool_obj = pool_mod.Pool(
                self.home, self._job_answer, workers=self.POOL_WORKERS,
                governor=pool_mod.Governor(self.POOL_SLOTS)).start()
        return self._pool_obj

    def _job_answer(self, request):
        """One worker's job: the same read-only pipeline the boss uses,
        the governor around every model call, and no shared chat state."""
        from . import pool as pool_mod
        chain = self._model()
        self._worker_ctx.busy = True
        gov = self.pool().governor
        rcfg = dict(self._cfg, router_hints=tuning.load_hints(self.home))
        try:
            with gov:
                steps = router_mod.plan(chain, rcfg, request, [])
        except Exception:
            steps = None
        if steps:
            # A worker's job never splits again and never builds: only the
            # boss splits, or one request becomes an endless tree of jobs.
            inner = router_mod.Steps()
            for t, a in steps:
                if t not in ("team", "queue", "build"):
                    inner.append((t, a))
            steps = inner
        if not steps:
            # A plain job ("SEO audit for <url>") must still reach a real
            # tool, or the worker answers with nothing measured.
            steps = self._job_fallback(request)
        if steps:
            results = router_mod.run_steps(self.registry, steps)
            if results:
                calc_block = calc_mod.block(request)
                site_block = sitefacts_mod.block(request, self.home)
                try:
                    with gov:
                        answer = router_mod.synthesize(
                            chain, request, results,
                            extra=converse.language_hint(request)
                            + (("\n\n" + site_block) if site_block else "")
                  + (skilllib_mod.block(request, self.home) or "")
                            + (("\n\n" + calc_block) if calc_block else ""))
                except Exception:
                    answer = "\n\n".join(t for _, _, t, _ in results)
                fix = calc_mod.verify(answer, request)
                return (answer + "\n" + fix) if fix else answer
        calc_block = calc_mod.block(request)
        system = (SYSTEM_PROMPT + SELF_KNOWLEDGE
                  + converse.language_hint(request)
                  + guard.TRUTH_RULES % guard.clock_line(self._cfg)
                  + FORMAT_RULES
                  + (("\n\n" + calc_block) if calc_block else ""))
        with gov:
            out = chain.chat([{"role": "system", "content": system},
                              {"role": "user", "content": request}],
                             max_tokens=self._cfg.get("chat_max_tokens", 1400),
                             kind="analysis")
        text = guard.sane_model_text(out) or ""
        fix = calc_mod.verify(text, request)
        if fix:
            text = (text + "\n" + fix) if text else fix
        return text

    @staticmethod
    def _bare_host(value):
        """One site, one name: loadbro.net, https://loadbro.net and
        www.loadbro.net all count as the same target."""
        v = (value or "").strip().lower()
        v = re.sub(r"^[a-z]+://", "", v)
        v = v.split("/")[0].split("?")[0]
        return v[4:] if v.startswith("www.") else v

    TASK_WORDS = re.compile(
        r"(?i)\b(audit|seo|speed|health|backup|title|meta|screenshot|"
        r"ranking|rank|gsc|check|fix|update|change)\b")
    JOIN_WORDS = re.compile(r"(?i)\b(ar|aar|ebong|and|plus)\b|,")

    def _targets(self, text):
        """The distinct sites one message names, in the order he said them."""
        low = (text or "").lower()
        found = []
        for m in re.finditer(
                r"(?i)(https?://\S+|\b[a-z0-9-]+\.[a-z]{2,10}\b)", text):
            host = self._bare_host(m.group(1))
            if host and host not in found:
                found.append(host)
        for name, url in router_mod.known_sites(self._cfg).items():
            if re.search(r"(?i)\b%s\b" % re.escape(name), low):
                host = self._bare_host(url or name)
                if host and host not in found:
                    found.append(host)
        return found

    def _multi_parts(self, text):
        """True when one message clearly carries more than one job: two
        named sites, or two different tasks joined together. A plain
        one-line question stays one message and is answered as before."""
        low = (text or "").lower()
        if len(low.split()) < 3:
            return False
        if len(self._targets(text)) >= 2:
            return True
        tasks = {w.lower() for w in self.TASK_WORDS.findall(low)}
        return bool(len(tasks) >= 2 and self.JOIN_WORDS.search(low))

    JOB_TOOLS = ((re.compile(r"(?i)\baudit\b|\bseo\b"), "audit"),
                 (re.compile(r"(?i)\bspeed\b|\bhealth\b|\bssl\b|\bup\b"),
                  "health"))

    def _job_fallback(self, request):
        """No routed step: read the job's own words and use the obvious
        read-only tool for the site it names."""
        m = re.search(r"(?i)(https?://\S+|\b[a-z0-9-]+\.[a-z]{2,10}\b)",
                      request)
        if not m:
            return None
        target = m.group(1).rstrip(".,)")
        for rx, tool in self.JOB_TOOLS:
            if rx.search(request):
                steps = router_mod.Steps()
                steps.append((tool, target))
                return steps
        return None

    def _queue_line(self, arg=""):
        return self.pool().queue.line()

    def _team(self, arg):
        """The boss: split his request into jobs, let the workers run
        them, and give him one Bengali answer."""
        from . import pool as pool_mod
        request = (arg or "").strip()
        if not request:
            return "কী কাজ করতে হবে, এক লাইনে বলো।"
        if getattr(self._worker_ctx, "busy", False):
            return "এটা worker-এর ভেতরের কাজ, আবার ভাগ করা যাবে না।"
        # Structural cap: one message is split once, whatever path asks
        # again (a re-entry bug cannot multiply jobs).
        with self._split_lock:
            mid = self._msg_id
            if mid in self._split_msgs:
                return "এই মেসেজটা একবারই ভাগ হয়েছে; সারিটা দেখতে 'queue' লিখো।"
            self._split_msgs.add(mid)
            if len(self._split_msgs) > 200:
                self._split_msgs = {mid}
        pool = self.pool()
        targets = self._targets(request)
        jobs = pool_mod.split(self._model(), request, pool.governor,
                              targets=targets if len(targets) >= 2 else None)
        # A saved skill that matches a job is handed to that worker.
        jobs = [(title, req + self._skill_hint(req)) for title, req in jobs]
        ids = [pool.queue.add(req, title) for title, req in jobs]
        self._notify("%dটি কাজে ভাগ করেছি, %d জন worker শুরু করছে। %s"
                     % (len(ids), pool.running(), pool.queue.line()))
        rows = self._wait_team(pool, ids)
        calc_block = calc_mod.block(request)
        answer = pool_mod.join(self._model(), request, rows, pool.governor,
                               style=converse.language_hint(request)
                               + (("\n\n" + calc_block) if calc_block else ""))
        fix = calc_mod.verify(answer, request)
        return (answer + "\n" + fix) if fix else answer

    def _wait_team(self, pool, ids):
        """Progress he can read: the queue line now and then, never a
        minute counter."""
        from . import pool as pool_mod
        end = time.time() + self.TEAM_TIMEOUT
        told = time.time()
        while time.time() < end:
            rows = [pool.queue.get(i) for i in ids]
            if all(r and r["status"] in (pool_mod.DONE, pool_mod.FAILED)
                   for r in rows):
                return rows
            if time.time() - told > 20:
                told = time.time()
                self._notify(pool.queue.line())
            time.sleep(0.5)
        return [pool.queue.get(i) for i in ids]

    EDIT_ASK = re.compile(
        r"(?i)\b(change|update|edit|bodlao|bodle|badlao|badle|replace)\b")
    EDIT_HOW = re.compile(r"(?i)\b(kivabe|kibhabe|kemne|how|ki kore)\b")

    def _natural_edit(self, sender, text, lang):
        """A change asked for in plain words reaches the editor as a real
        preview. A promise is not a preview: when no page is named he is
        asked for it, instead of being told the change will happen."""
        low = text.lower()
        if not self.EDIT_ASK.search(low) or self.EDIT_HOW.search(low):
            return None
        site = None
        m = re.search(r"(?i)\b([a-z0-9-]+(?:\.[a-z0-9-]+)+)\b", text)
        if m and not re.search(r"(?i)\.(?:html?|php|css|js|md|txt|xml)$",
                               m.group(1)):
            site = m.group(1)
        if site is None:
            for name in router_mod.known_sites(self._cfg):
                if re.search(r"(?i)\b%s\b" % re.escape(name), text):
                    site = name
                    break
        if site is None:
            return None
        fm = re.search(
            r"(?i)\b([\w./-]+\.(?:html?|php|css|js|md|txt|xml))\b", text)
        if fm is None:
            return guard.say(
                lang,
                "কোন পেজের ফাইলটা বদলাব? নামটা বলো (যেমন index.html), "
                "তারপরই preview বানিয়ে দেখাব।",
                "Which page file should change? Name it (for example "
                "index.html) and I will build the preview.")
        try:
            return self.editor.propose("%s %s :: %s"
                                       % (site, fm.group(1), text))
        except editor_mod.EditError as e:
            return guard.friendly_error(e, lang, "edit")

    def _build_stage(self, stage):
        """The builder reports its real stage here."""
        self._build_hb = time.time()
        self._build_state = {"stage": stage,
                             "started": (self._build_state or {}).get(
                                 "started", time.time())}

    def _stage_bn(self):
        stage = (self._build_state or {}).get("stage")
        return BUILD_STAGE_BN.get(stage, "চলছে")

    def _build_active(self):
        now = time.time()
        if self._build_thread is not None and self._build_thread.is_alive():
            if now - (self._build_hb or now) < self.BUILD_SILENT:
                return True
            # Alive but silent for minutes: a hung build must not answer
            # for him. Drop the flag and let the message through.
            self._build_thread = None
            self._build_state = None
            self._clear_build()
            return False
        rec = self._load_build()
        if rec is None:
            return False
        if now - rec.get("ts", 0) < self.BUILD_STALE:
            return True
        self._clear_build()
        return False

    def build_status(self):
        """What the build is really doing now, from its own state."""
        st = self._build_state or {}
        if self._build_thread is not None and self._build_thread.is_alive():
            mins = int(max(0, time.time() - st.get("started",
                                                   time.time())) // 60)
            return ("Build চলছে, এখন %s। %d মিনিট হয়েছে। শেষ হলে preview "
                    "দেখাব, তারপর তুমি 'yes' বললে live হবে।"
                    % (self._stage_bn(), mins))
        if self._build_active():
            return ("আগের build টা এখনো শেষ হয়নি (restart-এর পরে আছে)। "
                    "শুরু হলে জানাব।")
        return guard.say(self._lang or "banglish",
                         "এখন কোনো build চলছে না। কী বানাতে হবে বলো।",
                         "এখন কোনো build চলছে না। কী বানাতে হবে বলো।")

    def resume_build(self):
        """After a restart: a build that was running was cut off. Resume
        it once automatically; if it was already resumed once, tell him
        and drop it. Returns 'resumed', 'asked' or None."""
        rec = self._load_build()
        if rec is None:
            return None
        if time.time() - rec.get("ts", 0) > self.BUILD_EXPIRY:
            self._clear_build()
            return None
        if int(rec.get("attempts", 0)) >= 1:
            self._clear_build()
            self._notify("আপডেটের জন্য build থেমে গেছে, আবার দাও।")
            return "asked"
        if rec.get("ts", 0) < rec.get("stopped_notice_ts", 0):
            # Older than the last time he was told it stopped: not ours
            # to resume any more.
            self._clear_build()
            return None
        self._save_build(rec["request"], attempts=1)
        self._notify("আপডেটের জন্য build থেমে গেছে। একবার আবার শুরু করছি, "
                     "১০ মিনিটের মতো লাগতে পারে।")
        self._build(rec["request"], resume=True)
        return "resumed"

    def _build(self, arg, resume=False):
        """Start the self-build loop in the background; the result (a
        preview, or why it stopped) is sent when it is ready. The request
        is saved to disk until it finishes, so a restart can resume it."""
        if not arg.strip():
            return "কী বানাতে হবে, সহজ করে লিখো।"
        if policy.refuse(arg):
            return guard.say(self._lang or "banglish", *policy.REFUSAL)
        if self._build_thread is not None and self._build_thread.is_alive():
            return ("আরেকটি কাজ চলছে: একটা build এখন চলছে (ধাপ: %s)। "
                    "শেষ হলে জানাব, তারপর নতুনটা দেব।" % self._stage_bn())
        rec = self._load_build()
        if rec is not None and not resume \
                and time.time() - rec.get("ts", 0) < self.BUILD_EXPIRY:
            return ("আগের build টা এখনো আছে, শেষ হয়নি। ওটা আগে শেষ হতে দাও, "
                    "তারপর নতুন build দেব।")
        if not resume:
            self._save_build(arg.strip())

        def work():
            self._build_state = {"stage": "prepare", "started": time.time()}
            self.builder.progress = self._build_stage
            try:
                self._notify(self.builder.build(arg.strip(), self.editor))
            except Exception:
                self._notify("কাজটি থেমেছে। কিছু পাঠানো হয়নি। আবার চেষ্টা করো।")
            finally:
                self.builder.progress = None
                self._build_state = None
                self._clear_build()
        self._build_thread = threading.Thread(target=work, daemon=True)
        self._build_thread.start()
        return ("কাজ শুরু করেছি। কোড লিখে পরীক্ষা করব, তারপর preview দেব। "
                "বড় model, ১০ মিনিটের মতো লাগতে পারে। "
                "তুমি 'yes' না বলা পর্যন্ত কিছু live হবে না।")

    @property
    def browser(self):
        if self._browser is None:
            self._browser = browser_mod.Browser(
                self.home, dict(self._cfg.get("browser", {}),
                                browser_sites=self._cfg.get(
                                    "browser_sites", {})))
        return self._browser

    @property
    def vps(self):
        if self._vps is None:
            self._vps = hostadmin_mod.Vps(self.home, self._cfg,
                                          self._admin_pending)
        return self._vps

    def _restart_now(self, svc, lang):
        """He said yes: restart it for real and say what happened."""
        try:
            out = self.vps.restart_service(svc)
        except hostadmin_mod.AdminError as e:
            return guard.friendly_error(e, lang, svc + " restart")
        code = re.search(r"\(exit (\d+)\)", out)
        if code and code.group(1) != "0":
            return bn_mod.restart_failed(
                svc, "সার্ভারে error (exit %s)" % code.group(1))
        return bn_mod.restarted(svc)

    def _service_in(self, text):
        low = (text or "").lower()
        for svc in SERVICES:
            if re.search(r"(?<![a-z0-9-])%s(?![a-z0-9-])" % re.escape(svc),
                         low):
                return svc
        return None

    def _gh(self, arg):
        """GitHub commands with the repo name resolved first: "deploy
        envoyclaw" and "deploy" both mean this bot's repo."""
        parts = str(arg or "").split()
        if parts and parts[0].lower() in ("deploy", "commits"):
            repo = parts[1] if len(parts) > 1 else ""
            fixed = self._deploy_repo(repo)
            parts = [parts[0], fixed] + parts[2:]
            arg = " ".join(parts)
        return self.github.handle(arg, self.editor)

    def _deploy_repo(self, name):
        self_repo = str(self._cfg.get("self_repo") or "envoyclaw").strip()
        n = (name or "").strip().lower().replace(" ", "").replace("-", "")
        if n in ("", "envoyclaw", "envoyclawbot", "nijer", "nijerrepo",
                 "amaderrepo", "boterrepo", "botrepo", "eirepo", "oirepo",
                 "thisrepo", "tomarrepo", "bot", "amader"):
            return self_repo
        return name.strip()

    @property
    def github(self):
        if self._github is None:
            self._github = github_mod.Github(
                self._cfg.get("github_owner", "DulalDas"))
        return self._github

    def _do_web(self, arg):
        if not arg.strip():
            return "Usage: operate <url> :: <task>"
        answer, shot, log = webagent_mod.operate(
            self.browser, self._model(), arg,
            hints=router_mod.known_sites(self._cfg))
        return Reply(answer, shot) if shot else answer

    YES_RE = re.compile(
        r"^(yes|y|haan|han|ha+n?|hya|ji|ok|okay)(\s+(koro|kor|dao|dau|"
        r"kore dao))?$")

    def _typed_yes(self, low, sender=None):
        """A bare typed 'yes' approves the ONE fresh pending build, and
        nothing else. Voice cannot reach this (handle_media blocks a
        leading yes/ha/ok), and language is never routed to it. With
        nothing pending it says so instead of guessing."""
        t = low.strip(" .!")
        if not self.YES_RE.match(t):
            return None
        lang = self._lang or guard.reply_lang(low)
        ids = self.editor.pending_of_kind("build")
        if len(ids) == 1:
            try:
                return self.editor.apply(ids[0])
            except (editor_mod.EditError, selfbuild_mod.BuildError,
                    github_mod.GithubError) as e:
                return guard.friendly_error(e, lang)
        if len(ids) > 1:
            return guard.say(
                lang, "একাধিক কাজ approval-এর অপেক্ষায়। কোনটা, সেটা বলো।",
                "একাধিক পরিবর্তন অপেক্ষায় আছে। কোনটা বলো।")
        hist = self._hist.get(sender) if sender else []
        asked = bool(hist) and hist[-1][0] == "assistant" and \
            hist[-1][1].rstrip().endswith("?")
        if asked or (sender and sender in self._pending_q) or \
                (sender and sender in self._pending):
            return None  # he is answering my question: carry on
        return guard.say(
            lang, "এখন কোনো approval অপেক্ষায় নেই। কী করব, বলো।",
            "এখন কোনো approval অপেক্ষায় নেই। কী করতে হবে বলো?")

    def _capabilities(self, lang):
        return guard.say(
            lang,
            "আমি তোমার সাইট চেক করি (চালু আছে কিনা, speed, SEO), keyword আর "
            "competitor খুঁজি, Search Console দেখি, ওয়েবে খুঁজি, সাইটে ফর্ম/বাটন "
            "চালিয়ে ফল এনে দিই, screenshot, GitHub দেখা, reminder, আর নতুন feature "
            "বানাই। সার্ভার বা সাইটে কিছু বদলাতে হলে আগে preview দেখাই, তুমি "
            "'yes' বা 'apply' বললে তবেই হয়। শুধু লিখো, কমান্ড লাগে না।",
            "আমি তোমার সাইট (আপ, স্পিড, SEO) দেখি, কীওয়ার্ড আর প্রতিযোগী "
            "খুঁজি, Search Console দেখি, ওয়েবে খুঁজি, সাইটে ফর্ম/বাটন "
            "চালিয়ে ফল এনে দিই, screenshot, GitHub দেখা, reminder, আর নতুন "
            "feature বানাই। সার্ভার বা সাইটে কিছু বদলাতে হলে আগে preview "
            "দেখাই, তুমি 'yes' বা 'apply' বললে তবেই হয়। শুধু লিখো, কমান্ড "
            "লাগে না।")

    def _backup_answer(self, lang):
        """Did a backup happen? Only a real record counts."""
        rec = self._backup_record()
        if rec is None:
            return guard.say(
                lang,
                "না, আজকের কোনো backup-এর রেকর্ড নেই। সার্ভারেও আজ backup "
                "চালানোর কোনো তথ্য পাইনি, তাই \"হয়ে গেছে\" বলব না। backup "
                "নিতে চাইলে বলো, আগে সাইটগুলো দেখে নিই।",
                "No: there is no backup record for today. I found nothing "
                "on the server either, so I won't say it happened. Say the "
                "word and I'll take one.")
        site = rec.get("site") or "সাইট"
        when = rec.get("when") or rec.get("ts") or ""
        return guard.say(
            lang, "%s-এর শেষ backup: %s।" % (site, when),
            "The last backup of %s: %s." % (site, when))

    def _backup_record(self):
        """The newest real backup record from the log, or None."""
        path = os.path.join(self.home, "backup_log.jsonl")
        rows = []
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            rows.append(json.loads(line))
                        except ValueError:
                            continue
        except OSError:
            return None
        return rows[-1] if rows else None

    def _backup_all(self, sender, lang):
        sites = list((self._cfg.get("cpanel_sites") or {}).keys())
        if not sites:
            return guard.say(
                lang, "কোনো সাইটের backup সেট করা নেই (cPanel লাগবে)। আগে সেটআপ করতে হবে।",
                "No site has backups set up (cPanel is needed). Setup comes first.")
        self._backup_pending[sender] = (time.time(), sites)
        return guard.say(
            lang,
            "এই সাইটগুলোর backup নেব: %s। এটা সার্ভারে কাজ করে, তাই আগে তোমার OK "
            "লাগবে। নিতে চাইলে লিখো: backup confirm" % ", ".join(sites),
            "I would back up: %s. This runs on the server, so I need your "
            "OK first. To go ahead, type: backup confirm" % ", ".join(sites))

    def _backup_confirm(self, sender, lang):
        rec = self._backup_pending.pop(sender, None)
        if not rec or time.time() - rec[0] > 600:
            return guard.say(lang, "কোনো backup অপেক্ষায় নেই। আগে বলো কোন সাইটের।",
                             "No backup is waiting. Tell me which sites first.")
        out = []
        for alias in rec[1]:
            try:
                hostadmin_mod.Cpanel(self.home, self._cfg,
                                     self._admin_pending).handle(
                    "backup " + alias)
                out.append(guard.say(lang, "%s: backup শুরু হয়েছে" % alias,
                                     "%s: backup started" % alias))
            except hostadmin_mod.AdminError as e:
                out.append("%s: %s" % (alias, guard.friendly_error(e, lang)))
        return "\n".join(out)

    VAGUE_REQ = re.compile(
        r"(?i)^\s*(ota|eta|oita|seta|oi ?ta|ei ?ta|that|it|this)\s+"
        r"(\w+\s+){0,2}(thik|fix|koro|kor|kore dao|delete|change|update|"
        r"compress|ঠিক)\b")

    def _vague_request(self, sender, low):
        """'ota thik koro' with nothing earlier to point at: ask."""
        return (len(low.split()) <= 5 and bool(self.VAGUE_REQ.match(low))
                and not self._hist.get(sender))

    def _remind_bn(self, text, lang):
        from .reminders import parse_reminder_bn
        run_at, note, when = parse_reminder_bn(text, self._cfg)
        if run_at is None:
            return note
        sched = Scheduler(self.home)
        sched.add_once("reminder", run_at, "REMINDER: " + note)
        sched.close()
        self._fb["tools"] = ["reminder"]
        return guard.say(
            lang, "ঠিক আছে, %s তে মনে করিয়ে দেব: %s" % (when, note),
            "হয়ে গেছে। %s-এ মনে করিয়ে দেব: %s" % (when, note))

    def _study(self, arg):
        def search(q):
            from .research import search as web_search
            return web_search(q, 3)
        return study_mod.Study(self.home, self._cfg, chain=self._model(),
                               search=search).handle(arg)

    def _monitor(self, arg):
        m = monitor_mod.Monitor(self.home, self._cfg)
        parts = arg.split(None, 1)
        sub = parts[0].lower() if parts else "status"
        if sub == "add" and len(parts) > 1:
            return m.add(parts[1])
        if sub == "remove" and len(parts) > 1:
            return m.remove(parts[1])
        if sub == "briefing":
            return m.briefing(fresh=True)
        if sub == "check":
            alerts = m.check_all()
            return (m.status() + ("\n" + "\n".join(alerts) if alerts
                                  else ""))
        return m.status()

    def _sites_text(self):
        cfg = self._cfg
        lines = ["যে সাইটগুলো চিনি:"]
        for name, url in router_mod.known_sites(cfg).items():
            if "." in name and name.startswith(("www",)):
                continue
            lines.append("- %s: %s" % (name, url))
        for label, key in (("ব্রাউজার login", "browser_sites"),
                           ("ফ্লো", "flow_sites"),
                           ("cPanel", "cpanel_sites"),
                           ("VPS", "vps_hosts")):
            names = list((cfg.get(key) or {}).keys())
            if names:
                lines.append("%s সেট আছে: %s"
                             % (label, ", ".join(names)))
        return "\n".join(lines)

    @property
    def notifier(self):
        return self._notifier

    @notifier.setter
    def notifier(self, fn):
        self._notifier = fn
        if fn is None:
            return
        queued, self._pending_notices = self._pending_notices, []
        for item in queued:
            try:
                fn(item)
            except Exception:
                pass

    def _notify(self, text, photo=None):
        item = Reply(text, photo) if photo else text
        if self._notifier is not None:
            self._notifier(item)
        else:
            # A restart can resume a build before the channel is wired:
            # the message is kept and sent the moment it is.
            self._pending_notices.append(item)

    def _flow(self, arg):
        parts = arg.split(None, 2)
        if not parts or parts[0] == "list":
            return self._runner().describe()
        if parts[0] == "schedule":
            return self._flow_schedule(arg[len("schedule"):].strip())
        if parts[0] == "login" and len(parts) >= 2:
            site, flow, rest = parts[1], "login", ""
        elif parts[0] == "run" and len(parts) >= 3:
            more = parts[2].split(None, 1)
            site, flow = parts[1], more[0]
            rest = more[1] if len(more) > 1 else ""
            if rest.startswith("::"):
                rest = rest[2:].strip()
        else:
            return ("ব্যবহার: flow list | flow login <site> | flow run <site> <flow> [:: key=value | key=value]")
        runner = self._runner()
        if self.notifier is None:  # CLI / tests: run inline
            try:
                text, shot = runner.run(site, flow, rest)
            except (flows_mod.FlowError, browser_mod.BrowserError) as e:
                return "flow %s stopped: %s" % (flow, e)
            return Reply(text, shot) if shot else text
        import threading

        def work():
            try:
                text, shot = runner.run(site, flow, rest)
                self._notify(text, shot)
            except (flows_mod.FlowError, browser_mod.BrowserError) as e:
                self._notify("flow %s on %s stopped: %s" % (flow, site, e))
            except Exception as e:  # never lose a result silently
                self._notify("flow %s on %s failed: %s" % (
                    flow, site, type(e).__name__))
        threading.Thread(target=work, daemon=True).start()
        return "%s-এ %s flow শুরু হয়েছে। ফল জানিয়ে দেব (captcha বা approval লাগলে জিজ্ঞেস করব)।" % (
                   flow, site)

    def _runner(self):
        return flows_mod.FlowRunner(self.home, self._cfg, self.browser,
                                    self.handoff)

    def _flow_schedule(self, arg):
        import re
        m = re.match(r"(?i)daily (\d{1,2}):(\d{2})\s*::\s*(.+)", arg)
        if m:
            expr = "%d %d * * *" % (int(m.group(2)), int(m.group(1)))
        else:
            m = re.match(r"(?i)cron ((?:\S+ ){4}\S+)\s*::\s*(.+)", arg)
            if not m:
                return ("ব্যবহার: flow schedule daily HH:MM :: run <site> <flow>  (অথবা: cron m h dom mon dow :: ...)")
            expr = m.group(1)
            m = re.match(r"(.*)", m.group(2))
        cmd = arg.split("::", 1)[1].strip()
        if not cmd.lower().startswith(("run ", "login ")):
            return "After :: give 'run <site> <flow>' or 'login <site>'."
        sched = Scheduler(self.home)
        sched.add_cron("flow", expr, "RUN: flow " + cmd)
        sched.close()
        return ("schedule করা হয়েছে (%s): flow %s। 'jobs' দিলে দেখবে, 'cancel job <id>' দিলে মুছে যাবে। approval লাগা flow প্রতিবার তোমাকে জিজ্ঞেস করবে।" % (expr, cmd))

    SMART_ANSWER_WORDS = ("research", "analy", "plan", "strate", "idea",
                          "page", "content", "trending", "topic", "seo",
                          "rank", "review", "ki ki", "kivabe", "keno",
                          "compare", "likho", "brief", "suggest", "improve",
                          "notun", "opportunit")

    def _answer_kind(self, text):
        low = (text or "").lower()
        for w in self.SMART_ANSWER_WORDS:
            if w in low:
                return "analysis"
        return "answer"

    def _shot(self, arg):
        url, path = self.browser.shot(arg)
        return "screenshot নিলাম: " + url, path

    def handle_media(self, sender, kind, data, mime, caption):
        """Photo / voice note from the owner."""
        if caption and secretscan.has_secret(caption):
            # A key typed under a photo is still a key in the chat.
            return guard.say(guard.reply_lang(caption),
                             *secretscan.warning_for(caption))
        if kind == "voice":
            text = media_mod.transcribe(self._cfg, data, mime)
            if not text:
                return "ভয়েস নোটে কিছু শুনতে পাইনি।"
            first = (text.lower().split() or [""])[0].strip(".,!?\"'")
            if first in VOICE_BLOCKED:
                return ("শুনলাম: %s\napproval (apply, rollback, confirm, backup, yes) টাইপ করে দিতে হবে, ভয়েসে দিলে হবে না; ভুল শোনা শব্দে কিছু বদলে যেতে পারে।"
                        % text[:200])
            return "(heard: %s)\n\n%s" % (
                secretscan.redact(text[:300]), self.handle(sender, text))
        return media_mod.describe_image(self._model(), data, mime, caption)

    def _model(self):
        if self.chain is None:
            from ..providers import ProviderChain
            self.chain = ProviderChain.from_config(
                self._cfg.get("providers", []), home=self.home)
        return self.chain

    def _route(self, sender, text):
        """Plain language -> tools -> answer. None means no tool applies
        (or the router failed) and the caller should just chat."""
        hist = self._hist.get(sender)
        if len(text.split()) < 3 and not (hist and FOLLOWUP.match(text)):
            return None
        chain = self._model()
        rcfg = dict(self._cfg, router_hints=tuning.load_hints(self.home))
        steps = router_mod.plan(chain, rcfg, text, hist)
        slow = [t for t, _ in (steps or []) if t in converse.SLOW_TOOLS]
        if slow:  # tell him work is under way instead of going silent
            self._notify(converse.progress_note(slow, text))
        if steps is not None and not steps:
            ask = getattr(steps, "ask", None)
            if ask and re.search(
                    r"(?i)[a-z0-9-]+\.(in|net|xyz|online|com|world)\b",
                    text or "") and len((text or "").split()) >= 4:
                # He named the site and said what he wants: a clarifying
                # question here is just noise.
                ask = None
            if ask and not self._fb.get("no_ask"):
                known = self.prefs.known_answer(ask)
                if known:
                    steps = router_mod.plan(
                        chain, rcfg, "%s (%s)" % (text, known), hist)
                else:
                    self._pending_q[sender] = (text, ask, time.time(),
                                               False)
                    self._fb["model"] = False
                    return ask
        if not steps:
            return None
        results = router_mod.run_steps(self.registry, steps)
        if not results:
            return None
        self._fb["tools"] = [t for t, _, _, _ in results]
        self._fb["model"] = True
        if router_mod.all_failed(results):
            return router_mod.failure_text(results, guard.reply_lang(text))
        photo = next((getattr(r, "photo", None)
                      for _, _, _, r in results if getattr(r, "photo", None)),
                     None)
        if any(t in router_mod.PREVIEW_TOOLS or txt.startswith("PREVIEW")
               or getattr(r, "raw", False)
               for t, _, txt, r in results):
            answer = "\n\n".join(router_mod.strip_headings(txt)
                                  for _, _, txt, _ in results)
        else:
            answer = router_mod.synthesize(
                chain, text, results,
                extra=self._hints(text) + converse.language_hint(text)
                + guard.TRUTH_RULES % guard.clock_line(self._cfg)
                + (skilllib_mod.block(text, self.home) or ""))
            if guard.claims_done(answer):  # tools here only read or preview
                answer = guard.say(guard.reply_lang(text), *guard.NOT_DONE)
            if self._cfg.get("self_eval", True):
                try:
                    note = selfeval.check(
                        chain, text, "\n".join(t for _, _, t, _ in results),
                        answer, use_model=self._cfg.get(
                            "self_eval_model", True))
                    answer = selfeval.flag(answer, note,
                                           guard.reply_lang(text))
                except Exception:
                    pass
            answer = guard.strip_unmeasured(
                answer, "\n".join(t for _, _, t, _ in results),
                guard.reply_lang(text))
        self._hist.add(sender, text, answer)
        self._recorded = True
        return Reply(answer, photo) if photo else answer

    URL_RE = re.compile(r"https?://[^\s<>\"']+")

    def _url_intent(self, text):
        """A plain-language message with a URL ('open this', 'check
        https://...') runs the read-only browser instead of the chat
        model. Returns None when there is no URL."""
        m = self.URL_RE.search(text)
        if not m:
            return None
        url = m.group(0).rstrip(".,)!?")
        low = text.lower()
        if re.search(r"generate|fill|submit|click|calculate|convert|result|"
                     r"output|banao|banai|likho|type kore|dao\b|dau\b", low) \
                and not re.search(r"screenshot|\bss\b|chhobi|chobi|"
                                  r"\baudit\b|\bseo\b", low):
            return None  # a task about the page: the router plans it
        try:
            if re.search(r"screenshot|\bss\b|chhobi|chobi|photo", low):
                caption, path = self._shot(url)
                return Reply(caption, path)
            if re.search(r"\baudit\b|\bseo\b", low):
                return self._audit(url)
            return self.browser.browse(url)
        except (browser_mod.BrowserError, seo_mod.SeoError) as e:
            return "ওই পেজ খোলা যায়নি: %s" % e

    def _seo(self, kw):
        if not kw:
            return "Usage: seo <keyword>"
        if SEO_PROBLEM_WORDS.search(kw):
            return self._seo_problem(kw)
        ideas = seo_mod.keyword_ideas(kw)
        try:
            rows = seo_mod.competitors(kw, limit=5)
        except IOError as e:
            rows = []
            serp_note = "\n(Search results unavailable: %s)" % e
        else:
            serp_note = ""
        out = "Keyword ideas for %s:\n%s" % (
            kw, "\n".join("- " + i for i in ideas[:15]))
        if rows:
            out += "\n\n" + seo_mod.format_competitors(kw, rows)
        out += serp_note
        if self.chain is not None and rows:
            try:
                brief = self.chain.chat([{
                    "role": "user",
                    "content": "Using ONLY this data, give a 5-line content"
                               " brief for a page targeting '%s': angle,"
                               " target length, sections, what competitors"
                               " miss. No ranking promises.\n\n%s"
                               % (kw, out)}], max_tokens=400)
                out += "\n\nBrief:\n" + brief
            except Exception:
                pass
        return out

    def _seo_problem(self, arg):
        """'SEO te site er ki problem?' -> on-page audit of the site, not
        the keyword-ideas error."""
        lang = self._lang or guard.reply_lang(arg or "")
        url = self._site_url_from(arg)
        if not url:
            return guard.say(
                lang,
                "কোন সাইটের SEO দেখব? সাইটের নাম বা লিংক বলো (যেমন "
                "calculatr.in)। কীওয়ার্ডের আইডিয়া চাইলে লিখো: seo <keyword>।",
                "কোন সাইট দেখব? নাম বা লিংক দাও। keyword আইডিয়া চাইলে লিখো: seo <keyword>")
        try:
            page, found = seo_mod.audit(url)
        except IOError as e:
            return guard.friendly_error(e, lang)
        self._fb["tools"] = ["audit"]
        return seo_mod.format_audit(page, found)

    def _site_url_from(self, text):
        """The URL of the site a message is about, or None."""
        low = (text or "").lower()
        for name, url in router_mod.known_sites(self._cfg).items():
            if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(
                    name.lower()), low):
                return url
        m = self.URL_RE.search(text or "")
        if m:
            return m.group(0).rstrip(".,)!?")
        default = self._cfg.get("default_site")
        if isinstance(default, str) and default.startswith("http"):
            return default
        own = self._cfg.get("site_hints") or {}
        if isinstance(own, dict) and len(own) == 1:
            return list(own.values())[0]
        return None

    def _audit(self, url):
        if not url:
            return "Usage: audit <url>"
        page, found = seo_mod.audit(url.split()[0])
        return seo_mod.format_audit(page, found)

    def _competitors(self, kw):
        if not kw:
            return "Usage: competitors <keyword>"
        return seo_mod.format_competitors(kw, seo_mod.competitors(kw))

    NOT_CONNECTED = ("Search Console এখনও connect করা নেই। 'search console "
                     "connect koro' বলো, আমি ধাপে ধাপে করিয়ে দেব।")

    def _gsc(self, arg):
        g = self.gsc or gsc_mod.Gsc()
        parts = arg.split(None, 1)
        sub = parts[0].lower() if parts else "sites"
        if sub == "connect":
            out = Reply(self.gscconnect.start(self._owner_key))
            out.raw = True  # the link must reach him unchanged
            return out
        if not gsc_mod.configured(g.env):
            out = Reply(self.NOT_CONNECTED)
            out.raw = True
            return out
        known = g.sites()
        if sub == "sites":
            return ("Search Console-এর property:\n" +
                    "\n".join("- " + s for s in known)) if known else \
                bn_mod.sc_no_properties()
        if sub not in ("queries", "pages", "opportunities") or len(parts) < 2:
            return bn_mod.sc_usage()
        site = gsc_mod.resolve_site(known, parts[1])
        if not site:
            return bn_mod.sc_no_match(parts[1])
        dim = "page" if sub == "pages" else "query"
        rows = g.query(site, dimensions=(dim,))
        if sub == "opportunities":
            return gsc_mod.format_rows(
                site, gsc_mod.opportunities(rows),
                bn_mod.opportunity_title())
        rows.sort(key=lambda r: -r["clicks"] if r["clicks"] else
                  -r["impressions"] / 1000.0)
        return gsc_mod.format_rows(site, rows, bn_mod.top_title(dim))

    def _goal(self, text):
        """A goal for the master to plan and dispatch."""
        if policy.refuse(text):
            return guard.say(self._lang or "banglish", *policy.REFUSAL)
        self._fb["model"] = True
        master = Master(self.home, chain=self.chain)
        ids = master.plan(text)
        spawned = master.step()["spawned"]
        master.close()
        return ("লাগলাম। %d টা কাজ ভাগ করলাম, %d জন worker শুরু হয়েছে। যেকোনো সময় 'status' জিজ্ঞেস করো।" % (len(ids), len(spawned)))

    def _chat(self, sender, text):
        """Answer directly with the configured model chain. Keeps the
        last few turns per sender in memory only (lost on restart)."""
        chain = self.chain
        if chain is None:
            from ..providers import ProviderChain
            chain = ProviderChain.from_config(
                self._cfg.get("providers", []), home=self.home)
            self.chain = chain
        self._fb["model"] = True
        lang = guard.reply_lang(text)
        hist = self._hist.get(sender)
        if len(text.split()) >= 3 and not FOLLOWUP.match(text) \
                and converse.needs_tools(text):
            # A fresh task, not a follow-up: earlier turns are my context,
            # not a second question to answer. Stale answers must not lead
            # the reply ("Na, ami ajke tomar site backup kori nai").
            hist = []
        calc_block = calc_mod.block(text)
        site_block = sitefacts_mod.block(text, self.home)
        system = (SYSTEM_PROMPT + SELF_KNOWLEDGE
                  + converse.language_hint(text) + self._hints(text)
                  + guard.TRUTH_RULES % guard.clock_line(self._cfg)
                  + guard.CHAT_NO_TOOLS + FORMAT_RULES
                  + (("\n\n" + site_block) if site_block else "")
                  + (skilllib_mod.block(text, self.home) or "")
                  + (("\n\n" + calc_block) if calc_block else ""))
        messages = [{"role": "system", "content": system}]
        messages += [{"role": r, "content": c} for r, c in hist]
        messages.append({"role": "user", "content": text})
        from ..providers import ProviderError
        reply = None
        for attempt in range(2):
            try:
                # The retry goes to the smarter provider: the fast one is
                # the one that keeps answering in Roman Bangla.
                kind = (self._answer_kind(text) if attempt == 0
                        else "analysis")
                out = chain.chat(messages, max_tokens=self._cfg.get(
                    "chat_max_tokens", 1400), kind=kind)
            except ProviderError:
                break
            reply = guard.sane_model_text(out)
            if reply is not None and guard.latin_prose(reply) \
                    and attempt == 0:
                # Bangla-always, enforced: ask once more, explicitly.
                messages[0] = {"role": "system", "content": system
                               + BENGALI_ONLY}
                continue
            if reply is not None:
                break
        if reply is None:
            return guard.say(guard.reply_lang(text), *guard.MODEL_DOWN)
        reply = converse.strip_repeat(reply, hist)
        # The calculator's own lines are measured evidence: a sum worked out
        # in code must not be labelled "not verified".
        measured = "; ".join(s["line"] for s in calc_mod.steps_for(text))
        reply = guard.strip_unmeasured(reply, measured, lang)
        if guard.claims_done(reply):
            reply = guard.say(guard.reply_lang(text), *guard.NOT_DONE)
        elif guard.invented_numbers(reply):
            reply = guard.say(guard.reply_lang(text), *guard.NOT_MEASURED)
        if guard.latin_prose(reply):
            # Still Latin after the retry: never send him English.
            reply = bn_mod.ask_in_bengali()
        fix = calc_mod.verify(reply, text)
        if fix:
            # The model's own sum was wrong: the calculator's number wins.
            reply = reply + "\n" + fix
        self._hist.add(sender, text, reply)
        self._recorded = True
        return reply


def is_owner(cfg, sender):
    """Owner allowlist: only configured numbers may talk to the Envoy."""
    owners = cfg.get("owner_numbers", [])
    norm = sender.lstrip("+")
    return any(norm == o.lstrip("+") for o in owners)
