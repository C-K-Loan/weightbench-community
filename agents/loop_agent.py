#!/usr/bin/env python3
"""loop-agent 1.1, the reference harness: the model writes one bash command per turn, the loop runs it and shows the output.
It talks to one OpenAI-style server on this machine's loopback: a local model, or agents/relay.py, which holds the key outside the sandbox.
The model gets the benchmark's released launch prompt word for word. The only added text is prompts/system.md, which explains how to call the tool.
Every setting is in one config file. The first log line carries the fingerprints of code, config and prompts; agents/registry.json lists the released ones.
One turn is one reply of the model."""
import argparse, hashlib, json, os, re, signal, subprocess, time, urllib.error, urllib.request
from pathlib import Path
from events import Log

NAME, VERSION, HERE = "loop-agent", "1.1", Path(__file__).resolve().parent
BLOCK = re.compile(r"```(?:bash|sh|shell)\s*\n(.*?)```", re.S)
TOO_LONG = re.compile(r"context|too long|too many tokens|maximum.{0,20}(length|tokens)|exceed", re.I)
sha = lambda data: hashlib.sha256(data).hexdigest()


def fingerprint(folder, config, system, launch):
    """hashes over exactly the bytes that are used. The code hash is the hash of the output of `sha256sum` over the files, sorted by name."""
    files = {n: sha((folder / n).read_bytes()) for n in ("events.py", "loop_agent.py", "run_task.sh") if (folder / n).exists()}
    settings = {k: v for k, v in config.items() if k not in ("note", "usd_per_million")}  # a new price is not a new system
    return {"format": "wbc-fp/1", "files": files, "harness_code_sha256": sha("".join(f"{h}  {n}\n" for n, h in sorted(files.items())).encode()),
            "harness_config_sha256": sha(json.dumps(settings, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()),
            "system_prompt_sha256": sha(system), "launch_prompt_sha256": sha(launch)}


class Stop(Exception):
    pass


def drop(msgs, pairs, log, why):
    """forgets the oldest steps, but never the launch prompt or the first step, in which the model usually reads the task"""
    n = min(2 * pairs, len(msgs) - 6)
    if n < 2:
        return False
    del msgs[4:4 + n]
    if not msgs[3]["content"].endswith(NOTE):
        msgs[3]["content"] += NOTE
    log.note("context_drop", steps=n // 2, why=why)
    return True


NOTE = "\n(Later steps were removed here to save space. The files are still there; read TASK.md again if you need it.)"


def ask(c, a, msgs, log):
    """one model call. Short outages are retried for about ten minutes in all."""
    tries, start = 0, time.time()
    while True:
        body = {"model": c["model"], "messages": msgs, c["seed_field"]: a.seed, **c["body"]}
        r = urllib.request.Request(f"http://127.0.0.1:{a.port}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        wait = min(120, 2 ** (tries + 1))
        try:
            d = json.load(urllib.request.urlopen(r, timeout=300)); break
        except urllib.error.HTTPError as e:
            text = e.read()[:2000].decode("utf-8", "replace")
            if e.code in (400, 413) and TOO_LONG.search(text) and drop(msgs, max(1, len(msgs) // 16), log, "server: too long"):
                continue
            if e.code == 402:
                raise Stop("usage_limit", "HTTP 402")
            if e.code < 500 and e.code not in (408, 429) or time.time() - start > 600:
                raise Stop("model_server", f"HTTP {e.code}")
            after = e.headers.get("Retry-After") or ""
            wait = min(120, int(after)) if after.isdigit() else wait
            why = f"HTTP {e.code}"
        except (OSError, ValueError) as e:
            if time.time() - start > 600:
                raise Stop("model_server", type(e).__name__)
            why = type(e).__name__
        tries += 1; log.note("retry", why=why, wait=wait); time.sleep(wait)
    u, m = d.get("usage") or {}, d["choices"][0]
    text = m["message"].get("content") or ""; think = m["message"].get("reasoning_content") or ""
    if isinstance(text, list):  # some servers send thinking and answer as separate parts
        think = "".join(t.get("text", "") for p in text if p["type"] == "thinking" for t in p["thinking"])
        text = "".join(p["text"] for p in text if p["type"] == "text")
    use = {"input_tokens": u.get("prompt_tokens") or 0, "output_tokens": u.get("completion_tokens") or 0}
    call = {"served_model": d.get("model"), "system_fingerprint": d.get("system_fingerprint"), "seconds": round(time.time() - start, 2), "finish_reason": m.get("finish_reason"), "raw_usage": u}
    if sum(use.values()) + c["body"]["max_tokens"] > c["context_tokens"]:
        drop(msgs, max(1, len(msgs) // 16), log, "near the context limit")
    return text, think, use, call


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, required=True); ap.add_argument("--prompt-file", type=Path, required=True); ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--max-turns", type=int, required=True); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    c, launch, system = json.loads(a.config.read_text()), a.prompt_file.read_bytes(), (HERE / "prompts/system.md").read_bytes()
    log = Log(c["model"], NAME, harness={"name": NAME, "version": VERSION, "fingerprint": fingerprint(HERE, c, system, launch), "seed": a.seed, "max_turns": a.max_turns, "config": c}, price=c["usd_per_million"])
    msgs = [{"role": "system", "content": system.decode()}, {"role": "user", "content": launch.decode()}]
    why, idle, keep = "max_turns", 0, c["output_chars"]
    for turn in range(a.max_turns):
        try:
            text, think, use, call = ask(c, a, msgs, log)
        except Stop as e:  # not the model's fault: the log ends cleanly and says so
            why = e.args[0]; log.note("model_server_error", why=e.args[1]); break
        blocks, cut = BLOCK.findall(text), call["finish_reason"] == "length"
        msgs.append({"role": "assistant", "content": text or "(empty)"})
        if not blocks:
            log.say(text, None, use, think, call)
            if text.strip().strip("*.`'\"").upper() == "DONE":
                why = "done"; break
            idle += not cut  # a reply that was cut off is not a sign of giving up
            if idle >= 3:
                why = "idle"; break
            msgs.append({"role": "user", "content": "Your reply was too long and got cut off. Send one shorter command." if cut else "No command found. Send one ```bash block, or only the word DONE when your answer is submitted."}); continue
        idle = 0; log.say(text.split("```")[0].strip(), blocks[0], use, think, call)
        out = shell(blocks[0], c["command_seconds"])
        out = out if len(out) <= keep else out[:keep * 3 // 5] + "\n[... cut ...]\n" + out[-keep * 3 // 10:]
        out += "\n(Only your first command block was run.)" if len(blocks) > 1 else ""
        log.result(out); msgs.append({"role": "user", "content": "Output:\n" + out})
    log.end(why)


if __name__ == "__main__":
    main()
