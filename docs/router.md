# Intent router (chat mode)

Order for each owner message:
1. Exact commands (`seo ...`, `apply <id>`, `remind me ...`) run directly.
2. A message containing a URL runs `browse` (or `shot` / `audit` if the
   message says screenshot / audit / seo).
3. Otherwise, for messages of 3+ words, the model picks 0 to 3 tools as
   JSON, the tools run, and the model answers from their results.
4. No tool fits, or the router fails: normal chat.

Hard limits in code, whatever the model returns: only research, browse,
shot, audit, seo, competitors, gsc, gh reads and `edit` previews can be
routed. `apply`, `rollback` and `login` never are. Edit and GitHub-issue
previews are returned verbatim with their change id. Tool output is
treated as untrusted data in the answer step.

Site names (`calculatr`, `gotrek`, ...) map to URLs through
`DEFAULT_SITE_HINTS` in `assistant/router.py`; override or extend with
`"site_hints": {"name": "https://..."}` in config.json.

Cost: a routed message uses two model calls (route, answer).

## operate (v0.7.0)

`operate <url> :: <task>` drives a real headless Chrome one step at a
time: the model sees the page text and a numbered list of fields and
buttons, picks one action (fill, select, click, press Enter, goto, wait,
done), code performs it, repeat (max 10 steps, 150 s). It brings back the
actual output plus a screenshot. Code refuses: private hosts, password and
file fields, and clicks on pay / buy / checkout / delete / sign in /
subscribe style buttons. The router picks it from plain language, and a
short follow-up like "koro" continues the previous request.
