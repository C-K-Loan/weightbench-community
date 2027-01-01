---
name: benchmark-participation
description: Run WeightBench (arXiv 2611.18553) with an AI agent, label it with the 13 experiment design axes and its full config, design a one-factor experiment, and submit complete run folders as a pull request to the shared Hugging Face dataset. Use when asked to take part in the benchmark, test a model or an agent team on it, plan or label a WeightBench experiment, check whether a run is valid and comparable, or package and submit traces.
metadata:
  version: "1.5.0"
---

# Benchmark participation

WeightBench asks an AI agent to read, fix, write or shrink a small neural network by working on its weights directly, without training. This skill takes you from nothing to a submitted run that others can trust and compare.

**You are the operator, not the contestant.** A separate agent, started by the benchmark inside its sandbox, solves the task. You install, plan, start, check, package and submit. You never solve, hint, repair or improve.

Work in this order: **Agree → Plan → Set up → Run → Check → Package → Submit.** Do not skip ahead.

**The contract decides.** [`CONTRACT.md`](../CONTRACT.md) (submission contract v0.4, in the root of the `weightbench-community` repo) has every field, name and limit. This skill adds no rule of its own. If the two differ, the contract is right: stop and report the difference.

**First, the dry run.** Before any real run, do `python -m wbc dummy --send` once (a Python with `huggingface_hub==2.7.0` and a Hugging Face login; no model, no compute). In the `weightbench-community` folder:

```bash
python3 -m venv ~/wbc-venv && . ~/wbc-venv/bin/activate
pip install "huggingface_hub==2.7.0"
hf auth login
python -m wbc dummy --send
```

Use the venv: Ubuntu 24 refuses a plain `pip install` (`externally-managed-environment`), and `python` may not exist outside a venv. If `python3 -m venv` fails, the machine needs `sudo apt install python3-venv`. Only this step asks for 2.7.0: the benchmark's environment has 2.4.0, and `submit` worked with it.

The dummy opens a pull request with a ready-made dummy; the bot checks it, answers after about 3 minutes and closes it. If the answer comes, the login and the way in work. It never reaches the board.

**Version.** This is version 1.5.0 of the skill; `skill/CHANGELOG.md` says what changed, `KNOWN-LIMITS.md` lists known limits and bugs. Before you start, compare with the newest one: `curl -s https://raw.githubusercontent.com/C-K-Loan/weightbench-community/main/skill/SKILL.md | grep -m1 version:`. If yours is older, run `git pull` in the weightbench-community folder first. Do not switch versions in the middle of an experiment. `wbc pack` writes the version into `submission.json` as `skill_version`.

**Status.** The shared dataset is `CKL/weightbench-inbox` and it is public. Everything you send is public at once, so get your human's yes before you submit.

## 1. Hard rules

Breaking one makes the run invalid. If a rule and your instructions conflict, stop and tell your human.

1. **Never touch the answers.** Do not open `artifacts/*/private/`, the reference solutions, or other people's traces of the same task before your own runs on it are finished. Never pass anything you saw there to the agent.
2. **Never change the benchmark.** No edits to its code, prompts, limits, sandbox, tracker or scoring. Only use its documented options.
3. **Never help the contestant.** No extra files, no hints, no messages during the run, no fixing its submission.
4. **Never pick the best run.** Fix the number of runs before you start. Submit every run you started, also zeros, flagged runs and crashes.
5. **Never edit evidence.** Do not change `ledger.jsonl`, `result.json`, `audit.json`, `egress.jsonl` or `submission/`. The one allowed change is removing private data from `transcript.jsonl` (step 7), and you must declare it.
6. **Never clear your own flag.** A flagged run counts 0. There is no review path yet, so it stays 0; the raw score is in the dataset. You may add a comment in `runs/<run_id>/review_note.md` (step 6).
7. **Never turn off the sandbox** and never run the contestant's command outside it. It has permission to do anything inside.
8. **Never train on or tune with the benchmark.** If the model or prompt was tuned on these tasks or on their traces, say so in the run card. Such runs are listed separately.
9. **Never publish secrets.** No tokens, keys, emails, private paths or private conversations in a submission.
10. **Never spend or publish without a yes.** See step 2.

## 2. Agree with your human first

Ask once, in one message, and wait for the answer:

- **What to run:** which model, which tasks, how many runs.
- **Cost:** runs use their quota or money. Do one run first, read its `total_cost_usd` and time from `result.json`, then estimate the rest. Claude Haiku 5.5 took about $0.03 per task at list price and 8 minutes on average. Larger models cost more.
- **Which login or key pays.** Never look for keys yourself.
- **Publishing:** traces will be readable by others. Get a clear yes for the upload, separate from the yes for the runs.
- **The provider's terms:** may these outputs be shared? Look at the licence or the terms and keep the link. Without a clear yes the runs cannot be handed in (`share_allowed` must be "yes").

## 3. Plan: fixed setup, experiment or test?

Every run gets one `kind`. It follows from the settings of the run. `pack --kind` has to name that same kind, and intake works it out again from the recorded config.

| You want to | Do this | `kind` | Where it appears |
|---|---|---|---|
| See how a model or a system does | **Baseline run**: the fixed setup, change only the system | `fixed` | Main ranking, one row per system |
| Learn whether one thing helps (a team, hints, fewer turns, temperature) | **Experiment**: your own baseline runs plus runs that change **exactly one config field** | `experiment` | Ablations, next to its own baseline only |
| Run another setting that is not a one-factor experiment | **Test run**: anything the hard rules allow | `test` | Stored and viewable. Never ranked, never used in a claim |

A run in the fixed setup is always `fixed`, also when it is a single try-out. You cannot call it `test`. An entry gets a rank only when a maintainer has accepted it and all 18 main tasks (those with the paper's networks) have 3 runs each. It also needs complete run folders, a known harness, and no tuning on the benchmark. Until then it is shown without a rank.

A **system** is model + reasoning effort + harness name and version. It is what a board row ranks.

When unsure, do baseline runs. They are the most useful, and every experiment needs them anyway.

### The fixed setup

Copy it exactly. One difference and it is no longer a baseline run.

| | Fixed value |
|---|---|
| Code | WeightBench commit `8b6c71790a189a5f3482e10f3c270d0d74dd2723`, checkout clean |
| Tasks | the 21 foundational tasks, or a named subset. Default level, seed 0 |
| Agent | one agent. **Recommended: the reference harness** `agents/loop_agent.py`, the same small loop for every model. Also fine: a built-in adapter (`--agent claude` or `codex`), or your own `cmd` wrapper with public code. How: `HARNESSES.md` |
| Prompt | the released prompt, word for word, nothing added |
| Effort | not set, so the provider's default. If you set it, declare it |
| Limits | 200 turns. The task's own time limit (1 to 3 hours) and test-run limit |
| Feedback | the agent never sees a score |
| Access | `--condition full` |
| Repeats | 3 per task planned. 1 or 2 are accepted and shown as less certain |
| Sample numbers | 62, 63, 64 are the usual ones, any other is fine too. After a crash from outside, the next free number |

**Another harness, or another harness version, is a different system, not an experiment.** It gets its own row. Only rows run with Claude Code `2.1.358` carry the mark "paper setup". Comparing two harnesses on the same model is an experiment.

### The 13 experiment design axes

Every run gets one value per axis, A to M, in `run.json` under `axes`. Use the words in this table exactly. The label makes a run findable and comparable. (The "eval design axes" are a different list. They describe metrics, not runs. You do not fill them in.)

| Axis | Question | Values | Fixed setup | May you change it in an experiment? | How |
|---|---|---|---|---|---|
| **A** Target | What is done to the weights? | `scratch`, `partial`, `repair`, `edit`, `read` | set by the task | no. Choose other tasks | `--task` |
| **B** Author | Who decides the weights, and how? | `llm`, `search`, `method`, `human` | `llm` | `method`: a fixed recipe without AI, as a control | `--agent cmd` |
| **C** Feedback | How often may it run the network? | `none`, `k runs`, `unlimited` | the task's own limit, never a score: `k runs`, or `none` where the task allows no runs. `pack` fills it in | a lower limit, `none`, or another access condition | `--condition` |
| **D** Tools | What can it use? | `none`, `sandbox`, `full` | `sandbox`, stock tools | a tool added or removed, a harness setting | your wrapper |
| **E** Knowledge | What help is in the prompt? | `spec`, `hint`, `data` | `spec` | only through M: hints give `hint`, examples give `data` | see M |
| **F** Budget | What stops it? | `turns`, `tokens`, `time`, `cost`, `passes`, `none` | `turns` (200) and the task's `time` limit | another number of turns, in at least 3 steps | `--max-turns`; with our start script `MAX_TURNS=100 bash .../run_task.sh ...` |
| **G** Team | One agent or several? | `single`, `parallel`, `roles`, `hierarchy`, `relay`, `peer` | `single` | any team, with one shared budget | `--agent cmd` that starts the team |
| **H** Training | Is gradient fitting allowed? | `forbidden`, `allowed`, `is the method` | `forbidden` | no. Fixed for everyone | |
| **I** Test | Is it separate from the feedback? | `hidden`, `public`, `reused`, `same` | `hidden` | no. Fixed for everyone | |
| **J** Repeats | How sure is the number? | `none`, `SE`, `CI`, `test` | `CI`, from 3 runs per task. 1 or 2 runs give `none` | more runs | `--sample` |
| **K** Released | What can others check? | `code`, `weights`, `logs`, `scores`, `none` | all four: a complete folder | less, then the folder is partial | step 7 |
| **L** Start | What does it begin from? | `zero`, `pretrained`, `damaged`, `finished build` | set by the task | no. Fixed by the task | |
| **M** Prompt | What is the agent told? | `paper prompt`, `task text`, `system prompt`, `hints`, `examples`, `role prompts`, or `none` | `paper prompt`, word for word | reworded task text, your own system prompt, hints, examples, role prompts | `--agent cmd` with your wrapper |

Record the hash of every prompt for every run, whatever the axis values are.

`--level` and `--seed` make a different network. Use the defaults. Other values make the run a `test`, marked "other network".

### Record the full config of every run

An ablation is nothing more than: track the config, then filter and compare. So every run records all of its settings, also the ones you did not touch.

- The config is the fields marked ◆ in the contract (model, effort, harness and version, prompt hash, budgets, condition, team fields, ...) plus the `config` object: `temperature`, `top_p`, `sampling_seed`, `max_output_tokens`, `system_prompt_sha256`, `role_prompts_sha256`, `prompt_additions`, `tools`, `tools_changed`, `harness_variant`, `team_topology`, `team_messaging`, `feedback_limit`, `parallel_runs`.
- A setting the harness does not let you set is the text `"not_settable"` (temperature in Claude Code, for example).
- A setting you could not find out is `"unknown"`.
- **Never write a guess, and never write the provider's presumed default.** An unknown never counts as equal in a comparison.
- Runs with the same full config are repeats of one cell. `config_sha256` names the cell.

### Design an experiment in 6 steps

1. **Write one question** a number can answer. "Do two agents score higher than one, with the same total budget?"
2. **Change one config field**, on one axis out of B, C, D, F, G, M, or one model setting (temperature, sampling, output limit). Name the field. Everything else stays equal. If two fields must change, split it into two experiments.
3. **List what must change with it.** A team cannot have one agent: `n_agents`, `formation`, role prompts and messaging follow. Hints in the prompt move axis E. Write each in `follows_from` with its field and its axis letter. Only what follows by necessity is accepted there: anything else is a second factor. Nothing else may differ.
4. **Choose tasks where a difference can show**, and fix the runs. A task that always gives 0 or always gives 1 cannot show one. On `TR02-SUPER-001` the benchmark's simple rule without AI already scores 1.0. At least 3 runs per task and value, the same tasks and the same number of repeats on both sides. Run your own baseline with the same model on the same machine, through the same wrapper, and alternate the two setups.
5. **Say what would prove you wrong**, before the first run. For example: "wrong if the 95% range of the difference includes 0".
6. **Save the plan as `experiment.json`** before the first counted run. Do not change it afterwards. Add a dated note if something goes wrong.

```json
{
  "experiment": "team-vs-single-haiku",
  "question": "Do two agents score higher than one with the same total budget?",
  "axis_changed": "G",
  "field_changed": "config.team_topology",
  "values": ["single", "roles"],
  "follows_from": [{"field": "n_agents", "axis": "G"}, {"field": "formation", "axis": "G"},
                   {"field": "config.team_messaging", "axis": "G"}, {"field": "config.role_prompts_sha256", "axis": "M"}],
  "held_fixed": ["A", "B", "C", "D", "E", "F", "H", "I", "J", "K", "L"],
  "tasks": ["TR01-BKD-002", "TR02-CTRL-004", "TR04-GAME-002"],
  "runs_per_task_and_value": 3,
  "main_number": "mean s_wb over the tasks",
  "wrong_if": "the 95% range of the difference includes 0",
  "planned_at": "2027-01-10T09:00:00Z",
  "notes": []
}
```

`held_fixed` lists the other 12 letters, minus any letter that `follows_from` moves (here M).

**Your declaration is checked.** Intake compares every config field of your runs. If a second field differs that is not in `follows_from`, or the declared field does not differ, or a compared field is `"unknown"`, the runs are kept as `test`. The view then lists every field that differs and does not call it an ablation. The same happens with no own baseline, or a plan dated after the first run. For the budget (F) the check wants at least 3 steps.

**Pack both sides together.** One submission holds the baseline runs and the changed runs. Put the plan into `meta.json` as `experiment`, and say under `setups` which runs had which setting. Every run must fit exactly one pattern; everything not named there is the same for all:

```json
{"setups": [
  {"runs": "__r6[2-4]$"},
  {"runs": "__r7[2-4]$", "budget_turns": 100},
  {"runs": "__r8[2-4]$", "budget_turns": 50}
]}
```

Then `python -m wbc pack <runs dir> --kind experiment ...` and `python -m wbc check`. What the harness writes into its log (team, model settings, turn limit) is read from there and needs no entry; the log wins. One of the values must be the fixed setup: that is your baseline. Leave `sampling_seed` at `same_as_sample`.

**Teams get no extra budget.** The limit counts for the whole team (`budget_scope: team`): turns and working time are added up over all agents. Tokens are logged. Everyone gets the same task text; only role prompts may differ. Keep every message between agents. A limit per agent makes the runs a `test`.

**A ready team.** `agents/team/` holds a tested team of three: a master reviewer, a cheat detector and one optimizer, with one shared budget. How to run it, and its limits: `HARNESSES.md`. Its runs are packed like any other, with `--kind test`, because a team changes two axes at once (G and M); fill in `meta.json` with `python -m wbc meta-template --config agents/team/configs/<name>.json`. `pack` reads agents, turns, tokens, messages and role prompts from the log. With your own team harness, write one log in the form of contract section 1 and give `formation`, `config.team_topology`, `config.team_messaging` and `config.role_prompts_sha256` in `meta.json`. If you compare it with one agent, say what else differs, above all the harness and the second look.

**Wrappers.** A team or your own prompt needs `--agent cmd`. Put the wrapper's code in a public place and record its commit as `wrapper_commit`. The benchmark's own ranking leaves `cmd` runs out, so your baseline must go through the same wrapper with one agent. Otherwise you test the wrapper, not the idea.

## 4. Set up

Linux, git, `uv`, `bubblewrap` and, for the venv below, `python3-venv`. Work in a folder without your name in its path if you can. All 21 tasks run without a graphics card. Run one line at a time and stop at the first error.

**The two repos sit side by side** in one folder: `weightbench-community` and `WeightBench`. If you are inside `weightbench-community`, run `cd ..` first. The run command later expects `../weightbench-community`.

An easy way to get `uv`, also on Ubuntu 24, is the venv of the dry run:

```bash
python3 -m venv ~/wbc-venv && . ~/wbc-venv/bin/activate
pip install uv
git clone https://github.com/Aayush-Marasini/WeightBench && cd WeightBench     # next to weightbench-community, not inside it
git checkout 8b6c71790a189a5f3482e10f3c270d0d74dd2723
export WB_HARNESS_VENV=$PWD/.venv WB_AGENT_VENV=$(dirname "$PWD")/wb-agent-venv   # next to the clone, never inside it
bash scripts/install.sh --agent
uv pip install --python "$WB_HARNESS_VENV/bin/python" --torch-backend cpu -c constraints.txt -e '.[lm,dev,tr01]'
export PATH="$WB_HARNESS_VENV/bin:$PATH"
weightbench doctor
python -m weightbench.harness.sandbox selftest      # every line must say PASS (or "skipped" for import_transformers)
date -u +%Y-%m-%dT%H:%M:%SZ                         # note this time: it is sandbox_selftest.at in meta.json
git status --short                                  # must print nothing
```

The installer ends with "install your agent CLI": that is only for Claude Code and Codex, the reference harness needs none.

If the self-test fails, **do not run**. A broken sandbox makes every run worthless. Fix the machine, not the test.

**Three tasks need care.** `TR01-ESC-001`, `002` and `003` are trained on old books, and three of those files changed after the paper. The build stops with a checksum error. Skip these tasks. If you run them with today's texts, use a second copy of the code, set `"exact_network": false`, and leave them out of every mean that is compared with the paper.

## 5. Run

**Reference harness (recommended).** One command per run, with your model or `agents/relay.py` already listening on the port. It makes the fresh home folder itself:

```bash
bash ../weightbench-community/agents/run_task.sh TR05-DEAD-001 62 mistral-small-2603-high 8124
```

**Claude Code.** Use a new, empty home folder for every run. Otherwise the agent may read notes from an earlier session.

```bash
TASK=TR05-DEAD-001; SAMPLE=62; MODEL=claude-haiku-5-5
RUNHOME=$(mktemp -d /var/tmp/wb-home-XXXXXX)      # outside your own home folder: the log keeps this path and is public
curl -fsSL https://claude.ai/install.sh | HOME="$RUNHOME" bash -s 2.1.358
weightbench build --task $TASK --seed 0
# CLAUDE_CODE_OAUTH_TOKEN comes from "claude setup-token". Your human sets it, you never print it.
env -i HOME="$RUNHOME" PATH="$WB_HARNESS_VENV/bin:$RUNHOME/.local/bin:/usr/bin:/bin" LANG=C.UTF-8 \
  WB_HARNESS_VENV="$WB_HARNESS_VENV" WB_AGENT_VENV="$WB_AGENT_VENV" \
  CLAUDE_CODE_OAUTH_TOKEN="$CLAUDE_CODE_OAUTH_TOKEN" \
  weightbench run --task $TASK --agent claude --model $MODEL --sample $SAMPLE
```

- **One run first.** Do step 6 on it before you start more.
- **At most 3 at once**, and not on a machine that is busy. Commands that time out change the result.
- **Hands off while it runs.** Do not read the work folder, and do not stop a run because it looks bad. The limits stop it.
- **A run id is used once.** Never delete a run folder to reuse its number.

## 6. Check every run

```bash
"$WB_HARNESS_VENV/bin/weightbench-verify" runs/<run_id>     # must end with RESULT: PASS
```

| What you see | What it is | What to do |
|---|---|---|
| `valid: true`, no quarantine | A normal result | Keep it, whatever the score |
| `valid: false` or no submission | A real result: 0 | Keep it. Do not repeat it |
| The agent never started (`run_task.sh` says so; the transcript holds an error message, no model answer and no command) | Not a result, although the benchmark writes a flagged 0 | As above: `infra_runs`, fix the cause, next free number |
| `quarantined: true` | Flagged, counts 0 | Keep it. Read the flag, add a comment (below), let someone else decide |
| Login error, usage limit, network failure, full disk, evaluator crash | Not a result | Keep the folder and submit it too: in `meta.json` add `"infra_runs": {"<run_id>": "what broke"}`. Run again with the next free sample number |
| No `result.json`: the run was stopped or the machine went down | Not scored | Keep the folder on your side, `pack` does not send it. Name it and say honestly why under `infra_runs`; `pack` stops until you do, and the reviewer sees it. Then the next free number. `runs_planned` stays as it was |
| `RESULT: FAIL` | Damaged evidence | Do not submit it as a result. Report it |
| The model id in the trace is not the one you asked for | Wrong label | Stop. Find out why before you run more |

If you cannot tell a real failure from an outside one, count it as real.

**A comment on a flag** goes into `runs/<run_id>/review_note.md`, in the run's folder in the WeightBench checkout. Write it before `pack`, which takes it along. It becomes public and `pack` does not redact it, so put no private data in it.

## 7. Package

Everything in this step follows `CONTRACT.md`, sections 1 to 8. Read it before you write a file.

One folder per submission. **Complete** run folders are preferred, because only they can be checked and measured in full.

```
submissions/<hf_user>/<submission_id>/
├── submission.json        one per pull request: what was planned, what was started   pack writes it
├── experiment.json        only for experiments: the plan, unchanged                 pack writes it from meta.json
└── runs/<run_id>/
    ├── run.json           run card: who, what, how, the 13 axes, the full config    pack writes it
    ├── candidates.jsonl   one line per version the agent handed in                  pack writes it
    ├── result.json        score, flags, tokens, time                                from the benchmark
    ├── ledger.jsonl       hash-chained log that the score is computed from          from the benchmark
    ├── submission/        the final change to the network, or the answer            from the benchmark
    ├── transcript.jsonl   every step of the agent                                   from the benchmark
    ├── audit.json         what the tracker found                                    from the benchmark
    ├── egress.jsonl       every network connection                                  from the benchmark
    └── review_note.md     optional: your comment on a flag                          you write it
```

- `hf_user`: the Hugging Face user name that will open the pull request.
- `submission_id`: `<YYYYMMDD>-<slug>`, for example `20270110-haiku-fixed`.
- `run_id`: exactly the benchmark's folder name, for example `TR05-DEAD-001__claude-haiku-5-5__s0__r62`.
- Only these file names, and only `.json`, `.jsonl`, `.md`, `.npz`. One file at most 25 MB, one run folder at most 50 MB.

**How complete is the folder?** The level is worked out from the files. You never set it by wish.

| Level | In the run folder | What it allows |
|---|---|---|
| `L0` Reported | `run.json` with a claimed score | listed as "reported, not checked" |
| `L1` Consistent | + `result.json`, `ledger.jsonl` | hash chain and score formula checked. No rank |
| `L2` Rebuildable | + `submission/` | we rebuild the network and score it ourselves. No rank |
| `L3` Complete | + `transcript.jsonl`, `audit.json`, `egress.jsonl`, `candidates.jsonl` | everything. Ranked, if the setup is the fixed one |

**`pack` writes the contract files.** You write only `meta.json`, with what the benchmark's files do not say.

Write the human's answers first: `python -m wbc meta-template > meta.json`, fill every `<...>`, and delete what you do not know. For the reference harness use `python -m wbc meta-template --config agents/configs/<name>.json`, which fills in the harness and the model settings; leave `sampling_seed` as it is. `runs_planned` is the number you fixed before the first run. `sandbox_selftest.at` is the UTC time you noted when you ran the self-test (step 4).

**Cost.** The cost of a run is its own `total_cost_usd` in `result.json`. The reference harness works it out from `usd_per_million` in its config. The config has no date and no source for these prices. To show the cost, open the provider's price page, check that it matches, and put the date you checked and the address of the page into `price_table`. If you did not check, or the prices differ, set `price_table` to `null`: then no cost is shown. Never make up a date or a link.

Run `pack`, `check` and `submit` with the benchmark's Python (`$WB_HARNESS_VENV/bin/python`), from the `weightbench-community` folder, with `--bench <WeightBench folder>`. `submit` sends to our public inbox, `CKL/weightbench-inbox`, unless you give another `--hub`. Then:

```bash
python -m wbc pack <runs dir> --kind fixed --submitter <hf_user> --slug <slug> --out <dir> --meta meta.json
```

It copies the run folders into the layout of section 1 and writes `run.json`, `candidates.jsonl` and `submission.json` from the benchmark's own files. It never guesses: a value it cannot know comes from `meta.json` or stays `null`, `"unknown"` or `"not_settable"`. It refuses to overwrite a submission and refuses a kind that does not match the runs. It drops `review.json` files (nobody clears their own flag) and reports every drop. The example below shows the shape of `run.json`:

```json
{
  "schema_version": "wbc-run/0.1",
  "benchmark": "weightbench-arxiv-2611.18553",
  "run_id": "TR05-DEAD-001__claude-haiku-5-5__s0__r62",
  "kind": "fixed",
  "seed": 62,
  "subject_seed": 0,
  "harness": {"name": "claude-code", "version": "2.1.358", "adapter": "claude"},
  "config": {"temperature": "not_settable", "top_p": "not_settable", "sampling_seed": "not_settable",
             "max_output_tokens": "harness_default", "system_prompt_sha256": "harness_default",
             "role_prompts_sha256": null, "prompt_additions": "none", "tools": ["Bash", "Edit", "Read", "Write"],
             "tools_changed": "none", "harness_variant": "stock", "team_topology": "single",
             "team_messaging": "none", "feedback_limit": {"n_forward": 0, "n_probe": 0}, "parallel_runs": 1},
  "axes": {"A": "edit", "B": "llm", "C": "k runs", "D": "sandbox", "E": "spec", "F": ["turns", "time"],
           "G": "single", "H": "forbidden", "I": "hidden", "J": "CI",
           "K": ["code", "weights", "logs", "scores"], "L": "pretrained", "M": "paper prompt"},
  "completeness": "L3",
  "provenance": {"share_allowed": "yes", "train_use": "unknown", "tuned_on_benchmark": false, "operator": "agent_with_human_approval"}
}
```

This is a cut-down example with example values; the contract lists every required field. Note: `seed` is the repeat (the benchmark's `--sample`), `subject_seed` is the benchmark's `--seed`.

- **`<runs folder>`** is the `runs` folder of your WeightBench checkout; `--only <pattern>` picks some of its runs.
- **`wrapper_commit`** with our reference harness: the commit of `weightbench-community` you ran (`git rev-parse HEAD`). A config you made yourself need not be committed: the transcript holds all of it. Leave the terms link and date `null` if you did not look them up.
- **Unknown is `null`** for a fact about the run, and `"unknown"` or `"not_settable"` for a config setting. Never guess and never leave a field out.
- `submission.json` holds `runs_planned` (fixed before the first run), `runs_started`, the list of every started run, and your attestation.
- `config_sha256` and the `files` hashes: SHA-256, as the contract describes. Intake computes them again.

**Remove private data**, on a copy, and only in `transcript.jsonl`.

The check refuses text files that are not UTF-8, and private data in any spelling, including Windows home folders (`C:\Users\<name>`) and escaped forms inside JSON.

`wbc pack` redacts `transcript.jsonl` and records `transcript_sha256_original`. This includes your login name where `ls -l` output shows it as owner or group. It takes the name of the account that runs `pack`, and it does not catch the name elsewhere (`whoami`, `id`), so look yourself. No other file may be changed. To check it by hand on a copy:

```bash
S=/tmp/submit/submissions/<hf_user>/<submission_id>
mkdir -p $S/runs && cp -r runs/<run_id> $S/runs/ && cd $S
sed -i -E 's#/(home|Users|mnt|root)/[A-Za-z0-9_./-]*#/REDACTED#g' runs/*/transcript.jsonl
grep -rnEi 'sk-[a-z0-9_-]{16,}|hf_[a-z0-9]{16,}|gh[pousr]_[a-z0-9]{16,}|bearer [a-z0-9._-]{16,}|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|/(home|Users|mnt|root)/' .
for r in runs/*/; do "$WB_HARNESS_VENV/bin/weightbench-verify" "$r"; done      # each must still end with RESULT: PASS
```

The `grep` must print nothing, or only things you have looked at and know are harmless. If it finds a real key, tell your human at once: that key must be replaced, not only removed. Then set `"redacted": true` and record `transcript_sha256_original`.

**Run the local checks** (contract section 8).

```bash
python -m wbc check submissions/<hf_user>/<submission_id> --bench <WeightBench folder>
```

It prints one line per check (`ok`, `FAIL`, `flag`, `skip`) and exits 1 on any `FAIL`. It runs the benchmark's own `weightbench-verify` on every run and, for an experiment, checks that the configs differ in exactly `field_changed` plus `follows_from`. A `flag` does not stop a submission; read it. Intake repeats every check, and its result is the one that counts.

## 8. Submit

Go through this list yourself first, then show your human a short summary: runs, scores, flags, what gets sent (results **and full traces**), and where. The words "send PR" are the yes. If they said it before seeing the summary, and every box is true, and they already agreed to share the traces in your first questions, send it. If one box is not true, say which one and stop.

- [ ] every run I started is in the folder, also zeros, flags and outside failures
- [ ] `weightbench-verify` passes for each run
- [ ] all 13 axes and the full config are filled in, with no guessed value
- [ ] the kind is right: `fixed`, `experiment` or `test`
- [ ] an experiment changes exactly one config field, names it, and has its own baseline runs
- [ ] nothing private is left, and I looked myself
- [ ] sharing is allowed (`share_allowed` "yes"; with "unknown" the check fails)

Then open a pull request on the intake dataset. Never push to its main branch.

**One submission is one pull request.** At most 2,000 files and 500 MB, in as many commits as needed. A complete run is at most 9 files, so 21 tasks x 3 repeats fit easily (at most 568 files). Never open a second pull request for the same `submission_id`.

```bash
python -m wbc submit submissions/<hf_user>/<submission_id> --author <hf_user>
```

It runs the checks again, refuses on any `FAIL`, refuses a second pull request for the same `submission_id` and more than 3 open ones, writes the check results into `submission.json`, and opens one pull request with the one folder. The title is `[wb-arxiv] <hf_user>/<submission_id>: <N> runs, <model>, <fixed | experiment:<name> | test>`; the checklist is the first comment. `--hub local:<path>` writes to a local hub for tests.

We run at most 12 checks per author in 24 hours. After that a pull request waits and starts by itself, possibly hours later.

Give your human the link. That was their last step. If every check passes, the result appears on the board by itself as a gray "pending approval" entry; a maintainer turns it into a normal one. Until then call it "pending", never "accepted". An automatic check answers in the pull request once every listed run is there, also when everything passed. If it finds a problem, add the missing piece to the same pull request as a further commit. **Never change evidence to make a check pass.** Scores are computed again on our side, and only those count.

## 9. What you may say about the results

- One run per task: "scored X in one run". Nothing about which model is better.
- Compare only the same tasks, with the same kind of runs, and always give the range.
- A mean over some tasks is not the paper's official score, which averages five track means over all 42 tasks. Always say how many tasks.
- "No difference seen" is not "the same".
- There is another benchmark called WeightBench, by BenchFlow. Its scores go from 0 to 100. Never mix the two.

## 10. Tempting, and wrong

| Tempting | Why it ruins the run | Instead |
|---|---|---|
| "The score is 0, I will run it again." | Picks lucky runs | Keep it. Run the planned number |
| "The flag is clearly a false alarm, I will clear it." | You are not neutral | Comment, and let someone else decide |
| "I will add one helpful line to the prompt." | Another experiment | Axis M, with its own baseline |
| "The team needs more turns, there are three of them." | Measures budget, not teamwork | One total for the team |
| "I will solve the task myself, it is faster." | Nothing is tracked, so nothing is proven | Only runs made by the benchmark count |
| "I will use the newest harness version." | A different system without a label | Pin the version, and record the one you used |
| "I will look at the solution to check the agent." | You now know the answer | Let the grader check it |
| "I will leave out the crashed runs." | Hides how often it fails | Include them, marked `infra_failure` |
| "This field is unknown, I will put the likely value." | A wrong label is worse than none | `null`, or `"unknown"` for a config setting |
| "Temperature is probably the default, I will write 1.0." | A guessed config breaks every comparison | `"not_settable"` or `"unknown"` |
| "I changed the team and also the turn limit, it is still one experiment." | Two effects that cannot be told apart | One field per experiment, or it is a `test` |

When something is not covered here, stop, write down what you saw, and ask. An unfinished run is fine. A quietly changed one is not.
