# Self-improvement in EnvoyClaw: what it does and does not do

EnvoyClaw can improve itself. That sentence needs exact limits, so here
they are.

## What it does

**1. Lessons memory.** Every finished task, accepted or failed, writes
one distilled lesson to `memory/lessons.md`. When a similar task comes
up later, the worker's prompt includes the relevant lessons. Effect:
a method that failed twice is not tried a third time; a trick that
worked is reused. This is retrieval of the project's own history,
nothing more magical.

**2. Skill self-improvement.** A worker or the master can draft an
improved `SKILL.md` (for example after discovering a better method).
The draft is filed as a *proposal* with its own proof commands. The
change lands only when the proof passes AND either the owner approves
it or `auto_apply_skill_changes` is set to true in config.json. The
default is owner approval.

**3. Regression guard with rollback.** Any self-modified file is written
only through `guarded_apply_file`: after the write, the proof/test
command runs again. If it fails, the original bytes are restored and
the failure is recorded. A bad self-edit can never leave the tree
broken.

## Learning from the owner (batch 1)

- **Correction memory.** A message that opens with "no", "wrong", "na",
  "vul", "ami bolechi" ... right after an answer becomes a standing rule
  in `learning.db`. Rules are put into every chat and worker prompt.
  `rules` lists them, `forget rule <id>` deletes one.
- **Thumbs feedback.** Telegram replies carry a thumbs up / down. Down asks
  "what did you want?" and saves the answer as a rule. Up on a tool-using
  answer saves it as a regression case. Typing the emoji works on any channel.
- **Lesson quality.** Lessons are scored (helped / failed), deduplicated and
  expired by a daily pass. Finished tasks now write lessons and credit the
  lessons they used. `lessons` shows the scores.
- **Self-evaluation.** Before a tool-based answer is sent, numbers in it
  must appear in the tool output, plus an optional model second opinion
  (`self_eval_model`, default on). Doubts are appended to the reply.
- **Regression suite.** `suite` lists cases, `suite run` replays them
  against the current router prompt; `evalsuite.gate()` blocks changes
  that break cases that passed.

## What it does NOT do

- **It does not change its own goals.** The owner sets tasks. The
  system can propose process improvements, never new objectives.
- **It does not retrain or fine-tune models.** The language model is an
  external API; EnvoyClaw's "learning" is files it can show you.
- **It does not modify itself silently.** Every lesson, proposal and
  applied change is a plain file plus ledger events you can read
  (`envoy events`). Nothing changes without a passing proof, and code
  or skill changes default to requiring your approval.
- **It does not guarantee improvement.** A distilled lesson can be
  wrong; a proposed skill edit can be useless. The gates (proof +
  approval + rollback) limit the damage, they do not make every change
  good. Review proposals like you would a junior colleague's PR.
