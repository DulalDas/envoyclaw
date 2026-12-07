# Deploying EnvoyClaw

No secrets in this file. Production is one Linode server (Mumbai, `45.79.126.166`).

## Normal path (automatic)
Push to `main`. GitHub Actions (`.github/workflows/ci.yml`) runs the tests on
Python 3.9 / 3.10 / 3.12. Only when all three are green does the `deploy` job
SSH in as the restricted user `deploy` and send the commit sha.

The server side (`/usr/local/bin/envoyclaw-deploy`, run via sudo) then:
1. backs up `/opt/envoyclaw/app` to `/opt/envoyclaw/backups/app-pre-<sha>-<time>.tgz` (keeps 10)
2. fetches, checks the sha is on `origin/main`, fast-forwards only
3. runs the unit tests on the server
4. restarts `envoyclaw` and checks it is active
5. on any failure: resets to the previous commit and restarts (automatic rollback)

## Access (what exists and why)
- `deploy` user: its SSH key is forced to `/usr/local/bin/envoyclaw-deploy-entry`,
  which accepts only a 40-character commit sha. No shell, no other commands.
  Sudo allows only `envoyclaw-deploy <sha>`.
- Deploy key: private key is the GitHub Actions secret `DEPLOY_SSH_KEY`. A
  recovery copy of the key (32-byte seed, base64) is in Dulal's Instinct vault
  as "EnvoyClaw deploy key seed (base64 ed25519, deploy@45.79.126.166)".
  Rebuild with: `Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed))`
  (python `cryptography`), write it as OpenSSH format, `chmod 600`.
- Break-glass: root SSH is still enabled (key-based). Linode API token (vault)
  can reset a disk root password as a last resort, but that needs a reboot.
- GitHub pushes: use a fine-grained token limited to this repo (Contents
  read/write, Actions read, Secrets none), not a classic token.

## Manual deploy / rollback
- Manual deploy of a pushed commit: `ssh -i <deploy key> deploy@45.79.126.166 <40-char-sha>`
- Roll back: on the server, `tar xzf /opt/envoyclaw/backups/<file>.tgz -C /opt/envoyclaw`,
  `chown -R envoyclaw:envoyclaw /opt/envoyclaw/app`, `systemctl restart envoyclaw`.
