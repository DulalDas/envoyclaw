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

import re
import threading
import time

from .. import autopsy, evalsuite, selfeval, suggest, tuning
from ..config import load_config
from ..learn import Learner
from ..learning import LearningStore, looks_like_correction
from ..master import Master
from ..prefs import Prefs
from ..memory import Memory
from ..scheduler import Scheduler
from .reminders import parse_reminder
from .research import fetch_excerpt, research
from .capabilities import Capability, Registry, Reply
from . import gsc as gsc_mod
from . import browser as browser_mod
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
from . import intents as intents_mod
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
    " something a tool can do. Do not claim actions you did not do.")

SELF_KNOWLEDGE = (
    "\n\nYou are NOT limited to chat. Behind you is a tool layer that"
    " runs automatically when the owner asks for something in plain"
    " language: live web research, opening any public page in a real"
    " browser, filling forms, clicking buttons and bringing back the"
    " actual output (even on a site he owns), screenshots, SEO audits, keyword and competitor"
    " research, Search Console data (once connected), GitHub reads,"
    " understanding photos he sends, transcribing his voice notes, and"
    " previewing site edits (nothing changes until he types apply <id>)."
    " You cannot reply in voice, and you cannot touch banking or"
    " iMessage. You CAN browse the web. If a message reached you, no"
    " tool matched it: answer as best you can, ask one short clarifying"
    " question if the request is unclear, and say plainly if something"
    " needs setup (a token or a login). Never answer by telling him to"
    " type a command.")

HISTORY_TURNS = 6

THUMBS_UP = ("\U0001f44d", "\U0001f44d\U0001f3fd", "good answer", "good job")
THUMBS_DOWN = ("\U0001f44e", "\U0001f44e\U0001f3fd", "bad answer")

# Short "yes, go on" style replies that continue the previous request.
FOLLOWUP = re.compile(
    r"(?i)^\s*(koro|kor|korun|kore dao|kore dau|ha+n?|hae|haa|yes|yeah|ok|"
    r"okay|do it|go|go on|no problem|thik ache|dao|dau|try koro)\b")


VOICE_BLOCKED = {"apply", "rollback", "confirm", "backup", "yes", "y",
                 "haan", "ha", "han", "hya", "ji", "approve", "ok", "okay",
                 "deploy", "merge", "submit"}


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
        self._fb = {"tools": [], "model": False}
        self._cfg = load_config(home)
        self._editor = None
        self._browser = None
        self._github = None
        self._builder = None
        self._build_thread = None
        self.notifier = None  # fn(text_or_Reply); the daemon sets it
        self.handoff = Handoff(self._notify)
        self.gsc = None  # tests inject a fake; default builds from env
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
        self.registry.register(Capability(
            "sites", "sites: list the sites and servers I know about",
            lambda a: self._sites_text()))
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
            lambda a: self.github.handle(a, self.editor)))
        self.registry.register(Capability(
            "study", "study add <topic> [every N days] | list | show | "
            "now | url | remove: I read up on topics now and then and "
            "keep notes", self._study))
        self.registry.register(Capability(
            "build", "build <feature in plain words>: I write the code and "
            "tests, run them, and show you a preview; nothing ships until "
            "you type yes", self._build))
        from . import secretlink as secretlink_mod
        self.secrets = secretlink_mod.SecretLinks(
            self._cfg, notify=lambda t: self._notify(t))
        self.registry.register(Capability(
            "secret", "secret <VAR_NAME>: one-time HTTPS link to give me an "
            "API key or token without typing it in chat",
            self.secrets.request))
        self.registry.register(Capability(
            "edit", "site editor PREVIEW: edit <site> <path> :: <change> "
            "(changes nothing)", lambda a: self.editor.propose(a)))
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

    def handle(self, sender, text):
        reply = self._handle_inner(sender, text)
        return converse.enforce_address(reply, self.home)

    def _handle_inner(self, sender, text):
        """Return the reply for one inbound owner message, and learn
        from it: log the run, turn corrections into standing rules,
        take thumbs ratings."""
        text = (text or "").strip()
        self._fb = {"tools": [], "model": False}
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
        if asked and converse.is_banter(text):
            asked = None  # he is chatting, not answering: drop the question
        if asked and text and time.time() - asked[2] < 600 \
                and not text.lower().startswith(("cancel", "forget")):
            # He answered my clarifying question: remember it, then do
            # the original request with the answer attached.
            self.prefs.remember_answer(asked[1], text)
            text = "%s (%s)" % (asked[0], text)
            self._fb["no_ask"] = True
        else:
            try:
                self.prefs.observe(text)
            except Exception:
                pass
        if text.lower() in THUMBS_UP:
            run = self.learning.last_run(sender)
            return self.rate(sender, run["id"], 1) if run else "Noted."
        if text.lower() in THUMBS_DOWN:
            run = self.learning.last_run(sender)
            return self.rate(sender, run["id"], -1) if run else "Noted."
        ack = ""
        if looks_like_correction(text):
            last = self.learning.last_run(sender)
            if last:
                try:
                    cid, rule = self.learning.add_correction(
                        last, text, self._model_or_none())
                    ack = "\n\n(Rule saved [%s]: %s)" % (cid, rule[:160])
                except Exception:
                    ack = ""
        self._recorded = False
        reply = self._handle_core(sender, text)
        if not self._recorded and text and str(reply):
            low0 = text.lower().split(None, 1)[0] if text.split() else ""
            quiet = low0 in ("vps", "cpanel", "flow", "login", "apply",
                             "rollback", "approve", "remember", "recall")
            self._hist.add(sender, text,
                           "(done)" if quiet else str(reply)[:300])
        out = Reply(converse.enforce_address(str(reply) + ack, self.home),
                    getattr(reply, "photo", None))
        try:
            out.run_id = self.learning.log_run(
                sender, text, str(reply), self._fb["tools"])
            out.ask_feedback = bool(self._fb["model"])
        except Exception:
            out.run_id = None
            out.ask_feedback = False
        return out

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
                "Nothing to tune yet: no rated-down answers or corrections."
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
            return "Tuning applied." if ok else "Not applied: " + why
        if low.startswith("reject tuning "):
            return "Rejected." if tuning.reject(
                self.home, low.split()[-1]) else "No such open proposal."
        if low == "revert tuning":
            return "Reverted." if tuning.revert(self.home) else \
                "Nothing to revert."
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

    def rate(self, sender, run_id, score):
        """Thumbs up/down on a run (button tap or typed emoji)."""
        run = self.learning.rate(run_id, score)
        if run is None:
            return "That answer is too old to rate."
        if score > 0:
            added = self.suite.add_from_run(run)
            return "\U0001f44d Noted." + (
                " Saved as a regression test." if added else "")
        self._pending[sender] = run_id
        return ("\U0001f44e Noted. Ki chaichile? Ek line e bolo, ami rule "
                "baniye rakhbo.")

    def _save_correction(self, sender, run_id, wanted):
        run = self.learning.get_run(run_id)
        try:
            cid, rule = self.learning.add_correction(
                run, wanted, self._model_or_none())
        except Exception as e:
            return "Could not save that: %s" % e
        return "Rule saved [%s]: %s" % (cid, rule[:200])

    def _learning_text(self, low):
        """rules / forget rule <id> / lessons / suite / suite run."""
        if low == "rules":
            rules = self.learning.rules()
            return "\n".join("%s  %s" % (r["id"], r["rule"][:120])
                             for r in rules) or "No rules learned yet."
        if low.startswith("forget rule "):
            ok = self.learning.forget_rule(low.split()[-1])
            return "Rule removed." if ok else "No active rule with that id."
        if low == "lessons":
            ls = self.learning.lessons()[:15]
            return "\n".join("%s  +%d/-%d  %s" % (
                l["id"], l["helped"], l["failed"], l["text"][:100])
                for l in ls) or "No lessons yet."
        if low in ("learning", "what did you learn"):
            st = self.learning.rating_stats()
            return ("Learning: %d rules, %d lessons, thumbs %d up / %d down"
                    " over %d runs, %d regression cases." % (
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
                return "No model usage recorded yet."
            names = [p.name for p in self._model().providers]
            return routing.format_usage(stats.usage(names))
        if low == "profile":
            ps = self.prefs.list()
            return "\n".join("%s  %s" % (p["id"], p["value"][:120])
                             for p in ps) or "Nothing learned about you yet."
        if low.startswith("forget pref "):
            ok = self.prefs.forget(low.split()[-1])
            return "Preference removed." if ok else "No preference with that id."
        if low == "autopsies":
            rows = autopsy.list_autopsies(self.home)
            return "\n".join("%s  %-14s %s" % r for r in rows) or \
                "No failed tasks."
        if low == "suite":
            cs = self.suite.cases(15)
            return "\n".join("%s  %s -> %s" % (
                c["id"], c["request"][:45], c["expect_tools"])
                for c in cs) or "The suite is empty."
        if low == "suite run":
            chain = self._model_or_none()
            if chain is None:
                return "No model configured, cannot replay the suite."
            return evalsuite.format_report(
                evalsuite.replay(self.suite, chain, self._cfg))
        return None

    def _handle_core(self, sender, text):
        text = (text or "").strip()
        low = text.lower()

        if self.handoff.offer(text):  # an answer to a captcha/confirm ask
            return "Got it."

        yes = self._typed_yes(low)
        if yes is not None:
            return yes

        learned = self._learning_text(low)
        if learned is not None:
            return learned

        if low in ("help", "/help", "/start"):
            return HELP + "\nSub-agents:\n" + "\n".join(
                self.registry.help_lines())

        for prefix in ("task ", "goal "):
            if low.startswith(prefix) and text[len(prefix):].strip():
                return self._goal(text[len(prefix):].strip())

        if low in ("status", "report"):
            master = Master(self.home, chain=self.chain)
            out = master.report()
            master.close()
            return out

        if low.startswith("remember "):
            note = text[len("remember "):].strip()
            if not note:
                return "Remember what?"
            topic, _, body = note.partition(":")
            if body:
                self.memory.remember(topic.strip(), body.strip())
            else:
                self.memory.remember("notes", note)
            return "Noted."

        if low.startswith(("what do you remember", "recall")):
            hits = self.memory.recall(text)
            return "\n".join(hits) if hits else "Nothing stored about that."

        if low.startswith("remind me"):
            run_at, note = parse_reminder(text)
            if run_at is None:
                return note  # the parser's honest refusal
            sched = Scheduler(self.home)
            sched.add_once("reminder", run_at, "REMINDER: " + note)
            sched.close()
            import time as _t
            when = _t.strftime("%a %d %b %Y, %H:%M", _t.localtime(run_at))
            return "Reminder set for %s: %s" % (when, note)

        if low == "jobs":
            sched = Scheduler(self.home)
            jobs = sched.list_jobs()
            sched.close()
            if not jobs:
                return "No scheduled jobs."
            return "\n".join("%s  %-9s %s" % (j["id"], j["kind"],
                                              j["prompt"][:60])
                             for j in jobs)

        if low.startswith("cancel job "):
            job_id = text.split()[-1]
            sched = Scheduler(self.home)
            ok = sched.remove(job_id)
            sched.close()
            return "Job cancelled." if ok else "No job with that id."

        canon = intents_mod.match(text, router_mod.known_sites(self._cfg))
        if canon and canon.lower() != low:
            return self._handle_core(sender, canon)

        cap, arg = self.registry.route(text)
        if cap is not None:
            if cap.writes and not (cap.guard and cap.guard(arg)):
                return ("%s changes things. It only runs on a change id "
                        "from a preview (use 'edit' first)." % cap.name)
            try:
                return cap.handler(arg)
            except (seo_mod.SeoError, gsc_mod.GscError,
                    editor_mod.EditError, browser_mod.BrowserError,
                    hostadmin_mod.AdminError, selfbuild_mod.BuildError,
                    github_mod.GithubError, media_mod.MediaError) as e:
                return "%s could not run: %s" % (cap.name, e)

        if low.startswith(("research ", "look up ")):
            query = text.split(None, 1)[1]
            try:
                answer, sources = research(query, chain=self.chain)
            except IOError as e:
                return "Research could not run: %s" % e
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
                return "Could not fetch that page."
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
                return "No open tasks."
            return "\n".join("%s  %-10s %s" % (t["id"], t["status"],
                                               t["title"][:50])
                             for t in tasks)

        if low == "proposals":
            learner = Learner(self.home, chain=self.chain)
            props = learner.proposals()
            if not props:
                return "No self-improvement proposals."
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
            return ("Proposal applied." if ok
                    else "Not applied: " + why)

        if self._cfg.get("default_mode", "goal") == "chat":
            auto = self._url_intent(text)
            if auto:
                return auto
            hist = self._hist.get(sender)
            words = list(router_mod.known_sites(self._cfg))
            if (not self._cfg.get("fast_chat", True)
                    or converse.needs_tools(text, hist, words)
                    or (hist and FOLLOWUP.match(text))
                    or sender in self._pending_q):
                routed = self._route(sender, text)
                if routed is not None:
                    return routed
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

    def _build(self, arg):
        """Start the self-build loop in the background; the result (a
        preview, or why it stopped) is sent when it is ready."""
        if not arg.strip():
            return "কী বানাতে হবে, সহজ করে লিখো।"
        if self._build_thread is not None and self._build_thread.is_alive():
            return "আরেকটি কাজ চলছে। শেষ হলে জানাব।"

        def work():
            try:
                self._notify(self.builder.build(arg.strip(), self.editor))
            except Exception:
                self._notify("কাজটি থেমেছে। কিছু পাঠানো হয়নি। আবার চেষ্টা করো।")
        self._build_thread = threading.Thread(target=work, daemon=True)
        self._build_thread.start()
        return ("কাজ শুরু করেছি। কোড লিখে পরীক্ষা করব, তারপর preview দেব। "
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

    YES_WORDS = ("yes", "y", "haan", "han", "ha", "hya", "ji", "ok", "okay")

    def _typed_yes(self, low):
        """A bare typed 'yes' approves the ONE fresh pending build, and
        nothing else. Voice cannot reach this (handle_media blocks a
        leading yes/ha/ok), and language is never routed to it."""
        if low.strip(" .!") not in self.YES_WORDS:
            return None
        ids = self.editor.pending_of_kind("build")
        if len(ids) != 1:
            return None  # none or ambiguous: fall through to normal chat
        try:
            return self.editor.apply(ids[0])
        except (editor_mod.EditError, selfbuild_mod.BuildError,
                github_mod.GithubError) as e:
            return "Could not ship it: %s" % e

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
        lines = ["Sites I know:"]
        for name, url in router_mod.known_sites(cfg).items():
            if "." in name and name.startswith(("www",)):
                continue
            lines.append("- %s: %s" % (name, url))
        for label, key in (("Browser login", "browser_sites"),
                           ("Flows", "flow_sites"),
                           ("cPanel", "cpanel_sites"),
                           ("VPS", "vps_hosts")):
            names = list((cfg.get(key) or {}).keys())
            if names:
                lines.append("%s set up for: %s" % (label, ", ".join(names)))
        return "\n".join(lines)

    def _notify(self, text, photo=None):
        if self.notifier is not None:
            self.notifier(Reply(text, photo) if photo else text)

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
            return ("Usage: flow list | flow login <site> | flow run <site> "
                    "<flow> [:: key=value | key=value]")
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
        return "Started flow %s on %s. I will message you with the " \
               "result (and ask if a captcha or approval is needed)." % (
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
                return ("Usage: flow schedule daily HH:MM :: run <site> "
                        "<flow>  (or: cron m h dom mon dow :: ...)")
            expr = m.group(1)
            m = re.match(r"(.*)", m.group(2))
        cmd = arg.split("::", 1)[1].strip()
        if not cmd.lower().startswith(("run ", "login ")):
            return "After :: give 'run <site> <flow>' or 'login <site>'."
        sched = Scheduler(self.home)
        sched.add_cron("flow", expr, "RUN: flow " + cmd)
        sched.close()
        return ("Scheduled (%s): flow %s. 'jobs' lists it, 'cancel job "
                "<id>' removes it. Flows that need approval still ask "
                "you each time." % (expr, cmd))

    def _shot(self, arg):
        url, path = self.browser.shot(arg)
        return "Screenshot of " + url, path

    def handle_media(self, sender, kind, data, mime, caption):
        """Photo / voice note from the owner."""
        if kind == "voice":
            text = media_mod.transcribe(self._cfg, data, mime)
            if not text:
                return "I could not hear anything in that voice note."
            first = (text.lower().split() or [""])[0].strip(".,!?\"'")
            if first in VOICE_BLOCKED:
                return ("Heard: %s\nApprovals (apply, rollback, confirm, "
                        "backup, yes) must be typed, never sent by voice, "
                        "because a misheard word could change something."
                        % text[:200])
            return "(heard: %s)\n\n%s" % (text[:300],
                                            self.handle(sender, text))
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
            if ask and not self._fb.get("no_ask"):
                known = self.prefs.known_answer(ask)
                if known:
                    steps = router_mod.plan(
                        chain, rcfg, "%s (%s)" % (text, known), hist)
                else:
                    self._pending_q[sender] = (text, ask, time.time())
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
            return router_mod.failure_text(results)  # no model, no guessing
        photo = next((getattr(r, "photo", None)
                      for _, _, _, r in results if getattr(r, "photo", None)),
                     None)
        if any(t in router_mod.PREVIEW_TOOLS or txt.startswith("PREVIEW")
               for t, _, txt, _ in results):
            answer = "\n\n".join(txt for _, _, txt, _ in results)
        else:
            answer = router_mod.synthesize(
                chain, text, results,
                extra=self._hints(text) + converse.language_hint(text))
            if self._cfg.get("self_eval", True):
                try:
                    note = selfeval.check(
                        chain, text, "\n".join(t for _, _, t, _ in results),
                        answer, use_model=self._cfg.get(
                            "self_eval_model", True))
                    answer = selfeval.flag(answer, note)
                except Exception:
                    pass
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
            return "Could not open that page: %s" % e

    def _seo(self, kw):
        if not kw:
            return "Usage: seo <keyword>"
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

    def _audit(self, url):
        if not url:
            return "Usage: audit <url>"
        page, found = seo_mod.audit(url.split()[0])
        return seo_mod.format_audit(page, found)

    def _competitors(self, kw):
        if not kw:
            return "Usage: competitors <keyword>"
        return seo_mod.format_competitors(kw, seo_mod.competitors(kw))

    def _gsc(self, arg):
        g = self.gsc or gsc_mod.Gsc()
        parts = arg.split(None, 1)
        sub = parts[0].lower() if parts else "sites"
        known = g.sites()
        if sub == "sites":
            return ("Search Console properties:\n" +
                    "\n".join("- " + s for s in known)) if known else \
                "No properties visible to this Google account."
        if sub not in ("queries", "pages", "opportunities") or len(parts) < 2:
            return "Usage: gsc sites | gsc queries|pages|opportunities <site>"
        site = gsc_mod.resolve_site(known, parts[1])
        if not site:
            return "No property matches '%s'. Try 'gsc sites'." % parts[1]
        dim = "page" if sub == "pages" else "query"
        rows = g.query(site, dimensions=(dim,))
        if sub == "opportunities":
            return gsc_mod.format_rows(
                site, gsc_mod.opportunities(rows),
                "Near-page-one queries (pos 4-20)")
        rows.sort(key=lambda r: -r["clicks"] if r["clicks"] else
                  -r["impressions"] / 1000.0)
        return gsc_mod.format_rows(site, rows, "Top " + dim + "s")

    def _goal(self, text):
        """A goal for the master to plan and dispatch."""
        self._fb["model"] = True
        master = Master(self.home, chain=self.chain)
        ids = master.plan(text)
        spawned = master.step()["spawned"]
        master.close()
        return ("On it. Planned %d task(s), %d worker(s) started. "
                "Ask 'status' any time." % (len(ids), len(spawned)))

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
        hist = self._hist.get(sender)
        messages = [{"role": "system",
                     "content": SYSTEM_PROMPT + SELF_KNOWLEDGE
                     + converse.language_hint(text) + self._hints(text)}]
        messages += [{"role": r, "content": c} for r, c in hist]
        messages.append({"role": "user", "content": text})
        from ..providers import ProviderError
        try:
            reply = chain.chat(messages, max_tokens=self._cfg.get(
                "chat_max_tokens", 600))
        except ProviderError as e:
            return "The model could not answer right now: %s" % e
        reply = converse.strip_repeat(reply, hist)
        self._hist.add(sender, text, reply)
        self._recorded = True
        return reply


def is_owner(cfg, sender):
    """Owner allowlist: only configured numbers may talk to the Envoy."""
    owners = cfg.get("owner_numbers", [])
    norm = sender.lstrip("+")
    return any(norm == o.lstrip("+") for o in owners)
