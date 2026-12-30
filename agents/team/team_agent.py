#!/usr/bin/env python3
"""team-agent 1.2: three roles, one model, one shared budget. The optimizer is loop-agent 1.4 unchanged (one bash command per turn),
or, with "backend": "claude" in the config, Claude Code as the benchmark starts it (claude_model.py). The other way is as in 1.0.
The master reviewer and the cheat detector have no shell: they read the optimizer's steps and answer with a message.
They look at the start (reviewer: a plan), after every CHECK commands, and when the optimizer says DONE. At most SEND_BACK times a DONE is sent back.
Budget: the roles take turns in one process, so their wall time adds up to the time of the run. Every reply of any role is one turn of --max-turns.
Log: every reply is an `assistant` event with `role`. A message between roles is a `message` event with from, to, text. The last event has turns and tokens per role."""
import argparse, json, re, time
from pathlib import Path
from events import Log
from loop_agent import Stop, ask, first_block, sha, shell
import claude_model

NAME, VERSION, HERE = "team-agent", "1.2", Path(__file__).resolve().parent
OPT, REV, DET = "optimizer", "master reviewer", "cheat detector"
CHECK, SEND_BACK, STEP_CHARS, VIEW_CHARS = 12, 3, 1500, 45_000
FILES = ("claude_model.py", "events.py", "loop_agent.py", "prompts/detector.md", "prompts/optimizer_extra.md", "prompts/reviewer.md", "prompts/system.md", "run_team.sh", "team_agent.py")

PLAN = "The optimizer has not started. Skip the first line ACCEPT or REVISE. Give a short plan: how you read the task, the steps, the checks, the traps in the rules."


class TeamLog(Log):
    def __init__(self, *a, **k):
        self.role, self.by, self.calls = OPT, {r: {"turns": 0, "input_tokens": 0, "output_tokens": 0} for r in (OPT, REV, DET)}, 0
        self.claude = {}  # totals of a Claude run, put into the last event
        super().__init__(*a, **k)

    def out(self, e):
        if e["type"] == "assistant":
            self.calls += 1; e["message"].setdefault("id", f"m{self.calls}")
        if e["type"] == "result":
            e = {**e, "by_role": self.by, **self.claude}
        print(json.dumps({**e, "t": round(time.time() - self.t0, 2), "agent_id": "main" if self.role == OPT else self.role.replace(" ", "-"), "role": self.role}), flush=True)

    def say(self, text="", command=None, usage=None, thinking="", call=None):
        b = self.by[self.role]; b["turns"] += 1
        for k in ("input_tokens", "output_tokens"):
            b[k] += int((usage or {}).get(k) or 0)
        super().say(text, command, usage, thinking, call)

    def count(self, turns, use):
        """Claude Code reports turns, tokens and list price per call"""
        b = self.by[self.role]; b["turns"] += turns; self.turns += turns
        t = self.claude or {"usage": dict.fromkeys(claude_model.KEYS, 0), "total_cost_usd": 0.0}
        for k in claude_model.KEYS:
            b[k] = b.get(k, 0) + use[k]; t["usage"][k] += use[k]
        b["usd"] = round(b.get("usd", 0) + use["usd"], 6); t["total_cost_usd"] = round(t["total_cost_usd"] + use["usd"], 6); self.claude = t

    def message(self, to, text):
        self.out({"type": "message", "from": self.role, "to": to, "text": text})


def cut(s, n):
    return s if len(s) <= n else s[:n * 2 // 3] + "\n[... cut ...]\n" + s[-n // 3:]


class Team:
    def __init__(self, c, a, log, launch):
        self.c, self.a, self.log, self.steps, self.msgs = c, a, log, [], []
        task = Path("TASK.md")
        self.brief = f"LAUNCH PROMPT, given to the optimizer:\n{launch.decode()}\n\nTASK.md:\n{task.read_text() if task.is_file() else '(missing)'}\n\nFILES: {' '.join(sorted(p.name for p in Path('.').iterdir() if not p.name.startswith('.')))}"

    def left(self):
        return self.a.max_turns - self.log.turns

    def view(self, question):
        talk = "\n\n".join(f"{f} to {t}: {x}" for f, t, x in self.msgs[-6:]) or "(none)"
        done = cut("\n\n".join(self.steps), VIEW_CHARS) or "(none yet)"
        return f"{self.brief}\n\nTEAM MESSAGES SO FAR:\n{talk}\n\nOPTIMIZER'S STEPS SINCE THE LAST LOOK:\n{done}\n\nTurns left for the whole team: {self.left()}\n\n{question}"

    def look(self, role, prompt, to, question, words):
        """one reply of a role without a shell: (first word, text) or None. A role that fails is skipped, the team goes on; only an empty purse ends the run."""
        if self.left() < 1:
            return None
        self.log.role = role
        try:
            system, view = (HERE / "prompts" / prompt).read_text(), self.view(question)
            # the words are in the message event; this event carries the turn, its thinking and its tokens
            if self.c.get("backend") == "claude":
                text, think, use, call = claude_model.ask_role(self.c, system, view)
                self.log.count(1, use); self.log.out({"type": "assistant", "message": {"role": "assistant", "model": self.c["model"], "content": [], "usage": {k: use[k] for k in claude_model.KEYS}}, "call": call})
            else:
                text, think, use, call = ask(self.c, self.a, [{"role": "system", "content": system}, {"role": "user", "content": view}], self.log)
                self.log.say("", None, use, think, call)
            text = text.strip(); m = re.match(r"[\s*#`]*([A-Za-z]+)", text); word = m[1].upper() if m else ""
            if not text:
                self.log.note("role_silent", why=str(call["finish_reason"])); return None
            self.log.message(to, text)
            self.msgs.append((role, to, text))
            return (word if word in words else ""), text
        except Stop as e:
            if e.args[0] == "usage_limit":
                raise
            self.log.note("role_failed", why=e.args[1]); return None
        finally:
            self.log.role = OPT

    def check(self, done):
        """detector, then reviewer. Returns (send back?, text for the optimizer)"""
        d = self.look(DET, "detector.md", REV, "Did the optimizer break a rule in these steps?", ("CLEAR", "ALARM"))
        alarm = d if d and d[0] != "CLEAR" else None
        r = self.look(REV, "reviewer.md", OPT, "The optimizer says the work is DONE. May it finish?" if done else "The optimizer is still working. Is it on the right way?", ("ACCEPT", "REVISE"))
        self.steps = []
        parts = [f"Message from the {n}:\n{x[1]}" for n, x in ((DET, alarm), (REV, r)) if x]
        return bool(alarm and not r) or bool(r and r[0] != "ACCEPT"), "\n\n".join(parts)


def loop(c, a, log, launch, system):
    team = Team(c, a, log, launch)
    p = team.look(REV, "reviewer.md", OPT, PLAN, ())
    msgs = [{"role": "system", "content": system.decode()}, {"role": "user", "content": launch.decode() + (f"\n\nMessage from the {REV}:\n{p[1]}" if p else "")}]
    idle, since, back, keep = 0, 0, 0, c["output_chars"]
    while team.left() > 0:
        try:
            text, think, use, call = ask(c, a, msgs, log)
        except Stop as e:
            log.note("context_full" if e.args[0] == "context_full" else "model_server_error", why=e.args[1]); return e.args[0]
        long = call["finish_reason"] == "length"
        block = None if long else first_block(text)
        msgs.append({"role": "assistant", "content": text or "(empty)"})
        if not block:
            log.say(text, None, use, think, call)
            if text.strip().strip("*.`'\"").upper() == "DONE":
                if back >= SEND_BACK:
                    return "done"
                again, note = team.check(True)
                if not again or team.left() < 1:
                    return "done"
                back += 1; since = 0; msgs.append({"role": "user", "content": note}); continue
            idle += not long
            if idle >= 3:
                return "idle"
            msgs.append({"role": "user", "content": "Your reply was too long and got cut off. Send one shorter command." if long else "No command found. Send one ```bash block, or only the word DONE when your answer is submitted."}); continue
        idle = 0; log.say(block[0], block[1], use, think, call)
        out = shell(block[1], c["command_seconds"])
        out = out if len(out) <= keep else out[:keep * 3 // 5] + "\n[... cut ...]\n" + out[-keep * 3 // 10:]
        out += "\n(Only your first command block was run.)" if block[2] else ""
        log.result(out); since += 1
        team.steps.append(f"[{block[0]}]\n$ {cut(block[1], 2 * STEP_CHARS)}\n{cut(out, STEP_CHARS)}")
        note = ""
        if since >= CHECK and team.left() > 4:
            since = 0; note = team.check(False)[1]
        msgs.append({"role": "user", "content": "Output:\n" + out + (f"\n\n{note}" if note else "")})
    return "max_turns"


def flat(x):
    return x if isinstance(x, str) else "\n".join(str(i.get("text") or "") for i in x or [] if isinstance(i, dict))


def loop_claude(c, a, log, launch, extra):
    team = Team(c, a, log, launch); p = team.look(REV, "reviewer.md", OPT, PLAN, ())
    prompt, session, back, paid = launch.decode() + "\n" + extra.decode() + (f"\nMessage from the {REV}:\n{p[1]}" if p else ""), None, 0, 0.0

    def on_event(e):
        for i in (e.get("message") or {}).get("content") or [] if e.get("type") in ("assistant", "user") else []:
            if isinstance(i, dict) and i.get("type") == "text":
                team.steps.append(i["text"])
            elif isinstance(i, dict) and i.get("type") == "tool_use":
                q = i.get("input") or {}; team.steps.append(f"$ {i['name']}: " + cut(q.get("command") or json.dumps(q, ensure_ascii=False), 2 * STEP_CHARS))
            elif isinstance(i, dict) and i.get("type") == "tool_result":
                team.steps.append(cut(flat(i.get("content")), STEP_CHARS))
    while team.left() > 1:  # a part that is cut off reports one turn more than its limit
        try:
            session, end = claude_model.optimize(c, prompt, session, min(CHECK, team.left() - 1), log, on_event)
            if end:
                use = claude_model.numbers(end); now = use["usd"]; use["usd"] = max(0.0, now - paid); paid = max(paid, now)  # the price of a continued session is a running total, turns and tokens are not
                log.count(int(end.get("num_turns") or 0), use); log.note("optimizer_part", turns=end.get("num_turns"), end=end.get("subtype"), usage=end.get("usage"), list_price_usd=round(use["usd"], 6))
            claude_model.trouble(end)
        except Stop as e:
            log.note("model_server_error", why=e.args[1]); return e.args[0]
        done = end.get("subtype") == "success"
        if done and back >= SEND_BACK:
            return "done"
        if team.left() < 1:
            break
        again, note = team.check(done)
        if done and not again:
            return "done"
        back += done; prompt = note or "Carry on."
    return "max_turns"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, required=True); ap.add_argument("--prompt-file", type=Path, required=True); ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--max-turns", type=int, required=True); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    c, launch = json.loads(a.config.read_text()), a.prompt_file.read_bytes()
    system = (HERE / "prompts/system.md").read_bytes() + (HERE / "prompts/optimizer_extra.md").read_bytes()
    files = {n: sha((HERE / n).read_bytes()) for n in FILES}
    prints = {"files": files, "harness_code_sha256": sha("".join(f"{h}  {n}\n" for n, h in sorted(files.items())).encode()), "launch_prompt_sha256": sha(launch), "harness_config_sha256": sha(json.dumps({k: v for k, v in c.items() if k not in ("note", "usd_per_million")}, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())}
    log = TeamLog(c["model"], NAME, harness={"name": NAME, "version": VERSION, "fingerprint": prints, "seed": a.seed, "max_turns": a.max_turns, "roles": [OPT, REV, DET], "check_every": CHECK, "send_back": SEND_BACK, "config": c}, price=c["usd_per_million"])
    try:
        why = loop_claude(c, a, log, launch, (HERE / "prompts/optimizer_extra.md").read_bytes()) if c.get("backend") == "claude" else loop(c, a, log, launch, system)
    except Stop as e:  # the spending limit, met by a role without a shell
        log.note("model_server_error", why=e.args[1]); why = e.args[0]
    except BaseException as e:
        log.note("harness_error", why=type(e).__name__); log.end("harness_error"); raise
    log.end(why)


if __name__ == "__main__":
    main()
