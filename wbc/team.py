"""Teams: who did what, read from the log of a run (contract sections 1, 2 and 2b).

A team harness may write one transcript.jsonl for all its agents. Then every line names its `agent_id` and `role`, a message between
agents is a `message` event, the first line lists the `roles`, and the last event holds turns and tokens per role in `by_role`.
Any other harness puts one file per agent and `messages.jsonl` into `agents/`.
How the team is built (formation, topology, messaging, which text belongs to which role) comes from agents/registry.json for a
released harness, else from meta.json. It is never guessed.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import fingerprint

TOKENS = {"input": "input_tokens", "cache_write": "cache_creation_input_tokens", "cache_read": "cache_read_input_tokens", "output": "output_tokens"}


def _lines(transcript: Path):
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(e, dict):
                yield e


def read(run_dir: Path) -> dict | None:
    """What the log says about a team, or None when its first line lists no roles or only one.
    {"agents": [{"agent_id", "role", "turns_used", "tokens_used"}], "tools", "claude_code", "untagged", "counted"}"""
    log = run_dir / "transcript.jsonl"
    h = fingerprint.first_event(log).get("harness")
    roles = h.get("roles") if isinstance(h, dict) else None
    if not isinstance(roles, list) or len(roles) < 2 or not all(isinstance(r, str) and r for r in roles) or len(set(roles)) != len(roles):
        return None
    ids, tools, claude, untagged, end = {}, set(), set(), 0, {}
    for e in _lines(log):
        end = e
        role, agent = e.get("role"), e.get("agent_id")
        if role in roles and isinstance(agent, str) and agent:
            ids.setdefault(role, agent)
            untagged += ids[role] != agent
        else:
            untagged += 1
        if e.get("subtype") == "init":
            tools |= {str(t) for t in e.get("tools") or []}
            if e.get("claude_code_version"):
                claude.add(str(e["claude_code_version"]))
    by = end.get("by_role") if end.get("type") == "result" else None
    counted = isinstance(by, dict) and set(by) == set(roles) and all(isinstance(x, dict) for x in by.values())
    agents = [{"agent_id": ids.get(r, r.replace(" ", "-")), "role": r, "turns_used": int(by[r].get("turns") or 0) if counted else None,
               "tokens_used": {k: int(by[r].get(name) or 0) if counted else 0 for k, name in TOKENS.items()}} for r in roles]
    return {"agents": agents, "tools": sorted(tools), "claude_code": sorted(claude), "untagged": untagged, "counted": counted}


def design(harness: dict, run_dir: Path) -> dict | None:
    """How a released team harness is built, and the hash of every role's text as the log gives it. None: not in the registry."""
    try:
        entry = json.loads(fingerprint.REGISTRY.read_text())[harness["name"]][harness["version"]]
        d = entry["team"]
        fp = fingerprint.first_event(run_dir / "transcript.jsonl")["harness"]["fingerprint"]
        if fp["harness_code_sha256"] != entry["harness_code_sha256"]:
            return None
        return {"formation": d["formation"], "team_topology": d["team_topology"], "team_messaging": d["team_messaging"],
                "role_prompts_sha256": {role: fp["files"][name] for role, name in d["role_prompts"].items()}}
    except (OSError, LookupError, ValueError, TypeError):
        return None


def problems(run: dict, run_dir: Path) -> list[str]:
    """What run.json says about its agents against what the files show. Empty for a single agent whose log shows no team."""
    seen, out = read(run_dir), []
    if seen is None:
        if run["n_agents"] == 1:
            return []
        have = {p.name for p in (run_dir / "agents").glob("*.jsonl")} if (run_dir / "agents").is_dir() else set()
        missing = [n for n in [f"{a['agent_id']}.jsonl" for a in run["agents"]] + ["messages.jsonl"] if n not in have]
        return [f"a team needs a log that names its roles, or agents/ with one file per agent and messages.jsonl; missing: {missing[:4]}"] if missing else []
    if run["n_agents"] != len(seen["agents"]):
        return [f"the log shows {len(seen['agents'])} agents, run.json says {run['n_agents']}"]
    for a, b in zip(run["agents"], seen["agents"]):
        diff = [k for k in b if a[k] != b[k]]
        if diff:
            out.append(f"agent {b['agent_id']!r}: {diff} differ from the log")
    if seen["untagged"]:
        out.append(f"{seen['untagged']} line(s) of the log do not say which agent wrote them")
    if run["formation"] == "single" or run["config"]["team_topology"] == "single":
        out.append("the log shows a team, run.json says single")
    d = design(run["harness"], run_dir)
    if d and (run["formation"] != d["formation"] or any(run["config"][k] != d[k] for k in ("team_topology", "team_messaging", "role_prompts_sha256"))):
        out.append("formation, topology, messaging or role prompts differ from agents/registry.json")
    return out
