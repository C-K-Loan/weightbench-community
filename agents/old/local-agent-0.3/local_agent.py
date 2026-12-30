#!/usr/bin/env python3
"""local-agent 0.3. Small, plain agent for a local open model (OpenAI-style server on this machine's loopback). One tool: a bash command per turn.
The model gets the benchmark's released prompt word for word; the system prompt only explains how to call the tool."""
import argparse, json, os, re, signal, subprocess, time, urllib.error, urllib.request
from events import Log

SYSTEM = """You solve the task by running bash commands in the current directory.
Each reply: one short thought, then exactly one command in a block:
```bash
<command>
```
You then see its output. Write Python files with a heredoc and run them with `python`.
When your answer is submitted with wb.py and you are done, reply with only: DONE"""
BLOCK = re.compile(r"```(?:bash|sh|shell)\s*\n(.*?)```", re.S)

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True); ap.add_argument("--prompt-file", required=True); ap.add_argument("--port", type=int, required=True)
ap.add_argument("--max-turns", type=int, default=30); ap.add_argument("--seed", type=int, default=0); ap.add_argument("--temperature", type=float, default=0.6)
ap.add_argument("--max-tokens", type=int, default=3000); ap.add_argument("--context", type=int, default=32768); ap.add_argument("--wall", type=int, default=600)
a = ap.parse_args()
log, end = Log(a.model, "local-agent"), time.time() + a.wall
msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": open(a.prompt_file).read()}]


def ask():
    """one model call; when the text is too long for the model, the oldest steps are dropped (never the task) and it is tried again"""
    while True:
        body = {"model": a.model, "messages": msgs, "max_tokens": a.max_tokens, "temperature": a.temperature, "seed": a.seed, "chat_template_kwargs": {"enable_thinking": False}}
        r = urllib.request.Request(f"http://127.0.0.1:{a.port}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(r, timeout=300)); break
        except urllib.error.HTTPError as e:
            if e.code != 400 or len(msgs) <= 4:
                raise
            del msgs[2:4]
    u = d["usage"]
    return d["choices"][0]["message"]["content"] or "", {"input_tokens": u["prompt_tokens"], "output_tokens": u["completion_tokens"]}, d["choices"][0].get("finish_reason")


def shell(cmd, limit=120):
    """runs one command; any bytes are fine, and nothing it started survives the time limit"""
    p = subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        raw, late = p.communicate(timeout=limit)[0], ""
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        raw, late = p.communicate()[0], f"\n(stopped after {limit} s)"
    text = raw.decode("utf-8", "replace").replace("\0", "")
    return (text + late) or f"(no output, exit {p.returncode})"


why, idle = "error_max_turns", 0
for turn in range(a.max_turns):
    if time.time() > end:
        why = "error_time_limit"; break
    try:
        text, use, stop = ask()
    except OSError as e:  # server gone or refused: end cleanly, the log stays valid
        why = "error_model_server"; log.say(f"(model server error: {type(e).__name__})"); break
    m = BLOCK.search(text); msgs.append({"role": "assistant", "content": text})
    if not m:
        log.say(text, None, use)
        if "DONE" in text:
            why = "success"; break
        idle += 1
        if idle >= 3:
            why = "success"; break
        msgs.append({"role": "user", "content": ("Your reply was too long and got cut off. Send one shorter command." if stop == "length" else "No command found. Send one ```bash block, or DONE when your answer is submitted.")}); continue
    idle = 0; log.say(text[:m.start()].strip(), m[1], use)
    out = shell(m[1])
    out = out if len(out) < 5000 else out[:3000] + "\n[...]\n" + out[-1500:]
    log.result(out); msgs.append({"role": "user", "content": "Output:\n" + out})
log.end(why)
