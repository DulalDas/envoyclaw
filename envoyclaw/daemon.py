"""envoyd: the long-running daemon that makes EnvoyClaw an assistant
instead of a library.

The loop, every `interval` seconds:
  1. master.step()      - recover, verify proofs, dispatch workers
  2. scheduler.due()    - fire reminders (message the owner) and
                          heartbeat/cron jobs (become ledger tasks)
The webhook server runs in a thread and answers inbound WhatsApp
messages through the brain. Only numbers in owner_numbers get answers;
EnvoyClaw is a personal assistant, not a public bot, so everyone else
is politely ignored.

Standard library only.
"""

import contextlib
import os
import threading
import time

from .assistant import media as media_mod
from .assistant.brain import Brain, is_owner
from .channels import inbox, telegram, webhook, whatsapp
from . import autoskill, consolidate, review, selfcheck, suggest
from .config import load_config
from .learn import Learner
from .master import Master
from .scheduler import Scheduler


class Daemon:
    def __init__(self, home, chain=None):
        self.home = home
        self.config = load_config(home)
        self.brain = Brain(home, chain=chain)
        self._sender = None
        self._sender_error = None
        self.tg = None  # TelegramClient when the Telegram channel is on

    @property
    def sender(self):
        if self._sender is None and self._sender_error is None:
            try:
                self._sender = whatsapp.sender_from_config(self.config)
            except whatsapp.SendError as e:
                self._sender_error = str(e)
        return self._sender

    def reply(self, to_number, text):
        sender = self.sender
        if sender is None:
            print("[no sender configured: %s] reply to %s: %s"
                  % (self._sender_error, to_number, text))
            return
        try:
            sender.send(to_number, text)
        except whatsapp.SendError as e:
            print("[send failed: %s]" % e)

    def on_message(self, route, sender, text):
        cfg = self.config
        if not is_owner(cfg, sender):
            return  # private assistant: strangers get silence, not service
        try:
            reply = self.brain.handle(sender, text)
        except Exception as e:  # a bad message must never kill the daemon
            reply = "Something went wrong handling that: %s" % e
        self.reply(sender, reply)

    def on_telegram(self, user_id, chat_id, text):
        """Inbound Telegram message. Owner ids only; others get silence."""
        if not telegram.is_owner(self.config, user_id):
            return
        # Typing stays on until the reply is actually sent: Telegram
        # clears the indicator after ~5s, so it is re-sent every 4s.
        with self._typing(chat_id):
            try:
                reply = self.brain.handle("tg:%s" % user_id, text)
            except Exception as e:  # a bad message must never kill the daemon
                reply = "Something went wrong handling that: %s" % e
            self.tg_send(chat_id, reply,
                         speak=media_mod.should_speak("text", text))

    def _typing(self, chat_id):
        if self.tg is None:
            return contextlib.nullcontext()
        return telegram.TypingKeepAlive(self.tg, chat_id)

    def on_telegram_callback(self, user_id, chat_id, data, callback_id):
        """A thumbs button under a reply: fb:<run id>:up|down."""
        if not telegram.is_owner(self.config, user_id) or self.tg is None:
            return
        parts = (data or "").split(":")
        if len(parts) != 3 or parts[0] != "fb" or parts[2] not in ("up",
                                                                    "down"):
            self.tg.answer_callback(callback_id)
            return
        try:
            msg = self.brain.rate("tg:%s" % user_id, parts[1],
                                  1 if parts[2] == "up" else -1)
        except Exception as e:
            msg = "Could not save that: %s" % e
        self.tg.answer_callback(callback_id, "Noted")
        self.tg_send(chat_id, msg)

    def on_telegram_media(self, user_id, chat_id, kind, file_id, caption,
                          mime, size):
        if not telegram.is_owner(self.config, user_id) or self.tg is None:
            return
        with self._typing(chat_id):
            try:
                if size and size > telegram.MAX_MEDIA:
                    reply = "That file is too big (limit 8 MB)."
                else:
                    data = self.tg.download(file_id)
                    reply = self.brain.handle_media(
                        "tg:%s" % user_id, kind, data, mime, caption)
            except Exception as e:
                reply = "Could not handle that %s: %s" % (kind, e)
            self.tg_send(chat_id, reply,
                         speak=media_mod.should_speak(kind, caption or ""))

    def _speak(self, chat_id, text):
        """Send the reply as a spoken Bengali voice note.

        Returns False when speech is unavailable, so the caller sends the
        text instead: a missing voice note must never mean no answer.
        """
        said = str(text)
        short = media_mod.speech_text(said)
        trimmed = len(short) < len(said.strip())
        try:
            data, seconds = media_mod.speak(self.config, said)
        except media_mod.MediaError as e:
            print("[voice reply failed: %s]" % e)
            return False
        path = os.path.join(self.home, "voice-%d.ogg" % int(time.time()))
        try:
            with open(path, "wb") as f:
                f.write(data)
            if trimmed:  # the spoken version is shorter: send it all too
                self.tg.send(chat_id, said)
            self.tg.send_voice(chat_id, path, duration=seconds)
        except (telegram.TelegramError, OSError) as e:
            print("[voice send failed: %s]" % e)
            return False
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        return True

    def tg_send(self, chat_id, text, speak=False):
        if self.tg is None:
            print("[telegram off] reply to %s: %s" % (chat_id, text))
            return
        try:
            photo = getattr(text, "photo", None)
            if photo:
                try:
                    self.tg.send_photo(chat_id, photo, str(text))
                finally:
                    try:
                        os.remove(photo)
                    except OSError:
                        pass
                return
            if speak and self._speak(chat_id, text):
                return
            buttons = None
            run_id = getattr(text, "run_id", None)
            if run_id and getattr(text, "ask_feedback", False) and \
                    self.config.get("feedback_buttons", True):
                buttons = [("\U0001f44d", "fb:%s:up" % run_id),
                           ("\U0001f44e", "fb:%s:down" % run_id)]
            if buttons:
                self.tg.send(chat_id, text, buttons=buttons)
            else:
                self.tg.send(chat_id, text)
        except telegram.TelegramError as e:
            print("[telegram send failed: %s]" % e)

    def notify_owners(self, text):
        """Message every owner on every channel that is configured."""
        for owner in self.config.get("owner_numbers", []):
            self.reply(owner, text)
        for uid in self.config.get("owner_telegram_ids", []):
            self.tg_send(uid, text)  # a private chat id equals the user id

    def _daily_qc(self, now=None):
        """Lesson hygiene (merge duplicates, expire useless ones), at
        most once a day. Never raises."""
        now = now or time.time()
        stamp = os.path.join(self.home, "learning_qc.ts")
        try:
            last = 0
            if os.path.exists(stamp):
                with open(stamp) as f:
                    last = float(f.read())
            if now - last < 86400:
                return None
            res = consolidate.run(self.home, self.brain.learning,
                                  chain=self.brain._model_or_none(), now=now)
            with open(stamp, "w") as f:
                f.write(str(now))
            return res
        except Exception as e:
            print("[lesson qc error: %s]" % type(e).__name__)
            return None

    def _periodic(self, now=None):
        """Weekly review, quota warnings, habit suggestions, auto skills.
        Each is rate-limited by a stamp file; none can raise."""
        now = now or time.time()
        learning = self.brain.learning
        try:
            if review.due(self.home, now):
                review.mark(self.home, now)
                chain = self.brain._model_or_none()
                learner = Learner(self.home, chain=chain)
                try:
                    if learning.rating_stats()["down"] >= 3 and chain:
                        from . import tuning
                        tuning.propose(self.home, learning, self.brain.suite,
                                       chain, self.config)
                    master = Master(self.home, chain=chain)
                    try:
                        autoskill.scan(self.home, master.ledger, learner,
                                       chain)
                    finally:
                        master.close()
                except Exception as e:
                    print("[weekly prep error: %s]" % type(e).__name__)
                self.notify_owners(review.build(self.home, learning, learner,
                                                now))
        except Exception as e:
            print("[weekly review error: %s]" % type(e).__name__)
        try:
            stats = getattr(self.brain._model_or_none(), "stats", None)
            if stats is not None:
                stamp = os.path.join(self.home, "quota_warned.ts")
                today = time.strftime("%Y-%m-%d", time.localtime(now))
                warned = open(stamp).read() if os.path.exists(stamp) else ""
                if warned != today:
                    for name, used, limit in stats.warnings(now=now):
                        self.notify_owners(
                            "Model quota: %s used %d of %d calls today."
                            % (name, used, limit))
                        with open(stamp, "w") as f:
                            f.write(today)
        except Exception as e:
            print("[quota warn error: %s]" % type(e).__name__)
        try:
            offer = suggest.next_offer(learning, now)
            if offer:
                self.notify_owners(offer["text"])
        except Exception as e:
            print("[suggest error: %s]" % type(e).__name__)

    def _monitor_tick(self, now=None):
        """Site checks, alerts and the morning briefing, in a background
        thread so a slow site never delays the daemon's other work."""
        import threading
        from .assistant import monitor as monitor_mod
        if getattr(self, "_monitor_busy", False):
            return
        mon = monitor_mod.Monitor(self.home, self.config,
                                  now=(lambda: now) if now else None)
        if not (mon.due() or mon.briefing_due()):
            return
        self._monitor_busy = True

        def work():
            try:
                if mon.briefing_due():
                    mon.mark_briefing()
                    self.notify_owners(mon.briefing(fresh=True))
                else:
                    for msg in mon.check_all():
                        self.notify_owners(msg)
            except Exception as e:
                print("[monitor error: %s]" % type(e).__name__)
            finally:
                self._monitor_busy = False
        if now is not None:  # tests: run inline
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def _study_tick(self, now=None):
        """Read up on due study topics in a background thread, at most
        one run at a time."""
        import threading
        from .assistant import study as study_mod
        if getattr(self, "_study_busy", False):
            return
        st = study_mod.Study(self.home, self.config,
                             chain=self.brain._model_or_none(),
                             search=self._study_search,
                             now=(lambda: now) if now else None)
        if not st.due():
            return
        self._study_busy = True

        def work():
            try:
                lines = st.run_due()
                if lines and self.config.get("study", {}).get("notify",
                                                              True):
                    self.notify_owners("\n".join(lines))
            except Exception as e:
                print("[study error: %s]" % type(e).__name__)
            finally:
                self._study_busy = False
        if now is not None:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _study_search(q):
        from .assistant.research import search
        return search(q, 3)

    def tick(self, now=None):
        master = Master(self.home, chain=self.brain.chain)
        try:
            master.step()
        finally:
            master.close()
        self._daily_qc(now)
        self._periodic(now)
        try:
            self._monitor_tick(now)
        except Exception as e:
            print("[monitor tick error: %s]" % type(e).__name__)
        try:
            self._study_tick(now)
        except Exception as e:
            print("[study tick error: %s]" % type(e).__name__)
        sched = Scheduler(self.home)
        due = sched.due(now)
        sched.close()
        for job in due:
            prompt = job["prompt"]
            if prompt.startswith("REMINDER:"):
                self.notify_owners(prompt)
            elif prompt.startswith("RUN:"):
                # A habit he approved ("yes" to a suggestion): run it
                # through the brain and send him the answer.
                try:
                    out = self.brain.handle("scheduled", prompt[4:].strip())
                except Exception as e:
                    out = "Scheduled run failed: %s" % e
                self.notify_owners(str(out))
            else:
                master = Master(self.home, chain=self.brain.chain)
                try:
                    master.plan(prompt)
                    master.step()
                finally:
                    master.close()
        return len(due)

    def startup_guard(self):
        """Smoke-check the freshly deployed code. A failure exits non-zero
        so the deploy script's service check rolls the release back."""
        problems = selfcheck.smoke(self.home)
        if problems:
            print("envoyd: selfcheck FAILED: " + "; ".join(problems[:5]))
            raise SystemExit(1)

    def _regression_watch(self):
        """After an update: replay the suite once, warn about breakage."""
        try:
            chain = self.brain._model_or_none()
            if chain is None:
                return None
            res = selfcheck.regression(self.home, chain, self.config)
            if res["broke"]:
                self.notify_owners(
                    "After the update to %s, %d answer(s) that used to route "
                    "right now fail: %s. Nothing was rolled back. Say "
                    "'revert tuning' if a recent tuning caused it."
                    % (res["code"], len(res["broke"]),
                       "; ".join(r[:40] for r in res["broke"][:3])))
            return res
        except Exception as e:
            print("[regression watch error: %s]" % type(e).__name__)
            return None

    def run(self, port=8080, interval=30, verify_token="",
            use_webhook=True, use_telegram=False):
        self.startup_guard()
        threading.Thread(target=self._regression_watch, daemon=True).start()
        if use_webhook:
            thread = threading.Thread(
                target=webhook.serve,
                args=(port, self.on_message, verify_token),
                daemon=True)
            thread.start()
            print("envoyd: webhook on :%d" % port)
        links = getattr(self.brain, "secrets", None)
        if links is not None and links.base_url.startswith("https://"):
            threading.Thread(target=links.serve, daemon=True).start()
            print("envoyd: secrets link listener on 127.0.0.1:%d"
                  % links.port)
        if use_telegram:
            self.tg = telegram.TelegramClient()
            self.brain.notifier = self.notify_owners
            # The poller only enqueues; one worker answers the backlog in
            # order, so a slow model call never makes later messages wait
            # unseen or get lost.
            self.inbox = inbox.Inbox(self.on_telegram,
                                     self.on_telegram_media,
                                     self.on_telegram_callback)
            threading.Thread(
                target=telegram.poll_forever,
                args=(self.tg, self.inbox.submit_text),
                kwargs={"media_handler": self.inbox.submit_media,
                        "callback_handler": self.inbox.submit_callback},
                daemon=True).start()
            print("envoyd: telegram polling (owners: %d)"
                  % len(self.config.get("owner_telegram_ids", [])))
            try:
                self.brain.resume_build()  # a build cut off by a restart
            except Exception as e:
                print("[resume build error: %s]" % type(e).__name__)
        print("envoyd up, tick every %ds" % interval)
        while True:
            try:
                self.tick()
            except Exception as e:
                print("[tick error: %s]" % e)
            time.sleep(interval)
