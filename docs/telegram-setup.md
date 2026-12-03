# Telegram setup

Telegram is the simplest channel: no Meta account, no webhook, no open
port. EnvoyClaw long-polls the Bot API and only answers your account.

1. In Telegram, open @BotFather, send `/newbot`, pick a name and a
   username ending in `bot`. Copy the token it gives you.
2. Put the token in the environment (never in the repo):
   `export TELEGRAM_BOT_TOKEN=...` or point
   `TELEGRAM_BOT_TOKEN_FILE` at a file that holds only the token.
3. Find your numeric Telegram user id (for example with @userinfobot)
   and add it as an owner: `python3 -m envoyclaw pair-telegram 123456789`
4. Optional, for a real chat assistant instead of task planning, set
   `"default_mode": "chat"` in `config.json`. In `goal` mode (default)
   free text is planned into ledger tasks; `task <goal>` always does that.
5. Run it: `python3 -m envoyclaw run --telegram --no-webhook`

Notes:

- Only ids in `owner_telegram_ids` get answers. Everyone else is ignored.
- One bot token can have only one poller. If OpenClaw, another script or
  a webhook uses the same token, Telegram returns HTTP 409.
- Only private chats are handled. Groups, media and edits are ignored.
- Chat mode keeps the last few turns in memory only; a restart clears them.
- Reminders reach you on Telegram too (`remind me in 20 minutes to ...`).
