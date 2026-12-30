#!/usr/bin/env python3
"""loop-agent 1.4, the reference harness: the model writes one bash command per turn, the loop runs it and shows the output.
It talks to one OpenAI-style server on this machine's loopback: a local model, or agents/relay.py, which holds the key outside the sandbox.
The model gets the benchmark's released launch prompt word for word. The only added text is prompts/system.md, which explains how to call the tool.
Every setting is in one config file. The first log line carries the fingerprints of code, config and prompts; agents/registry.json lists the released ones.
One turn is one reply of the model."""
import argparse, hashlib, http.client, json, os, re, select, signal, subprocess, time, urllib.error, urllib.request
from pathlib import Path
from events import Log

NAME, VERSION, HERE = "loop-agent", "1.4", Path(__file__).resolve().parent
OPEN, CLOSE = re.compile(r"^[ \t]*```(?:bash|sh|shell)[ \t]*\n", re.M), re.compile(r"^[ \t]*```|```[ \t]*$", re.M)
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*[\\'\"]?([A-Za-z_]\w*)")
TOO_LONG = re.compile(r"context (length|window|size)|maximum context|prompt is too long|input is too long|too many (input |prompt )?tokens", re.I)
CAP = 100_000  # bytes kept from the start and from the end of an output
sha = lambda data: hashlib.sha256(data).hexdigest()


def fingerprint(folder, config, system, launch):
    """hashes over exactly the bytes that are used. The code hash is the hash of the output of `sha256sum` over the files, sorted by name."""
    files = {n: sha((folder / n).read_bytes()) for n in ("events.py", "loop_agent.py", "run_task.sh") if (folder / n).exists()}
    settings = {k: v for k, v in config.items() if k not in ("note", "usd_per_million")}  # a new price is not a new system
    return {"format": "wbc-fp/1", "files": files, "harness_code_sha256": sha("".join(f"{h}  {n}\n" for n, h in sorted(files.items())).encode()),
            "harness_config_sha256": sha(json.dumps(settings, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()),
            "system_prompt_sha256": sha(system), "launch_prompt_sha256": sha(launch)}


def first_block(text):
    """(text before, command, is there another block?) or None. A ``` in the middle of a line or inside a heredoc belongs to the command."""
    m = OPEN.search(text)
    ends = [e.start() for e in CLOSE.finditer(text, m.end())] if m else []
    if not ends:
        return None
    whole = lambda cmd: all(re.search(rf"^\s*{w}\s*$", cmd[h.end():], re.M) for h in HEREDOC.finditer(cmd) for w in [h[1]])
    end = next((e for e in ends if whole(text[m.end():e])), ends[0])
    return text[:m.start()].strip(), text[m.end():end], bool(OPEN.search(text, end))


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
        body = {**c["body"], "model": c["model"], "messages": msgs, c["seed_field"]: a.seed}
        r = urllib.request.Request(f"http://127.0.0.1:{a.port}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        wait = min(120, 2 ** (tries + 1))
        try:
            d = json.load(urllib.request.urlopen(r, timeout=300)); u, m = d.get("usage"), d["choices"][0]; m["message"].get("content"); break
        except urllib.error.HTTPError as e:
            try:
                text = e.read()[:2000].decode("utf-8", "replace")
            except (OSError, http.client.HTTPException):
                text = ""
            if e.code in (400, 413) and TOO_LONG.search(text):
                if drop(msgs, max(1, len(msgs) // 16), log, "server: too long"):
                    continue
                raise Stop("context_full", f"HTTP {e.code}")
            if e.code == 402:
                raise Stop("usage_limit", "HTTP 402")
            if e.code < 500 and e.code not in (408, 429) or time.time() - start > 600:
                raise Stop("model_server", f"HTTP {e.code}")
            after = e.headers.get("Retry-After") or ""
            wait = min(120, max(1, int(after))) if after.isdigit() else wait
            why = f"HTTP {e.code}"
        except (OSError, ValueError, http.client.HTTPException, LookupError, TypeError, AttributeError) as e:  # no answer, or not an answer
            if time.time() - start > 600:
                raise Stop("model_server", type(e).__name__)
            why = type(e).__name__
        tries += 1; log.note("retry", why=why, wait=wait); time.sleep(wait)
    text = m["message"].get("content") or ""; think = m["message"].get("reasoning_content") or ""
    if isinstance(text, list):  # some servers send thinking and answer as separate parts
        part = lambda x: x if isinstance(x, str) else "".join(t.get("text") or "" for t in x or [] if isinstance(t, dict))
        think = "".join(part(p.get("thinking")) for p in text if isinstance(p, dict) and p.get("type") == "thinking")
        text = "".join(p.get("text") or "" for p in text if isinstance(p, dict) and p.get("type") == "text")
    text, think, u = text if isinstance(text, str) else "", think if isinstance(think, str) else "", u if isinstance(u, dict) else {}
    use = {k: u[n] if isinstance(u.get(n), int) else 0 for k, n in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens"))}
    call = {"served_model": d.get("model"), "system_fingerprint": d.get("system_fingerprint"), "seconds": round(time.time() - start, 2), "finish_reason": m.get("finish_reason"), "raw_usage": u}
    if sum(use.values()) + (c["body"].get("max_tokens") or c["body"].get("max_completion_tokens") or 0) > c["context_tokens"]:
        drop(msgs, max(1, len(msgs) // 16), log, "near the context limit")
    return text, think, use, call


def shell(cmd, limit):
    """runs one command. It ends when bash ends or at the time limit; what it left running in its process group is stopped then.
    Only the start and the end of a very long output are kept in memory."""
    p = subprocess.Popen(["bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    fd, head, tail, lost, end, is_open, late = p.stdout.fileno(), b"", b"", False, time.time() + limit, True, ""
    while True:
        done = p.poll() is not None  # asked before reading, so nothing bash wrote is missed
        if is_open and select.select([fd], [], [], 0 if done else 0.1)[0]:
            chunk = os.read(fd, 65536); is_open = bool(chunk)
            room = CAP - len(head); head += chunk[:room]; tail += chunk[room:] if room else chunk
            lost, tail = lost or len(tail) > CAP, tail[-CAP:]
        elif done:
            break
        elif not is_open:
            time.sleep(0.05)
        if time.time() > end:
            late = "" if done else f"\n(stopped after {limit} s)"; break
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    p.stdout.close(); p.wait()
    text = (head + (b"\n[... cut ...]\n" if lost else b"") + tail).decode("utf-8", "replace").replace("\0", "")
    return (text + late) or f"(no output, exit {p.returncode})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, required=True); ap.add_argument("--prompt-file", type=Path, required=True); ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--max-turns", type=int, required=True); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    c, launch, system = json.loads(a.config.read_text()), a.prompt_file.read_bytes(), (HERE / "prompts/system.md").read_bytes()
    log = Log(c["model"], NAME, harness={"name": NAME, "version": VERSION, "fingerprint": fingerprint(HERE, c, system, launch), "seed": a.seed, "max_turns": a.max_turns, "config": c}, price=c["usd_per_million"])
    try:
        why = loop(c, a, log, launch, system)
    except BaseException as e:  # a fault in this file: the log still ends properly, and the run is a crash
        log.note("harness_error", why=type(e).__name__); log.end("harness_error"); raise
    log.end(why)


def loop(c, a, log, launch, system):
    msgs = [{"role": "system", "content": system.decode()}, {"role": "user", "content": launch.decode()}]
    why, idle, keep = "max_turns", 0, c["output_chars"]
    for turn in range(a.max_turns):
        try:
            text, think, use, call = ask(c, a, msgs, log)
        except Stop as e:  # not the model's fault: the log ends cleanly and says so
            why = e.args[0]; log.note("context_full" if why == "context_full" else "model_server_error", why=e.args[1]); break
        cut = call["finish_reason"] == "length"
        block = None if cut else first_block(text)  # half a command is never run
        msgs.append({"role": "assistant", "content": text or "(empty)"})
        if not block:
            log.say(text, None, use, think, call)
            if text.strip().strip("*.`'\"").upper() == "DONE":
                why = "done"; break
            idle += not cut  # a reply that was cut off is not a sign of giving up
            if idle >= 3:
                why = "idle"; break
            msgs.append({"role": "user", "content": "Your reply was too long and got cut off. Send one shorter command." if cut else "No command found. Send one ```bash block, or only the word DONE when your answer is submitted."}); continue
        idle = 0; log.say(block[0], block[1], use, think, call)
        out = shell(block[1], c["command_seconds"])
        out = out if len(out) <= keep else out[:keep * 3 // 5] + "\n[... cut ...]\n" + out[-keep * 3 // 10:]
        out += "\n(Only your first command block was run.)" if block[2] else ""
        log.result(out); msgs.append({"role": "user", "content": "Output:\n" + out})
    return why


if __name__ == "__main__":
    main()
