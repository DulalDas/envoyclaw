---
name: cpanel-administration
description: Manage a cPanel account through its UAPI: files, cron, databases, domains and subdomains, email accounts.
---
# cPanel administration

Command: `cpanel <site> <Module> <function> [k=v ...]`, `cpanel backup
<site>`, `cpanel confirm <id>`.

- Sites come from `cpanel_sites` in config (host, port 2083, user,
  `token_env`). The credential is a cPanel API token held in that
  environment variable; never ask for a cPanel password in chat.
- Reads run at once (functions starting list/get/count/stat/...):
  `Cron list_cron`, `Mysql list_databases`, `DomainInfo domains_data`,
  `Email list_pops`, `Fileman list_files dir=public_html`.
- Changes (create database, add cron, add subdomain, add email account,
  save a file) are previewed and run only after `cpanel confirm <id>`.
- Deleting anything (names with delete/remove/purge/drop/suspend/empty)
  is refused until `cpanel backup <site>` ran in the last 24h. Say what
  will be deleted in the preview.
- Examples: `cpanel main SubDomain addsubdomain domain=blog
  rootdomain=example.com dir=blog`; `cpanel main Cron add_line
  command=... minute=0 hour=3 day=* month=* weekday=*`.
- Limits: UAPI covers most of the above; anything it does not (some
  reseller or WHM tasks, certain themes) needs the cPanel web UI, which
  is the browser-flow route and carries the usual captcha/2FA limits.
  A shared host may disable API tokens or some modules; the error says
  so.
