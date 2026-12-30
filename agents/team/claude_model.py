"""the same team on Claude Code. The optimizer is `claude -p` with the benchmark's own command line, stopped after CHECK turns or when it ends by itself,
then continued in the same session with the team's note. The other two roles are `claude -p` with no tools, one turn, a new session each time.
The login comes from the environment, as in the benchmark; it is never read or printed here."""
import json, os, re, subprocess
from pathlib import Path
from loop_agent import Stop

LIMIT = re.compile(r"(?i)usage limit|limit reached|hit your .{0,20}limit|rate.?limit|credit balance")
KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def numbers(e):
    u = e.get("usage") or {}
    return {**{k: int(u.get(k) or 0) for k in KEYS}, "usd": float(e.get("total_cost_usd") or 0)}


def trouble(e):
    """the login, the network or the quota stopped this call, not the model"""
    if e is None:
        raise Stop("model_server", "claude ended without a result")
    if e.get("is_error") and e.get("subtype") != "error_max_turns":
        raise Stop("usage_limit" if LIMIT.search(str(e.get("result"))) else "model_server", str(e.get("result") or e.get("subtype"))[:200])


def exe():
    return os.environ.get("TEAM_CLAUDE") or str(Path.home() / ".local/bin/claude")


def ask_role(c, system, question):
    """one reply without tools -> text, thinking, usage, call facts"""
    r = subprocess.run([exe(), "-p", "--model", c["model"], "--system-prompt", system, *c["role_args"]], input=question, capture_output=True, text=True)
    try:
        e = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        e = None
    trouble(e)
    return str(e.get("result") or ""), "", numbers(e), {"finish_reason": e.get("stop_reason"), "session_id": e.get("session_id")}


def optimize(c, prompt, session, turns, log, on_event):
    """runs the optimizer for at most `turns` turns -> (session id, result event). Every line of its stream goes to the log."""
    p = subprocess.Popen([exe(), "-p", prompt, *(["--resume", session] if session else []), "--model", c["model"], *c["optimizer_args"], "--max-turns", str(turns)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    end = None
    for line in p.stdout:
        try:
            e = json.loads(line)
        except ValueError:
            e = None
        if not isinstance(e, dict):
            log.note("claude_output", text=line.strip()[:500]); continue
        session = e.get("session_id") or session
        if e.get("type") == "result":
            end = e
        else:
            log.out(e); on_event(e)
    p.wait(); return session, end
