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

## Batch 2: habits, memory, failures

- **Preference learner.** Explicit statements ("I prefer ...", "always ...")
  and his writing language are saved to `profile.md` (plain file) and put in
  prompts as hints. `profile` lists, `forget pref <id>` removes.
- **Ask when unsure.** If the router finds the request truly ambiguous it asks
  ONE short question, remembers the answer, and does not ask the same
  thing again.
- **Failure autopsy.** A task that runs out of attempts gets
  `autopsies/<task>.md` with a rule-based root cause (safety block, no plan,
  timeout, missing tool, rate limit, bad proof ...). The cause goes into
  the lesson. `autopsies` lists them.
- **Ranked memory.** Memory search uses SQLite FTS5 (BM25) with a keyword
  fallback; the index rebuilds itself when files change.
- **Nightly consolidation.** Once a day: a journal entry in
  `memory/journal.md`, exact duplicate notes removed, lesson QC. It never
  edits a note you wrote.

## Batch 3: tuning, skills, routing, review

- **Prompt self-tuning.** `tune` drafts up to 3 routing hints from
  rated-down answers and corrections, tests them on the regression suite
  (a hint that breaks a passing case is blocked), and shows the exact
  lines. `approve tuning <id>` applies, `revert tuning` undoes. Never
  applied without approval.
- **Auto skills.** Three similar successful tasks become a SKILL.md
  proposal through the normal proof + `approve proposal <id>` flow.
- **Smart routing + quota.** Each model call is recorded; the provider
  that works for this kind of task goes first, one that just hit HTTP 429
  or its `daily_limit` goes last. `usage` shows today's calls. Set
  `"daily_limit": N` on a provider in config.json to get the warning.
- **Weekly review.** One message a week: requests, thumbs, new rules,
  failures by cause, model health, and what waits for his OK.
- **Proactive suggestions.** A request repeated on 3+ days at a daily or
  weekly rhythm is offered as a scheduled job, once. Only "yes" creates it;
  "no" is permanent for that habit.

## Batch 4: safety and proof

- **Real Telegram round-trip test** (`tests/test_telegram_e2e.py`): a local
  mock of the Bot API, real HTTP, checks polling, typing keep-alive, reply
  with thumbs buttons, button press, stranger ignored. It caught a
  threading bug in the learning store that unit tests missed.
- **Self-update safety.** On start the daemon smoke-checks imports, config
  and databases; a failure exits non-zero so the deploy script's service
  check rolls the release back. After an update it replays the regression
  suite once and warns him about newly broken cases (warn only: the model
  is an outside service). `python -m envoyclaw selfcheck` runs the smoke check by hand.
- **Learning log.** `python -m envoyclaw learning-log --out docs/learning-log.md`
  writes counts and rates only (no private text), safe to publish.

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

## Autonomy (on by default)

`auto_apply_skill_changes` and `auto_apply_tuning` default to true. A skill
change applies after its proof commands pass. A prompt tuning applies after
the regression suite does not get worse AND at least 5 suite cases were
replayed. Every auto-applied change is logged (`auto_changes` table) and
listed in the weekly review under "Changes I made to myself this week".
Turn off: set either key to false in config.json. Undo a tuning: `revert tuning`.
