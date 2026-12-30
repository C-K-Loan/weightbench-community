# Harnesses

A harness is the program between the model and the task: it sends the prompt, runs the model's commands and keeps the log. **A score belongs to model plus harness**, so every row on the board names both.

## The reference harness: `agents/loop_agent.py`

About 100 lines of plain Python, no packages. One model, one tool (bash), one command per turn. Use it when you want to compare **models**: every model gets the same loop, the same added text and the same rules.

- **Task prompt:** the benchmark's released text, word for word.
- **Added text:** `agents/prompts/system.md`, only how to call the tool.
- **Settings:** one file per model in `agents/configs/`. Nothing is set anywhere else.
- **Long runs:** when the text gets too long, the oldest steps are dropped, never the task.
- **Fingerprints:** the first line of every transcript has the SHA-256 of the code, the config, the added text and the task prompt.

```bash
# in the benchmark checkout; copy agents/ to $HOME/.wbloop first (and nothing else: the contestant can read this folder)
A=$HOME/.wbloop
python -m weightbench run --task TR05-DEAD-001 --sample 62 --model mistral-small-2603 \
  --agent cmd --python-agent --agent-home .wbloop --allow-port 8124 --agent-transcript-format claude-stream-json \
  --agent-cmd "python $A/loop_agent.py --config $A/configs/mistral-small-2603-high.json --prompt-file {prompt_file} --port 8124 --max-turns {max_turns} --seed 62"
```

- **Local model:** serve it on `127.0.0.1` (vLLM, llama.cpp, Ollama; anything that speaks `/v1/chat/completions`) and use its port.
- **Model behind an API:** start `agents/relay.py` outside the sandbox. It adds the key and stops at a spending cap, so the contestant never sees the key.
- **New model:** copy a config file, change it, give it a new name. Never edit a config that already has runs.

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
4. Always end with a `result` event. If the model server fails, say so there: that run is an outside failure, not a score.
5. First event: name, version and fingerprints, as in `loop_agent.py`.
6. Publish the code and record its commit as `wrapper_commit`.
7. Try one task first (`TR05-DEAD-001` takes under a minute) and read the transcript before you run the rest.

A fleet or team tool of your own is fine as a separate, marked row. It is not a baseline, because others cannot repeat it.
