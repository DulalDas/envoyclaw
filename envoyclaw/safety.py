"""Safety rails for a self-hosted agent that runs shell commands.

The owner runs EnvoyClaw on their own machine, and the master already
verifies results, but one hallucinated command should never be able to
wipe a disk or exfiltrate secrets. check_command() is a conservative
blocklist applied before any model-planned command runs. It is not a
sandbox; docs/honest-limits.md says so plainly.

Standard library only.
"""

import re

# Patterns that never run, whoever asks. Checked case-insensitively
# against the whole command string.
BLOCKED = [
    (r"rm\s+(-\w*\s+)*-[a-z]*r[a-z]*f[a-z]*\s+(/|~|\$HOME|\*)",
     "recursive force-delete of a root/home path"),
    (r"rm\s+(-\w+\s+)*-[a-z]*r", "recursive delete (run it yourself if you mean it)"),
    (r"\bmkfs\b", "filesystem format"),
    (r"\bdd\b[^\n]*\bof=/dev/", "raw write to a device"),
    (r":\s*\(\s*\)\s*\{", "fork bomb"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "system power control"),
    (r"\bchmod\s+(-\w+\s+)*777\s+/\b", "world-writable root"),
    (r"\b(curl|wget)\b[^\n]*\|\s*(bash|sh)\b", "pipe remote script into a shell"),
    (r">\s*/dev/sd[a-z]", "overwrite a disk device"),
    (r"\bmknod\b", "device node creation"),
    # Things that destroy history or a database rather than a disk: they
    # were refused on the vps path but a worker command could still run
    # them.
    (r"git\s+push\b[^\n]*--force", "force-push (history is lost)"),
    (r"git\s+push\b[^\n]*\s-f\b", "force-push (history is lost)"),
    (r"git\s+reset\s+--hard", "reset --hard (uncommitted work is lost)"),
    (r"git\s+clean\s+-[a-z]*f", "git clean -f (untracked work is lost)"),
    (r"\bdrop\s+(database|schema|table)\b", "dropping a database object"),
    (r"\btruncate\s+table\b", "truncating a table"),
    (r"\bdropdb\b|mysqladmin[^\n]*\bdrop\b", "dropping a database"),
    (r"\biptables\s+-F\b", "flushing the firewall"),
    (r"\bufw\s+(disable|reset)\b", "switching the firewall off"),
    (r"\bchmod\s+(-\w+\s+)*777\s+/(home|var/www|opt)\b",
     "world-writable live tree"),
]


def check_command(cmd):
    """Return (ok, reason). ok=False means the command is refused."""
    for pattern, reason in BLOCKED:
        if re.search(pattern, cmd, re.IGNORECASE):
            return False, reason
    return True, ""


def redact_secrets(text, secret_values):
    """Replace any known secret value in outbound text with [redacted].

    Call with the values of API keys before a log line or chat message
    leaves the process. Never called with the values logged elsewhere.
    """
    for value in secret_values:
        if value and len(value) >= 8:
            text = text.replace(value, "[redacted]")
    return text
