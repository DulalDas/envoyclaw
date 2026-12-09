"""envoy CLI: inspect and steer EnvoyClaw from a terminal.

The same operations are exposed over WhatsApp; the CLI is always
available, even on a headless server over SSH.
"""

import argparse
import json
import os
import sys
import time

from . import __version__
from .ledger import Ledger

DEFAULT_HOME = os.path.expanduser("~/.envoyclaw")


def home_from(args):
    return args.home or os.environ.get("ENVOYCLAW_HOME", DEFAULT_HOME)


def open_ledger(args):
    home = home_from(args)
    return Ledger(os.path.join(home, "ledger.db"))


def cmd_init(args):
    home = home_from(args)
    os.makedirs(home, exist_ok=True)
    os.makedirs(os.path.join(home, "memory"), exist_ok=True)
    os.makedirs(os.path.join(home, "workspace"), exist_ok=True)
    ledger = Ledger(os.path.join(home, "ledger.db"))
    n = ledger.recover()
    ledger.close()
    print("EnvoyClaw home ready at %s" % home)
    if n:
        print("Recovered %d interrupted task(s) back to the queue." % n)
    return 0


def cmd_status(args):
    ledger = open_ledger(args)
    counts = ledger.summary()
    print("EnvoyClaw v%s" % __version__)
    for state in ("pending", "running", "verifying", "done", "failed",
                  "cancelled"):
        print("  %-10s %d" % (state, counts[state]))
    blocked = ledger.blocked()
    if blocked:
        print("  blocked    %d (waiting on dependencies)" % len(blocked))
    ledger.close()
    return 0


def cmd_add(args):
    ledger = open_ledger(args)
    task_id = ledger.add_task(args.title, instructions=args.instructions or "",
                              priority=args.priority)
    print("added %s: %s" % (task_id, args.title))
    ledger.close()
    return 0


def cmd_list(args):
    ledger = open_ledger(args)
    tasks = ledger.list_tasks(args.state)
    for t in tasks:
        print("%s  %-10s %s" % (t["id"], t["status"], t["title"]))
    if not tasks:
        print("no tasks")
    ledger.close()
    return 0


def cmd_events(args):
    ledger = open_ledger(args)
    for e in reversed(ledger.events(args.task, args.limit)):
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"]))
        print("%s  %-10s %s  %s" % (ts, e["kind"], e["task_id"] or "-",
                                    e["detail"]))
    ledger.close()
    return 0


def cmd_cancel(args):
    ledger = open_ledger(args)
    ok = ledger.cancel(args.task, reason="via CLI")
    print("cancelled" if ok else "could not cancel (already terminal?)")
    ledger.close()
    return 0 if ok else 1


def cmd_selfcheck(args):
    from . import selfcheck
    problems = selfcheck.smoke(home_from(args))
    print("code %s" % selfcheck.code_id())
    for p in problems:
        print("PROBLEM:", p)
    print("selfcheck: %s" % ("FAILED" if problems else "ok"))
    return 1 if problems else 0


def cmd_learning_log(args):
    from . import learninglog
    from .learning import LearningStore
    home = home_from(args)
    text = learninglog.build(home, LearningStore(home))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("wrote", args.out)
    else:
        print(text)
    return 0


def cmd_run(args):
    from .daemon import Daemon
    home = home_from(args)
    daemon = Daemon(home)
    daemon.run(port=args.port, interval=args.interval,
               verify_token=args.verify_token,
               use_webhook=not args.no_webhook,
               use_telegram=args.telegram)
    return 0


def cmd_chat(args):
    from .assistant.brain import Brain
    home = home_from(args)
    brain = Brain(home)
    print("EnvoyClaw local chat. Ctrl-D to exit.")
    while True:
        try:
            line = input("you> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.strip():
            print("envoy> " + brain.handle("cli", line))
    return 0


def cmd_pair(args):
    from .config import load_config, save_config
    home = home_from(args)
    cfg = load_config(home)
    owners = cfg.setdefault("owner_numbers", [])
    if args.number not in owners:
        owners.append(args.number)
        save_config(home, cfg)
    print("owner added: %s (%d total)" % (args.number, len(owners)))
    return 0


def cmd_pair_telegram(args):
    from .config import load_config, save_config
    home = home_from(args)
    cfg = load_config(home)
    owners = cfg.setdefault("owner_telegram_ids", [])
    if str(args.user_id) not in [str(o) for o in owners]:
        owners.append(int(args.user_id))
        save_config(home, cfg)
    print("telegram owner added: %s (%d total)" % (args.user_id,
                                                   len(owners)))
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="envoy",
        description="EnvoyClaw - lean self-hosted agentic assistant")
    p.add_argument("--version", action="version",
                   version="envoyclaw %s" % __version__)
    p.add_argument("--home", help="EnvoyClaw home dir (default ~/.envoyclaw)")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("init", help="create the home directory and database")

    sub.add_parser("status", help="task counts by state")

    sp = sub.add_parser("add", help="add a task to the ledger")
    sp.add_argument("title")
    sp.add_argument("--instructions")
    sp.add_argument("--priority", type=int, default=0)

    sp = sub.add_parser("list", help="list tasks")
    sp.add_argument("--state")

    sp = sub.add_parser("events", help="show the audit trail")
    sp.add_argument("--task")
    sp.add_argument("--limit", type=int, default=20)

    sp = sub.add_parser("cancel", help="cancel a task")
    sp.add_argument("task")

    sp = sub.add_parser("run", help="run the daemon (envoyd)")
    sp.add_argument("--port", type=int, default=8080)
    sp.add_argument("--interval", type=int, default=30)
    sp.add_argument("--verify-token", default="")
    sp.add_argument("--no-webhook", action="store_true",
                    help="do not open the WhatsApp webhook port")
    sp.add_argument("--telegram", action="store_true",
                    help="poll Telegram (needs TELEGRAM_BOT_TOKEN)")

    sub.add_parser("chat", help="talk to the Envoy from this terminal")

    sub.add_parser("selfcheck", help="smoke-check the code and databases")

    sp = sub.add_parser("learning-log",
                        help="counts-only learning report (safe to publish)")
    sp.add_argument("--out", default="")

    sp = sub.add_parser("pair", help="add an owner WhatsApp number")
    sp.add_argument("number")

    sp = sub.add_parser("pair-telegram",
                        help="add an owner Telegram user id")
    sp.add_argument("user_id")
    return p


COMMANDS = {
    "init": cmd_init,
    "status": cmd_status,
    "add": cmd_add,
    "list": cmd_list,
    "events": cmd_events,
    "cancel": cmd_cancel,
    "run": cmd_run,
    "chat": cmd_chat,
    "selfcheck": cmd_selfcheck,
    "learning-log": cmd_learning_log,
    "pair": cmd_pair,
    "pair-telegram": cmd_pair_telegram,
}


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not args.command:
        build_parser().print_help()
        return 0
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
