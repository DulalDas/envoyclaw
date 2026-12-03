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

import threading
import time

from .assistant.brain import Brain, is_owner
from .channels import webhook, whatsapp
from .config import load_config
from .master import Master
from .scheduler import Scheduler


class Daemon:
    def __init__(self, home, chain=None):
        self.home = home
        self.config = load_config(home)
        self.brain = Brain(home, chain=chain)
        self._sender = None
        self._sender_error = None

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

    def tick(self, now=None):
        master = Master(self.home, chain=self.brain.chain)
        try:
            master.step()
        finally:
            master.close()
        sched = Scheduler(self.home)
        due = sched.due(now)
        sched.close()
        owners = self.config.get("owner_numbers", [])
        for job in due:
            prompt = job["prompt"]
            if prompt.startswith("REMINDER:"):
                for owner in owners:
                    self.reply(owner, prompt)
            else:
                master = Master(self.home, chain=self.brain.chain)
                try:
                    master.plan(prompt)
                    master.step()
                finally:
                    master.close()
        return len(due)

    def run(self, port=8080, interval=30, verify_token=""):
        thread = threading.Thread(
            target=webhook.serve,
            args=(port, self.on_message, verify_token),
            daemon=True)
        thread.start()
        print("envoyd up: webhook on :%d, tick every %ds" % (port,
                                                             interval))
        while True:
            try:
                self.tick()
            except Exception as e:
                print("[tick error: %s]" % e)
            time.sleep(interval)
