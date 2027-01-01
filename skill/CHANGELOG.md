# Changes of the skill

Numbers: the first changes when old submissions no longer pass, the second when a step or a rule is new or different, the third for wording. Every change of `SKILL.md` needs a new number here and in `versions.json`; a test checks it.

## 1.5.0 (2027-01-01)
- Text files must be UTF-8. The privacy check also finds Windows home folders and private data written with JSON escapes; `wbc pack` removes the same forms from the transcript.

## 1.4.1 (2026-12-31)
- Corrected: on `TR02-SUPER-001` handing in no change scores 0. It is the benchmark's simple rule without AI that scores 1.0.
- Points to `KNOWN-LIMITS.md`.

## 1.4.0 (2026-12-31)
- Set up: a venv for the dry run and for `uv`, the two repos side by side, note the time of the self-test.
- `kind` follows from the settings: a single try-out in the fixed setup is `fixed`.
- `wbc pack` also removes your login name where `ls -l` output in a transcript shows it as owner or group.
- `wbc pack` says more clearly why it refuses a `--kind`.
- A comment on a flag goes into `review_note.md`. `pack` writes the contract files. How to fill in the price. The limit of 12 checks a day.
- The bot now also answers when a submission passes.

## 1.3.0 (2026-12-30)
- Experiments can be sent in: baseline and changed runs in one submission, with `setups` in `meta.json`. Before, `wbc pack` refused every experiment.
- `follows_from` is a list of field and axis, and takes only what follows by necessity. The example is corrected.
- The check now also wants: an own baseline, 3 steps for the budget, the planned tasks, and the turn limit that the log shows.

## 1.2.0 (2026-12-30)
- Teams: a ready team harness in `agents/team/`, and `wbc pack` packs team runs. A log that shows a team can no longer be handed in as one agent.

## 1.1.0 (2026-12-30)
- The skill has a version. `wbc pack` writes it into `submission.json` as `skill_version`.
- Claude Code logs: `wbc pack` also removes the account's plan usage and paths under `/mnt` and `/media`.

## 1.0.0 (2026-12-30)
- First public version: 13 experiment design axes, one-factor experiments, teams with one shared budget, dry run, runs without a result must be explained.
