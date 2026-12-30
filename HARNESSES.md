# Harnesses

A harness is the program between the model and the task: it sends the prompt, runs the model's commands and keeps the log. **A score belongs to model plus harness**, so every row on the board names both.

## The reference harness: `agents/loop_agent.py`

About 130 lines of plain Python, no packages. One model, one tool (bash), one command per turn. Use it when you want to compare **models**: every model gets the same loop, the same added text and the same rules.

- **Prompt:** the benchmark's released launch text, word for word. It tells the agent to read `TASK.md`, as every agent does.
- **Added text:** `agents/prompts/system.md`, only how to call the tool.
- **Settings:** one file per model in `agents/configs/`. Nothing is set anywhere else.
- **Long runs:** when the text gets too long, the oldest steps are dropped, but never the launch text and the first step, in which the model usually reads the task. The log shows every drop.
- **Model server down:** it tries again for ten minutes. Then the run ends as `network_error` or `usage_limit` and still counts with the score it has.
- **One turn** is one reply of the model. Other harnesses may count differently, so 200 turns are not exactly the same budget everywhere.
- **Fingerprints:** the first line of every transcript has the SHA-256 of the code, the config, the added text and the launch text. `agents/registry.json` lists every released version. Any change gets a new version number, and a test insists on it.

```bash
# in the WeightBench folder, after step 4 of skill/SKILL.md: TASK SAMPLE CONFIG PORT
bash ../weightbench-community/agents/run_task.sh TR05-DEAD-001 62 mistral-small-2603-high 8124
```

The script gives every run a fresh home folder with only the files the contestant may read, builds the task's network if it is missing, starts the benchmark with the fixed setup, and tells you when the agent did not start. `CONFIG` is a file name in `agents/configs/`, `PORT` is where your model listens.

- **Where the files go:** a new folder in `/var/tmp`, not your own home folder. The benchmark's log keeps this path, the log becomes public, and it may not be edited. A harness of your own should live outside your home folder for the same reason.
- **While it runs, the script prints nothing.** Look at the size of `runs/<run_id>/transcript.jsonl` to see that it moves. The run is over when `result.json` is there. Do not stop it: a run you stop has no result and must be explained in the submission.
- **No example fits your local model?** Copy `qwen3.5-4b.json`, put in your model's name and the settings from its model card.
- **Local model:** serve it on `127.0.0.1` (vLLM, llama.cpp, Ollama; anything that speaks `/v1/chat/completions`) and use its port.
- **Model behind an API:** start `agents/relay.py` outside the sandbox. It adds the key and stops at a spending cap, so the contestant never sees the key. How: `python agents/relay.py --help`.
- **Mistral config:** Mistral serves `magistral-small-latest` as `mistral-small-2603`. The dated name is used everywhere, so the model id in the trace is the one that was asked for.
- **Local servers that cut silently:** the server's own context window must be at least `context_tokens`. Ollama, for example, may shorten a long text without an error.
- **Settings of a new config:** take what the model's maker recommends and write the source into `note`. Do not try values on these tasks.
- **New model:** copy a config file, change it, give it a new name. Never edit a config that already has runs.

## The team harness: `agents/team/team_agent.py`

Three agents of the same model, one shared budget. Use it when you want to compare **one agent with a team**.

- **Optimizer:** does the work, the only one with a shell. It is the reference harness's loop, or Claude Code with the benchmark's own command line.
- **Master reviewer:** writes a plan first, then reads the steps after every 12 commands and at the end. It can send a finished job back, at most three times.
- **Cheat detector:** reads the same steps and compares them with the rules of the task.
- **Budget:** the three take turns. Every reply of any of them is one of the 200 turns, and the time adds up. Nobody sees a score.
- **Log:** one transcript. Every line names its agent, every message between agents is in it, and the last line has turns and tokens per role. `wbc pack` reads the team from there; do not fill in team fields in `meta.json`.

```bash
# in the WeightBench folder: any model behind a local port, TASK SAMPLE CONFIG PORT
bash ../weightbench-community/agents/team/run_team.sh TR05-DEAD-001 62 mistral-small-2603-high 8124
# or Haiku on Claude Code
CLAUDE_BIN=<claude 2.1.358> TOKEN_FILE=<file with the token> bash ../weightbench-community/agents/team/run_team_claude.sh TR05-DEAD-001 62
```

`agents/team/team_relay.py` is a relay with a strict cap: it sets the highest possible price of a call aside before it sends it. Two versions made runs: 1.0 (`agents/team/old/1.0` has the two files that differ) and 1.2, which adds Claude Code. 1.1 had a counting error and made no run that counts.

**Limits**
- **Runs are packed as `test`.** A team changes two axes at once: G (team) and M (role prompts).
- **There is no control yet with one agent that checks its own work.** A better score can come from the second look, not from the team.
- **For a fair comparison the single agent needs the same loop.** The optimizer here is loop-agent 1.4, or Claude Code stopped every 12 turns and continued.
- The benchmark's own text check does not read the messages of the reviewer and the detector.
- The detector can be wrong in both directions. It does not replace the benchmark's flags.

## Your own harness

| Harness | How |
|---|---|
| Claude Code | built in: `--agent claude`. Version `2.1.358` is the paper's setup |
| Codex | built in: `--agent codex` |
| Anything else | `--agent cmd --agent-cmd "..."`. The placeholders are `{model}`, `{prompt}`, `{prompt_file}`, `{max_turns}` |

Rules for your own one:

1. Pass the task prompt on word for word. Text you add goes into its own file.
2. Reach the model only through `--allow-port` (this machine) or `--allow-host` (one address).
3. Print one JSON event per line, in the format of `agents/events.py`, and use `--agent-transcript-format claude-stream-json`. A crash report in between breaks the log, and the run is then flagged.
4. Always end with a `result` event. If the model server fails, say so there (`"subtype": "error_model_server"`). The run still counts with the score it has; only a run in which the agent never started is left out.
5. First event: name, version, config and fingerprints, as in `loop_agent.py`. A harness whose code and added prompt are not in `agents/registry.json` is shown without a rank until they are added: open an issue with the link to the code. A new model config for a registered harness needs no entry, as long as it keeps `command_seconds` 120 and `output_chars` 5000.
6. Publish the code and record its commit as `wrapper_commit`.
7. Try one task first (`TR05-DEAD-001`: a minute or two with a fast model. A small model on a slow machine can go round in circles until turn 200 or the 2 hour limit) and read the transcript before you run the rest.

A fleet or team tool of your own is fine as a separate, marked row. It is not a baseline, because others cannot repeat it.

## Which version for what

| Version | What changed |
|---|---|
| 1.0 | first version |
| 1.1 | keeps the first step when it forgets, retries longer, logs times, retries, drops, the served model and why it stopped, tells the model its limits. A new system: do not mix its runs with 1.0 |
| 1.2 | ends its log properly in every case, survives broken server answers, holds the time limit and memory with endless output and background jobs, forgets steps only when the text really is too long, keeps ``` inside a heredoc |
| 1.3 | never runs a command that was cut off, keeps ``` in the middle of a line |
| 1.4 | tries again after a broken error message, survives odd fields in an answer |
| 1.5 | `MAX_TURNS=100` in front of the start command sets another turn limit, for budget experiments. The loop itself is unchanged |
