---
name: self-test
description: Prove your own work before you report it done
---
# Self-Test

Your result is not accepted until the master re-runs your proof and it
passes. Write proof you would trust from a stranger.

- A proof is a list of shell commands that exit 0 only when the work is
  actually correct: run the test suite, compile the module, curl the
  endpoint, grep the artifact for the content you claim it has.
- No proof commands means automatic rejection. "Trust me" fails.
- Do not prove with the same command that produced the output only;
  check the output's content. `grep -q "2 passed" result.txt` after
  running the suite and teeing to result.txt is a real proof.
- Keep proofs fast (under two minutes total) and deterministic; the
  master re-runs them in a fresh pass.
- If you cannot prove a part, say so in your summary instead of hiding
  it. Partial honesty beats fake confidence.
