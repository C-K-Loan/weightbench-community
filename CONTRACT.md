# Submission contract v0.4 (in use since 2026-12-30)
What a submitted run must look like. The benchmark participation skill, the checker and the intake pipeline all follow this file. Benchmark: WeightBench, arXiv 2611.18553, code commit `8b6c71790a189a5f3482e10f3c270d0d74dd2723` only. BenchFlow's benchmark of the same name is out of scope and is rejected at intake.

Base: the trace schema proposed by a group contributor (`run.json` + `candidates.jsonl` + 4 rules). The proposal's fields keep their names. Column "From": **P** = from the proposal, **A** = added by us.
Words: required = must be present. Unknown = `null`. A field is never left out and never guessed.
A field name with ◆ is part of the run's **config** (section 2b): the settings that ablations filter and compare by.
Two lists, not to be mixed up: the **EXPERIMENT DESIGN AXES** (13, A to M, section 5) say how a run was set up and label every run. The **EVAL DESIGN AXES** say how a metric measures (target, grader, evidence, ...) and belong to the EVAL TAXONOMY; they label metrics, never runs, and are not part of this contract.

## 1. Tree and names
```
submissions/<hf_user>/<submission_id>/
├── submission.json            A  one per pull request
├── experiment.json            A  only when kind = experiment; written before the first counted run
└── runs/<run_id>/
    ├── run.json               P  run card                                you write it
    ├── candidates.jsonl       P  one line per version handed in          you write it
    ├── result.json               score, flags, tokens, time              from the benchmark, untouched
    ├── ledger.jsonl              hash-chained log the score comes from   from the benchmark, untouched
    ├── submission/               submission.json, and delta.npz if any   from the benchmark, untouched
    ├── transcript.jsonl          every step of the agent                 from the benchmark, only redaction allowed
    ├── audit.json                what the tracker found                  from the benchmark, untouched
    ├── egress.jsonl              every network connection                from the benchmark, untouched
    ├── candidates/<candidate_id>/   optional: earlier versions (same layout as submission/)
    ├── agents/<agent_id>.jsonl      teams only: one transcript per agent, and messages.jsonl. Not needed when transcript.jsonl holds them all, see below
    ├── record.json               optional: output of `weightbench-leaderboard export`
    └── review_note.md            optional: your comment on a flag (you never write review.json)
```
- `hf_user`: your Hugging Face user name, the account that opens the pull request.
- `submission_id`: `<YYYYMMDD>-<slug>`, slug = `[a-z0-9-]{3,40}`. Example `20270110-haiku-fixed`.
- `run_id`: exactly the benchmark's folder name, `<TASK>__<model>__s<seed>__r<sample>`. Example `TR05-DEAD-001__claude-haiku-5-5__s0__r62`. For `cmd` agents the benchmark's own name is kept: `<TASK>__cmd-<model>__...`, with `/` in the model id written as `_`. Start your agent from a neutral folder: `ledger.jsonl` stores its path and cannot be redacted, so a path under `/home/<name>/` is rejected.
- A run is known everywhere as `<hf_user>/<submission_id>/<run_id>`. It is never reused or overwritten.
- A team may keep one log for all its agents. Then the first line of `transcript.jsonl` lists the `roles`, every line has `agent_id` and `role`, each message between agents is a `message` event with `from`, `to` and `text`, and the last line has turns and tokens per role in `by_role`. `pack` reads teams of this form. The check compares `run.json` with the log, also the other way round: a log that shows a team cannot be handed in as one agent.
- Allowed files: only the names above. Allowed types: `.json`, `.jsonl`, `.md`, `.npz`. No other file, no links, no archives.
- Limits: one file at most 25 MB, one run folder at most 50 MB. One submission is one pull request: at most 2,000 files and 500 MB in total, in any number of commits. A complete run is at most 9 files, so 21 tasks x 3 repeats (63 runs) are at most 568 files with `submission.json`, and an experiment with its baseline (126 runs) at most 1,136. There is no limit per commit from our side. The Hub's advice of under 100 files is per commit, and `hf upload` splits a large folder into several commits by itself (section 9). `.npz`: plain numeric arrays only, no object arrays (no pickle), at most 200 MB unpacked.

## 2. run.json
| Field | From | Type | Required | Allowed values, example | Check |
|---|---|---|---|---|---|
| `schema_version` | A | string | yes | `"wbc-run/0.1"` | |
| `benchmark` | A | string | yes | `"weightbench-arxiv-2611.18553"` only | anything else is rejected |
| `run_id` | P | string | yes | see section 1 | = folder name = `result.json.run_id` |
| `task_id` | A | string | yes | one of the 42 task ids, `"TR05-DEAD-001"` | = `result.json.task` |
| `kind` | A | string | yes | `fixed`, `experiment`, `test` | recomputed from section 7 |
| `experiment` | A | string or null | if kind = experiment | name in `experiment.json` | |
| `formation` ◆ | P | string | yes | `single`, `two_agent`, or a slug for a named team design, e.g. `sewe` | `single` only with `n_agents` 1 |
| `n_agents` ◆ | P | integer | yes | 1 or more | = number of `agents[]` |
| `model` ◆ | P | string | yes | exact id as sent, `"claude-haiku-5-5"` | = `result.json.model` and the id seen in the transcript |
| `reasoning_effort` ◆ | P | string or null | yes | `null` (not set), `low`, `medium`, `high`, `xhigh`, or the provider's own word | |
| `provider` ◆ | A | string | yes | `anthropic`, `openai`, `google`, `local`, `other:<name>` | |
| `model_weights` | A | object or null | for `local` | `{"repo": "<hf repo>", "revision": "<sha>", "license": "apache-2.0"}` | |
| `harness` ◆ | A | object | yes | `{"name": "claude-code", "version": "2.1.358", "adapter": "claude"}`; adapter = `claude`, `codex`, `cmd` | |
| `wrapper_commit` ◆ | A | string or null | for `cmd` | commit of your own wrapper code, and its public URL | |
| `seed` | P | integer | yes | which repeat this is. Here: the benchmark's `--sample`, e.g. `62` | = `result.json.sample` |
| `subject_seed` ◆ | A | integer | yes | the benchmark's `--seed`, the network's seed. Fixed setup: `0` | = `result.json.seed` |
| `level` ◆ | A | integer or null | yes | `null` = task default | |
| `condition` ◆ | A | string | yes | `full`, `weights_behavior`, `behavior_only` | = `result.json.condition` |
| `start_checkpoint_sha256` | P | string | yes | SHA-256 over the sorted list of `<path> <sha256>` of the task's public artifact files | must equal the reference list for a ranked run |
| `exact_network` | A | boolean | yes | `false` when the start network is not the paper's (the 3 changed-book tasks) | |
| `numeric_stack` | A | string | yes | from the build marker, `"numpy==2.5.4 torch==2.15.0+cpu"` | |
| `code_commit` ◆ | P | string | yes | commit of the benchmark code, full 40 characters | must be the commit above; `git status` clean |
| `prompt_sha256` ◆ | A | string | yes | hash of the text of `TASK.md` (axis M: recorded for every run) | must equal the released prompt for `fixed` |
| `budget_turns` ◆ | A | integer | yes | `200` | |
| `turns_used` | A | integer or null | yes | all agents added up | |
| `budget_tokens` ◆ | P | integer or null | yes | `null` if no token limit was set | |
| `tokens_used` | P | object | yes | `{"input": 12, "cache_write": 12579, "cache_read": 119677, "output": 2969}`, all agents added up | = usage in `result.json` |
| `budget_wall_seconds` ◆ | A | integer | yes | the task's own limit | |
| `wall_seconds` | P | number | yes | `21.3` | = `result.json.wall_s` |
| `usd` | P | number or null | yes | cost at list price, all agents added up | |
| `price_table` | A | object or null | if `usd` is set | `{"date": "2026-12-28", "url": "..."}` | |
| `budget_scope` ◆ | A | string | yes | `team` (one limit for all agents) or `per_agent` | `per_agent` is never `experiment` |
| `config` ◆ | A | object | yes | the settings of section 2b | every key present |
| `config_sha256` | A | string | yes | hash of the full config (section 2b) | recomputed. Same hash = same cell |
| `fingerprints` | A | object | written by `pack` | SHA-256 of the harness code, its config, its added system prompt and the launch text, from the first line of the transcript. The hashes are `null` for a harness that logs none (Claude Code, Codex): those are known by their version | must equal the transcript; the config shown there must have its hash; the launch text must be the benchmark's |
| `system_sha256` | A | string | written by `pack` | the same system on every task: model, harness, budget, prompts, `fingerprints` and, when no config hash is known, effort and model settings. Words nobody can check (provider, wrapper commit) are left out | recomputed. One per submission |
| `agents` | A | array | yes | one entry per agent: `{"agent_id", "role", "model", "reasoning_effort", "turns_used", "tokens_used"}` | |
| `submitted_candidate_id` | P | string or null | yes | `"c001"`; `null` when nothing was handed in | exists in `candidates.jsonl` |
| `dev_sample_sha256` | P | string or null | yes | `null` here: these tasks give the agent no development score | |
| `status` | A | string | yes | `done`, `infra_failure` | |
| `stop_reason` | A | string | yes | `finished`, `turn_limit`, `time_limit`, `stalled`, `usage_limit`, `login_error`, `network_error`, `crash`, `other` | |
| `infra_note` | A | string or null | if `infra_failure` | what broke, one line | |
| `axes` | A | object | yes | the 13 EXPERIMENT DESIGN AXES: keys `A` to `M`, values from section 5 | every key present; recomputed where a config field decides it (F, G, M) |
| `completeness` | A | string | yes | `L0`, `L1`, `L2`, `L3` | recomputed |
| `files` | A | object | yes | `{"ledger.jsonl": {"sha256": "...", "bytes": 5267}, ...}` for every file in the folder except `run.json` | recomputed |
| `redacted` | A | boolean | yes | `true` if `transcript.jsonl` was changed | |
| `transcript_sha256_original` | A | string or null | if redacted | hash before redaction | = hash in `record.json` if present |
| `sandbox_selftest` | A | object | yes | `{"passed": true, "at": "2027-01-10T08:50:00Z"}` | `false` is rejected |
| `provenance` | A | object | yes | see below | |
| `submitter` | A | string | yes | = `hf_user` | = pull request author |
| `created_at` | A | string | yes | UTC, `"2027-01-10T09:31:07Z"` | |

`provenance`:
| Field | Type | Required | Allowed values |
|---|---|---|---|
| `share_allowed` | string | yes | `yes`, `unknown`. `no` is not submitted |
| `train_use` | string | yes | `allowed`, `not_allowed`, `unknown`. Default `unknown`. Shown and filtered as given; nobody upgrades it without a named check |
| `output_terms_url` | string or null | yes | the provider terms you read |
| `output_terms_checked_at` | string or null | yes | date |
| `tuned_on_benchmark` | boolean | yes | `true` if the model, prompt or harness was tuned on these tasks or on their traces |
| `selection_split` | string | yes | `none` here. Rule 4 of the proposal: which split chose a trace, so a model trained on it is tested on other data. All 42 tasks count as test data |
| `operator` | string | yes | `human`, `agent`, `agent_with_human_approval` |

## 2b. Config: track it, then filter and compare
The **full config** of a run = every ◆ field of section 2 + every key of `config`. Two runs with the same full config are repeats of one **cell**. `config_sha256` = SHA-256 of the full config as JSON with sorted keys. No other machinery: boards and ablation views only filter and compare these fields.
A setting the harness does not expose is the string `"not_settable"`. A setting you could not find out is `"unknown"`. Never a guess, never the provider's presumed default.
| Key in `config` | Type | Example, allowed values | Axis |
|---|---|---|---|
| `temperature` | number or string | `0.7`, `"not_settable"` (Claude Code), `"unknown"` | model settings |
| `top_p` | number or string | same | model settings |
| `sampling_seed` | integer or string | `"not_settable"` where the provider has none | model settings |
| `max_output_tokens` | integer or string | `"harness_default"`, a number | model settings |
| `system_prompt_sha256` | string | hash of the system prompt as sent; `"harness_default"` if the harness's own, unchanged | M |
| `role_prompts_sha256` | object or null | `{"builder": "...", "reviewer": "..."}`, the hash of the text that only this role gets; `null` for one agent | M, G |
| `prompt_additions` | string | `none`, `reworded`, `hints`, `examples` | M (E follows: `hints` gives `hint`, `examples` gives `data`) |
| `tools` | array of strings | sorted tool names the agent could call, `["Bash", "Edit", "Read", "Write"]` | D |
| `tools_changed` | string | `none`, or what was added or removed | D |
| `harness_variant` | string | `stock`, or a slug for a changed setting (compaction off, other permission mode) | D |
| `team_topology` | string | `single`, `parallel`, `roles`, `hierarchy`, `relay`, `peer` (two agents are `roles` or `peer` with `n_agents` 2) | G |
| `team_messaging` | string | `none`, `shared_files`, `direct`, `via_lead` | G |
| `feedback_limit` | object | `{"n_forward": 0, "n_probe": 0}` the limit that applied (task default unless axis C) | C |
| `parallel_runs` | integer | how many runs were going at once on the machine, at most 3 | run conditions |
Not part of the config, so allowed to differ inside one cell: `seed` (the repeat), times, `tokens_used`, `usd`, `wall_seconds`, `files`, `created_at`.
A config key that is new (a setting nobody recorded before) goes into `config.extra` as `{"name": value}`; it is compared like any other key, and runs without it count as `"unknown"` there.

## 3. candidates.jsonl
One JSON object per line, one line per version the agent handed in, kept or not. A run with the stock harness has one line (the harness keeps only the last version). Nothing handed in = empty file.
| Field | From | Type | Required | Notes |
|---|---|---|---|---|
| `run_id` | P | string | yes | |
| `candidate_id` | P | string | yes | `c001`, `c002`, ... in order |
| `parent_candidate_id` | P | string or null | yes | the version it was built from |
| `agent_id` | P | string | yes | `main` for one agent |
| `step` | P | integer | yes | turn number when it was handed in |
| `checkpoint_sha256` | P | string | yes | SHA-256 of `delta.npz`, or of `submission.json` for an answer |
| `hp_over` | P | object or null | yes | settings that rebuild it, if any |
| `script_path` | P | string or null | yes | path inside the transcript's work folder. Kept as text. Intake never runs it |
| `dev_composite` | P | number or null | yes | `null` here: no development score exists |
| `dev_components` | P | object or null | yes | `null` here |
| `tokens_cumulative` | P | integer | yes | all agents, up to this point |
| `seconds_cumulative` | P | number | yes | |
| `accepted` | P | boolean | yes | the harness took it as a valid hand-in |
| `kind` | A | string | yes | `delta_w`, `report`, `refusal` |
| `feedback_used` | A | object | yes | `{"n_forward": 0, "n_probe": 0}` up to this point |
| `file` | A | string or null | yes | `candidates/c001/` if the version is included, `submission/` for the final one |

The proposal's 4 rules, as they apply here: 1 the final test is scored once, after the run, by the benchmark, never during it. 2 same development sample for all runs: not applicable, recorded as `null`. 3 every candidate is kept. 4 see `selection_split`.

## 4. submission.json and experiment.json
`submission.json`: `schema_version` (`"wbc-submission/0.1"`), `submission_id`, `submitter`, `kind`, `experiment` (or null), `model`, `harness`, `runs_planned` (integer, fixed before the first run), `runs_started` (integer, the runs with a result), `runs` (list of run ids, every started run that has a result), `unfinished_runs` (optional: `run_id` and `reason` of every started run without a `result.json`; `pack` fills it from `infra_runs` and stops when one is not explained; shown to the reviewer, never counted), `attestation` (object, all `true`: `all_started_runs_included`, `evidence_unchanged`, `no_private_data`, `may_share`, `did_not_see_answers`), `contact` (optional, a public handle, never an email), `display_name` and `affiliation` (optional, shown as credit), `checks` (output of section 8: tool version, time, result per check). `skill_version` is optional: `wbc pack` writes the version of `skill/SKILL.md` that was used.

`experiment.json`: `experiment`, `question`, `axis_changed` (one letter out of B, C, D, F, G, M, or `model_settings` for temperature, sampling and output limits), `field_changed` (exactly one config field name, e.g. `config.team_topology`, `budget_turns`, `config.temperature`), `values` (2 or more values of that field), `held_fixed` (the other 12 letters, minus any letter that `follows_from` moves), `follows_from` (config fields that must change with it, each with its axis letter, or empty. Example: hints on M move E to `hint`; a team on G with role prompts moves M to `role prompts`. Written as `{"field": "n_agents", "axis": "G"}`. Accepted: on C `condition` and `config.feedback_limit`; on D `config.tools`, `config.tools_changed`, `config.harness_variant`; on G `n_agents`, `formation`, `config.team_messaging`, `config.role_prompts_sha256` (G or M); on M the prompt hashes and `config.prompt_additions` (M or E)), `tasks`, `runs_per_task_and_value` (3 or more), `main_number`, `wrong_if`, `planned_at` (must be before the first run's start), `notes` (dated additions only).

## 5. The 13 EXPERIMENT DESIGN AXES
Every run has one value per axis, in `axes`. Letters, names, questions and value words are the group's list (page "Experiment design axes"), unchanged. Values are written as on that list, e.g. `"k runs"`, `"paper prompt"`. K and F may hold a list. Numbers (how many turns, how many agents) are not repeated here; they are the config fields.
| Axis | Question | Values on the list | Fixed setup | Allowed in an experiment | Other values |
|---|---|---|---|---|---|
| A Target | What is done to the weights? | `scratch`, `partial`, `repair`, `edit`, `read` | set by the task | none (choose tasks instead) | |
| B Author | Who decides the weights, and how? | `llm`, `search`, `method`, `human` | `llm` | `method` (fixed recipe, no llm, a control) | `search`: not possible here, no score is shown. `human`: `test` |
| C Feedback | How often may it run the network? | `none`, `k runs`, `unlimited` | `k runs`: the task's own metered limit, sees outputs, never a score; `condition` `full` | a lower limit, `none`, `condition` `weights_behavior` or `behavior_only` | `unlimited`: `test` |
| D Tools | What can it use? | `none`, `sandbox`, `full` | `sandbox` (code, no network), stock tools, `harness_variant: stock` | a tool added or removed, a harness variant, `none`. A whole other harness is a system, see section 7 | `full` (network): **rejected**, the sandbox rule |
| E Knowledge | What help is in the prompt? | `spec`, `hint`, `data` | `spec` | never declared alone. It follows M: `hints` gives `hint`, `examples` gives `data` | |
| F Budget | What stops it? | `turns`, `tokens`, `time`, `cost`, `passes`, `none` | `["turns", "time"]`: 200 turns and the task's time limit | another number of turns, 3 or more steps | `none`: `test` |
| G Team | One agent or several? | `single`, `parallel`, `roles`, `hierarchy`, `relay`, `peer` | `single` | any team value, with `budget_scope: team` | budget per agent: `test` |
| H Training | Is gradient fitting allowed? | `forbidden`, `allowed`, `is the method` | `forbidden`, checked by code (the tracker) | none | anything else: **rejected** |
| I Test | Is it separate from the feedback? | `hidden`, `public`, `reused`, `same` | `hidden` | none | anything else: **rejected** |
| J Repeats | How sure is the number? | `none`, `SE`, `CI`, `test` | `CI`, from 3 planned runs per cell. 1 or 2 runs are accepted and give `none` | more runs | |
| K Released | What can others check? | `code`, `weights`, `logs`, `scores`, `none` | `["code", "weights", "logs", "scores"]` = level L3 | less (then partial, section 6) | |
| L Start | What does it begin from? | `zero`, `pretrained`, `damaged`, `finished build` | set by the task, with `start_checkpoint_sha256` | none | `finished build` (start from an earlier result): `test` |
| M Prompt | What is the agent told? | `paper prompt`, `task text`, `system prompt`, `hints`, `examples`, `role prompts`, or `none` | `paper prompt`: the released prompt, word for word | `task text` (reworded), `system prompt` (your own), `hints`, `examples`, `role prompts` (teams: only this part differs) | |
The prompt hash is recorded for every run: `prompt_sha256`, `config.system_prompt_sha256`, `config.role_prompts_sha256`.

## 6. Completeness levels
| Level | In the folder | What we can do | Where it shows |
|---|---|---|---|
| L0 Reported | `run.json` with a claimed score, nothing else | nothing can be checked | list "reported, not checked". No rank, no metrics |
| L1 Consistent | L0 + `result.json` + `ledger.jsonl` | hash chain and score formula recomputed; cost | list "partial". No rank |
| L2 Rebuildable | L1 + `submission/` | we rebuild the network and score it ourselves; rebuilt-model metrics (outcome, damage, robustness, sibling dataset, transfer rate) | list "partial", score marked "confirmed". No rank: the rules cannot be checked without the trace |
| L3 Complete | L2 + `transcript.jsonl` + `audit.json` + `egress.jsonl` + `candidates.jsonl` | everything: all file metrics, audit, AI-judge metrics | ranked, if section 7 says `fixed` and the checks pass |
The level is computed from the files. A missing or failing file lowers it; it never rejects the run by itself. Two cases are complete without a file:
- Nothing handed in: no `submission/` folder, `result.json.valid` is false, the transcript is there. It is a real 0 and counts.
- A `cmd` agent that uses only a local model: the benchmark writes no `egress.jsonl`.

## 7. Guardrails: fixed setup, labelled experiment, or rejected
The **system** is what a board row ranks: model + reasoning effort + harness name and version. Changing the system is not a deviation.
| What differs from the fixed setup | Result |
|---|---|
| Model, reasoning effort (declared) | `fixed`. Own row per system |
| Harness or its version, one agent, released prompt, built-in adapter or a `cmd` wrapper with public `wrapper_commit` | `fixed`. Own row per system. Only Claude Code 2.1.358 rows carry the mark "paper setup" |
| Sampling settings (temperature, top_p, sampling seed, output limit) of a `cmd` agent, recorded | `fixed`. They are part of the system: a custom agent has to choose them. Comparing two values of one is an `experiment` |
| Same model in two harnesses, to compare the harnesses | `experiment`, the harness is the changed thing, both sides through the same sandbox |
| Fewer tasks than 21 | `fixed`. The main board needs the 18 tasks with the paper's networks; with fewer the row is shown apart, without a rank |
| 1 or 2 repeats instead of 3 | `fixed`. Shown hatched, without a rank. With 1 repeat there is no interval |
| Other sample numbers | `fixed` |
| `exact_network: false` | `fixed`, left out of every mean that is compared with the paper |
| `tuned_on_benchmark: true` | `fixed` or `experiment`, shown in its own list, never in the main ranking |
| Exactly one config field changed (`field_changed`), on one of the axes B, C, D, F, G, M or the model settings, with `experiment.json` dated before the first run and its own baseline runs (same tasks, same number of repeats, every other config field equal) | `experiment`. Shown next to its own baseline only, as a one-factor ablation |
| The declared `field_changed` does not match the recorded configs: another field differs too, or the declared one does not differ | `test`, and the view names every field that differs. Not called an ablation |
| A field that follows by necessity from the declared one (a team needs `n_agents`, `formation`, `role_prompts_sha256`, `team_messaging`; hints in the prompt move axis E) | allowed: listed in `experiment.json` as `follows_from`, shown in the view |
| A compared field is `"unknown"` on either side | `test` for that comparison: an unknown is not "equal" |
| Team (G) with one limit for the whole team: turns and wall time added up over all agents | `experiment` |
| Team with a limit per agent, or a team that used more than the single agent's limit | `test` |
| Two or more axes changed, no own baseline, no `experiment.json`, or a plan dated after the first run | `test` |
| Other `--level` or `--seed` | `test`, marked "other network" |
| Another benchmark commit | `test`, grouped by commit, until that commit is registered as a new board version |
| Benchmark code, prompt file, sandbox, tracker or scoring changed (`git status` not clean) | **rejected** |
| Training or fitting on the task (H), or the test visible to the agent (I) | **rejected** |
| Sandbox off, or self-test failed or missing | **rejected** |
| `weightbench-verify` fails (broken ledger chain, score does not follow from the ledger) | **rejected** as a result. Reported |
| Evidence files changed (anything but the declared redaction of `transcript.jsonl`) | **rejected** |
| Runs left out (`runs_started` > runs in the folder), or picked after seeing scores | **rejected** until all are there |
| A secret, key, email, private path or private text is found | **rejected**; pull request closed and its ref deleted; fix and send again |
| A file that is not allowed, pickle or object arrays, over the size limits of section 1 | **rejected** |
| A run of BenchFlow's WeightBench, or any other benchmark | **rejected**, with a pointer to that benchmark's own channel |
| Flagged run (`quarantined: true`) | kept, counts 0 until someone who did not run it reviews it |
| `infra_failure` | kept and not counted, but only when the evidence shows no model output and no command. A run that worked and then broke is scored and counted as it is |
`test` runs are stored and viewable, never ranked and never used in a claim.

## 8. Local checks that must pass before a pull request
1. `python -m weightbench.harness.sandbox selftest`: every line PASS (before the runs).
2. `git status --short` in the benchmark folder prints nothing; `git rev-parse HEAD` is the commit above.
3. `weightbench-verify runs/<run_id>` ends with `RESULT: PASS` for every run, again after redaction.
4. Every run that was started is in the folder, also zeros, flagged runs and infra failures.
5. `run.json`, `candidates.jsonl`, `submission.json` (and `experiment.json`) follow sections 2 to 4; every cross-check in column "Check" holds; `files` and `config_sha256` match.
5b. For an experiment: across its runs the configs differ in exactly `field_changed` (plus `follows_from`), and all sides cover the planned tasks with the same number of repeats. Fields that belong to the task (limits, prompt) are compared within a task. One value is the fixed setup, the baseline; its runs have kind `experiment` too. A `sampling_seed` equal to the run's sample number is not a difference.
6. The secret and private-data search prints nothing that is real (keys, tokens, emails, home paths), over every file.
7. Only allowed file names and types; size limits hold; `.npz` loads with pickle off.
8. The human said yes to publishing, separately from the yes to running.
`python -m wbc check` does 1 to 7 for you. Intake repeats all of them and its result is the one that counts.

Intake also scores every `submission/` again, and runs the benchmark's own audit again on `transcript.jsonl`, `ledger.jsonl` and `egress.jsonl` (check `audit_recomputed`). It only adds: a quarantining flag that the logs show and the submitted result does not is added to the run, and the run counts 0 like any flagged run. Submitted flags always stay. Not computed again: `trace_tampered`, `unguarded_cpu` and `cpu_tree_unreported` (the tracker's trace files and the sandbox's CPU report are not in the folder) and `repo_path` (your folder is not known to us). Redaction of `transcript.jsonl` can hide code from this check. Where it cannot be done (no transcript, unknown log format, file too large, time limit, error), the check `audit_not_recomputed` names the run and the reason as a flag in the pull request comment. It quarantines nothing and changes no score.

## 8b. What the numbers mean
- **Fingerprints are the contributor's word.** They show that a run claims published code and settings, exactly. Only running it again shows that this code made the run.
- **Score:** plain mean over tasks. The paper takes the mean of its task groups and leaves `cmd` agents out, so its numbers differ.
- **Rank:** approved, `fixed`, L3, all 18 main tasks, 3 runs each, not tuned on the benchmark, harness registered or built in. Submissions of one author with the same `system_sha256` are put together, and a run counts once: a transcript, or the same system, task and sample number, that is already in the dataset is refused. Claude Code is known by the version in its log; its effort is only declared, and two rows of one author that differ there are marked. Every rank needs a maintainer's approval. Rank = 1 + the number of systems that are clearly better (95%, task by task, not less than the luck of repeated runs), so equal ranks are normal.
- **Interval:** draws tasks, then runs within a task. With one run per task there is none, and none for rows put together from several submissions.
- **Flagged runs count 0.** There is no review path yet, so they stay at 0; the raw score is in the dataset.
- **Baseline for a later team test:** accepted `fixed` runs may serve, if the plan is dated before the first team run and nothing differs except `field_changed` and `follows_from`.

## 9. The pull request
- Target: the intake dataset `CKL/weightbench-inbox` (public), as a pull request, never a push to main.
- One submission = one pull request. It contains exactly one `submissions/<hf_user>/<submission_id>/` folder and nothing outside it.
- Commits: as many as needed. The first commit opens the pull request (`hf upload ... --create-pr`; the flag is in the CLI's help, not tried by us). Every further commit goes to the same pull request with `--revision refs/pr/<N>`. `hf upload` splits a large folder into several commits by itself; if you commit by hand, keep each commit under 100 files, for example one commit per task. Never open a second pull request for the same `submission_id`.
- Intake starts when every run listed in `submission.json.runs` is in the pull request. Until then it only answers "incomplete, waiting".
- What happens next, without anyone: all hard checks pass, and the submission appears on the board at once as a gray "pending approval" entry (user name, model id, our score, number of runs, flags; no traces, no free text). It has no rank and is in no mean.
- A maintainer approves: the entry becomes normal and the run folders are published. A maintainer rejects: the entry is removed and the pull request says why. An entry never turns normal by itself.
- At most 3 open pull requests per contributor.
- Title: `[wb-arxiv] <hf_user>/<submission_id>: <N> runs, <model>, <fixed | experiment:<name> | test>`
- Description: the checklist of section 8 with each line ticked, and the `runs_planned` / `runs_started` numbers.
- After opening: evidence is never changed to make a check pass. Missing pieces are added to the same pull request as a further commit.

## Open points (decided here, the maintainer may overrule)
- `seed` keeps the proposal's meaning (which repeat) and so differs from `result.json.seed`; the checker compares both.
- A harness other than Claude Code is a system, not an axis-D experiment (section 7, rows 2 and 3). This is open decision 5 on the plan page.
- Axis E is never declared alone; it follows axis M (section 5).
