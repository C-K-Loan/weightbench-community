#!/usr/bin/env python3
"""loop-agent 1.0, the reference harness: the model writes one bash command per turn, the loop runs it and shows the output.
It talks to one OpenAI-style server on this machine's loopback: a local model, or agents/relay.py, which holds the key outside the sandbox.
The model gets the benchmark's released task prompt word for word. The only added text is prompts/system.md, which explains how to call the tool.
Every setting is in one config file. The first log line carries SHA-256 fingerprints of the code, config, system prompt and task prompt."""
import argparse, hashlib, json, os, re, signal, subprocess, time, urllib.error, urllib.request
from pathlib import Path
from events import Log

NAME, VERSION, HERE = "loop-agent", "1.0", Path(__file__).resolve().parent
BLOCK = re.compile(r"```(?:bash|sh|shell)\s*\n(.*?)```", re.S)
sha = lambda *paths: hashlib.sha256(b"\0".join(Path(p).read_bytes() for p in paths)).hexdigest()

ap = argparse.ArgumentParser()
ap.add_argument("--config", type=Path, required=True); ap.add_argument("--prompt-file", type=Path, required=True); ap.add_argument("--port", type=int, required=True)
ap.add_argument("--max-turns", type=int, required=True); ap.add_argument("--seed", type=int, default=0)
a = ap.parse_args()
c, system = json.loads(a.config.read_text()), HERE / "prompts/system.md"
log = Log(c["model"], NAME, harness={"name": NAME, "version": VERSION, "code_sha256": sha(__file__, HERE / "events.py"), "config_sha256": sha(a.config),
          "system_prompt_sha256": sha(system), "task_prompt_sha256": sha(a.prompt_file), "seed": a.seed, "max_turns": a.max_turns, "config": c}, price=c["usd_per_million"])
msgs = [{"role": "system", "content": system.read_text()}, {"role": "user", "content": a.prompt_file.read_text()}]


class Stop(Exception):
    pass


def ask():
    """one model call. When the text gets too long the oldest steps are dropped, never the task. Short outages are retried."""
    tries = 0
    while True:
        body = {"model": c["model"], "messages": msgs, c["seed_field"]: a.seed, **c["body"]}
        r = urllib.request.Request(f"http://127.0.0.1:{a.port}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(r, timeout=300)); break
        except urllib.error.HTTPError as e:
            if e.code == 400 and len(msgs) > 4:
                del msgs[2:4]; continue
            if e.code in (400, 401, 402, 403, 404, 422) or tries >= 5:
                raise Stop(f"HTTP {e.code}")
        except (OSError, ValueError) as e:
            if tries >= 5:
                raise Stop(type(e).__name__)
        tries += 1; time.sleep(2 ** tries)
    u, m = d["usage"], d["choices"][0]
    text = m["message"]["content"] or ""; think = m["message"].get("reasoning_content") or ""
    if isinstance(text, list):  # some servers send thinking and answer as separate parts
        think = "".join(t.get("text", "") for p in text if p["type"] == "thinking" for t in p["thinking"])
        text = "".join(p["text"] for p in text if p["type"] == "text")
    if u["prompt_tokens"] + u["completion_tokens"] + c["body"]["max_tokens"] > c["context_tokens"]:
        del msgs[2:2 + 2 * max(1, (len(msgs) - 2) // 8)]  # the oldest eighth of the steps, in pairs
    return text, think, {"input_tokens": u["prompt_tokens"], "output_tokens": u["completion_tokens"]}, m.get("finish_reason")


def shell(cmd, limit):
    """runs one command; any bytes are fine, and nothing it started survives the time limit"""
    p = subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        raw, late = p.communicate(timeout=limit)[0], ""
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        raw, late = p.communicate()[0], f"\n(stopped after {limit} s)"
    text = raw.decode("utf-8", "replace").replace("\0", "")
    return (text + late) or f"(no output, exit {p.returncode})"


why, idle, keep = "error_max_turns", 0, c["output_chars"]
for turn in range(a.max_turns):
    try:
        text, think, use, stop = ask()
    except Stop as e:  # not the model's fault: the log ends cleanly and says so
        why = "error_model_server"; log.say(f"(model server error: {e})"); break
    m = BLOCK.search(text); msgs.append({"role": "assistant", "content": text or "(empty)"})
    if not m:
        log.say(text, None, use, think)
        idle += 1
        if "DONE" in text or idle >= 3:
            why = "success"; break
        msgs.append({"role": "user", "content": ("Your reply was too long and got cut off. Send one shorter command." if stop == "length" else "No command found. Send one ```bash block, or DONE when your answer is submitted.")}); continue
    idle = 0; log.say(text[:m.start()].strip(), m[1], use, think)
    out = shell(m[1], c["command_seconds"])
    out = out if len(out) <= keep else out[:keep * 3 // 5] + "\n[...]\n" + out[-keep * 3 // 10:]
    log.result(out); msgs.append({"role": "user", "content": "Output:\n" + out})
log.end(why)
