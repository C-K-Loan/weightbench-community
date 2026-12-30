# Changes of the skill

Numbers: the first changes when old submissions no longer pass, the second when a step or a rule is new or different, the third for wording. Every change of `SKILL.md` needs a new number here and in `versions.json`; a test checks it.

## 1.2.0 (2026-12-30)
- Teams: a ready team harness in `agents/team/`, and `wbc pack` packs team runs. A log that shows a team can no longer be handed in as one agent.

## 1.1.0 (2026-12-30)
- The skill has a version. `wbc pack` writes it into `submission.json` as `skill_version`.
- Claude Code logs: `wbc pack` also removes the account's plan usage and paths under `/mnt` and `/media`.

## 1.0.0 (2026-12-30)
- First public version: 13 experiment design axes, one-factor experiments, teams with one shared budget, dry run, runs without a result must be explained.
