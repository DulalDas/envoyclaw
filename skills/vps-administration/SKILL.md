---
name: vps-administration
description: Administer the owner's VPS over SSH: health, services, logs, cron, packages, with backups before destructive changes.
---
# VPS administration

Command: `vps <host> health | status <service> | logs <service> [n] |
cron | disk | backup <path> | run <command>`, then `vps confirm <id>`.

- Hosts come from `vps_hosts` in config (host, user, port, key_path).
  The SSH key path is the only credential; never ask for or print a key
  or password. Host keys are verified (StrictHostKeyChecking).
- Reads run immediately: uptime, disk, memory, failed units, service
  status, journal tail (capped at 300 lines), crontab, listings.
- Any change (package install, service restart, editing cron, config
  edits) is queued as a PREVIEW with an id and runs only after
  `vps confirm <id>`. Previews expire after an hour.
- Destructive commands (rm, purge/remove packages, disable services,
  overwrite redirects into /etc, /var, /home, DROP) are refused until
  `vps <host> backup <path>` ran in the last 24h.
- Never run: reboot, shutdown, mkfs, dd, rm -rf /, passwd, userdel,
  firewall flush/disable, pipe-to-shell installs, multi-line scripts.
- Workflow for a fix: read first (status, logs), explain the cause, back
  up the file, preview the change, confirm, verify with a read, report
  the exact commands run.
- Limits: needs SSH reachable from the machine running EnvoyClaw; no
  interactive commands (no editors, no sudo password prompts: use a
  user with passwordless sudo for the specific commands, or run as root
  with a key restricted by the owner); a restart can drop the owner's
  own connection, so say so in the preview.
