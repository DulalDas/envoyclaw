# Secrets link

Owner says (Telegram) he wants to give a key, e.g. "Groq key ta dibo".
The bot replies with a one-time HTTPS link. He opens it on his phone, pastes
the key, and it is written to a 600 secrets file the service loads. The key
never goes through chat, logs, or `os.environ`.

Rules in code: token 256 bits random, stored only as a hash, single use,
15 minute expiry, constant-time compare, POST body cap 8 KB, variable-name
allowlist (never Telegram/WhatsApp tokens, PATH, LD_*, PYTHON*), write is
atomic and read back before the page says "saved".

## Config (`config.json`)
```
"secrets": {"base_url": "https://<host>/envoyclaw-secret",
            "port": 8766,
            "env_file": "/etc/envoyclaw/secrets.env",
            "extra_allowed": ["MY_OTHER_KEY"]}
```
No `base_url` (or not https) means no links are issued.

## Infra steps (root, once)
1. `install -d -o envoyclaw -g envoyclaw -m 700 /etc/envoyclaw`
   `install -o envoyclaw -g envoyclaw -m 600 /dev/null /etc/envoyclaw/secrets.env`
2. systemd unit: add `EnvironmentFile=-/etc/envoyclaw/secrets.env` (after the
   existing EnvironmentFile line), `systemctl daemon-reload`. If the unit uses
   `ProtectSystem=strict`, add `ReadWritePaths=/etc/envoyclaw`.
3. Reverse proxy on an HTTPS host (not the fbdl site's own paths). nginx:
   ```
   location /envoyclaw-secret/ {
       proxy_pass http://127.0.0.1:8766/;
       client_max_body_size 16k;
       proxy_set_header X-Real-IP $remote_addr;
       access_log off;      # the token is in the URL path
   }
   ```
   Caddy: `handle_path /envoyclaw-secret/* { reverse_proxy 127.0.0.1:8766 }`
   with logging off for that route. Do not open port 8766 in the firewall.
4. Add the `secrets` block above to the config; restart `envoyclaw`.
5. After a key is saved, restart the service so it is loaded.

## Long numbers count as secrets

Before anything is stored, `secretscan` also blanks a bare 10-18 digit number
(bank account, card, Aadhaar-like 12 digits), a card written with spaces or
dashes, a PAN (`ABCDE1234F`) and an IFSC. The reply is the same fixed
revoke-and-use-the-link warning, and the run log, the chat history and the
prefs table only ever get the redacted text.
