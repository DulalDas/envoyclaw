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
