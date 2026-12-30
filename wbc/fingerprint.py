"""Which system made a run? Content hashes that say so, taken from the first line of the transcript.

    python -m wbc fingerprint        prints the entry of the harness in this checkout for agents/registry.json

They are written by the harness itself into a file the contributor holds. So they prove that a run claims published code and
settings, word for word; only running it again proves that this code made the run.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "agents"
REGISTRY = AGENTS / "registry.json"
TEAM = AGENTS / "team"
HASHES = ("harness_code_sha256", "harness_config_sha256", "system_prompt_sha256", "launch_prompt_sha256")
LEGACY = dict(zip(HASHES, ("code_sha256", "config_sha256", "system_prompt_sha256", "task_prompt_sha256")))


def canonical(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def config_hash(config: dict) -> str:
    """The settings of a config file; its note and its price are not settings."""
    return canonical({k: v for k, v in config.items() if k not in ("note", "usd_per_million")})


def first_event(transcript: Path) -> dict:
    """The init event, or {} (missing file, crash text instead of a log)."""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as f:
            obj = json.loads(f.readline(1_000_000))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _is_hash(x) -> bool:
    return isinstance(x, str) and len(x) == 64 and not set(x) - set("0123456789abcdef")


def of_run(run_dir: Path) -> dict:
    """The value of run.json `fingerprints`. A harness that writes none (Claude Code, Codex) gets nulls, never a guess."""
    h = first_event(run_dir / "transcript.jsonl").get("harness")
    h = h if isinstance(h, dict) else {}
    fp = h.get("fingerprint") if isinstance(h.get("fingerprint"), dict) else None
    if fp:
        got, form = {k: fp.get(k) for k in HASHES}, "wbc-fp/1"
    elif "code_sha256" in h:                                      # loop-agent 1.0
        got, form = {k: h.get(old) for k, old in LEGACY.items()}, "legacy-1.0"
    else:
        got, form = {}, None
    return {"format": form, "source": "transcript" if form else "version_only", **{k: got.get(k) if _is_hash(got.get(k)) else None for k in HASHES}}


def config_echo_ok(run_dir: Path) -> bool | None:
    """Does the config shown in the log have the hash the log claims? None: nothing to compare."""
    h = first_event(run_dir / "transcript.jsonl").get("harness")
    fp = h.get("fingerprint") if isinstance(h, dict) else None
    if not isinstance(fp, dict) or not isinstance(h.get("config"), dict):
        return None
    return config_hash(h["config"]) == fp.get("harness_config_sha256")


def settings(run_dir: Path) -> dict:
    """Model settings as the harness logged them, in the words of run.json `config`; {} when it logged none."""
    h = first_event(run_dir / "transcript.jsonl").get("harness")
    c = h.get("config") if isinstance(h, dict) and isinstance(h.get("config"), dict) else {}
    body = c.get("body") if isinstance(c.get("body"), dict) else {}
    out = {name: body[key] for name, key in (("temperature", "temperature"), ("top_p", "top_p"), ("max_output_tokens", "max_tokens")) if key in body}
    return out


def max_turns(run_dir: Path) -> int | None:
    """The turn limit the harness logged, or None when its log does not say."""
    h = first_event(run_dir / "transcript.jsonl").get("harness")
    n = h.get("max_turns") if isinstance(h, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def served_models(run_dir: Path) -> set[str]:
    """The model names the server itself gave with its answers (loop-agent 1.1 and later)."""
    out = set()
    try:
        with open(run_dir / "transcript.jsonl", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"served_model"' not in line:
                    continue
                try:
                    call = json.loads(line)["call"]
                    if isinstance(call["served_model"], str):
                        out.add(call["served_model"])
                except (ValueError, LookupError, TypeError, RecursionError):
                    continue
    except OSError:
        pass
    return out


def verified(harness: dict, run_dir: Path) -> str:
    """registered: code and added prompt are a released version in agents/registry.json, with any model and model settings, but the
    released limits. vendor: Claude Code through the benchmark's own adapter, known by the version in its log (Codex: not yet). declared: the
    contributor's word."""
    name, adapter = harness.get("name"), harness.get("adapter")
    if (name, adapter) == ("claude-code", "claude"):
        seen = first_event(run_dir / "transcript.jsonl").get("claude_code_version")
        return "vendor" if seen and seen == harness.get("version") and "__cmd-" not in run_dir.name else "declared"
    try:
        entry = json.loads(REGISTRY.read_text())[name][harness["version"]]
    except (OSError, LookupError, ValueError, TypeError):
        return "declared"
    fp = of_run(run_dir)
    if any(fp[k] != entry[k] for k in ("harness_code_sha256", "system_prompt_sha256")):
        return "declared"
    if fp["harness_config_sha256"] in entry["configs"].values():
        return "registered"
    config = (first_event(run_dir / "transcript.jsonl").get("harness") or {}).get("config")
    limits = isinstance(config, dict) and (config.get("command_seconds"), config.get("output_chars")) == (120, 5000)
    return "registered" if limits and config_echo_ok(run_dir) else "declared"


# What makes a system, for the board. Free words of the contributor that nothing can check (provider, wrapper_commit, parallel_runs)
# are left out: a changed word must not make a new system.
def system_sha256(run: dict, *, released_sha: str) -> str:
    """One id for the same system on every task."""
    cfg, fp = run["config"], run["fingerprints"]
    c = {k: run[k] for k in ("model", "formation", "n_agents", "budget_turns", "budget_tokens", "budget_scope")}
    c |= {"harness": run["harness"], "prompt": "released" if run["prompt_sha256"] == released_sha else run["prompt_sha256"],
          "fingerprints": {k: fp[k] for k in HASHES}} | {k: cfg[k] for k in ("role_prompts_sha256", "prompt_additions", "team_topology", "team_messaging")}
    if not fp["harness_config_sha256"]:                            # else the settings are in that hash
        effort = run["reasoning_effort"]                           # nothing in the log proves it; the board says so
        c |= {"reasoning_effort": None if effort in ("default", "unknown", "none", "") else effort}
    return canonical(c)


def entry() -> dict:
    """What agents/registry.json must hold for the harness in this checkout."""
    import runpy
    import sys
    sys.path.insert(0, str(AGENTS))
    ns = runpy.run_path(str(AGENTS / "loop_agent.py"), run_name="look")
    system = (AGENTS / "prompts/system.md").read_bytes()
    configs = {p.stem: json.loads(p.read_text()) for p in sorted((AGENTS / "configs").glob("*.json"))}
    fp = ns["fingerprint"](AGENTS, {}, system, b"")
    return {ns["NAME"]: {ns["VERSION"]: {"format": fp["format"], "harness_code_sha256": fp["harness_code_sha256"], "system_prompt_sha256": fp["system_prompt_sha256"],
                                        "configs": {n: config_hash(c) for n, c in configs.items()}}}}


def team_entry(code: Path = TEAM) -> dict:
    """The same for the team harness. Its prompts are part of the code hash, so there is no separate hash of an added prompt.
    `code` may be a folder of old/, which holds only the files that were different in that version."""
    src = (code / "team_agent.py").read_text()
    names = ast.literal_eval(re.search(r"(?m)^FILES = (\(.*\))$", src)[1])
    found = re.search(r'(?m)^NAME, VERSION, HERE = "([^"]+)", "([^"]+)"', src)
    at = lambda n: code / n if (code / n).is_file() else TEAM / n
    files = {n: hashlib.sha256(at(n).read_bytes()).hexdigest() for n in names}
    return {found[1]: {found[2]: {"format": "wbc-fp/1", "harness_code_sha256": hashlib.sha256("".join(f"{h}  {n}\n" for n, h in sorted(files.items())).encode()).hexdigest(),
                                  "system_prompt_sha256": None}}}


def all_entries() -> dict:
    return {**entry(), **team_entry()}
