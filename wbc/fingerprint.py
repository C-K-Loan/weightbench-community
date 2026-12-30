"""Which system made a run? Content hashes that say so, taken from the first line of the transcript.

    python -m wbc fingerprint        prints the entry of the harness in this checkout for agents/registry.json

They are written by the harness itself into a file the contributor holds. So they prove that a run claims published code and
settings, word for word; only running it again proves that this code made the run.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "agents"
REGISTRY = AGENTS / "registry.json"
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


def served_models(run_dir: Path) -> set[str]:
    """The model names the server itself gave with its answers (loop-agent 1.1 and later)."""
    out = set()
    try:
        with open(run_dir / "transcript.jsonl", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"served_model"' in line:
                    call = json.loads(line).get("call")
                    if isinstance(call, dict) and isinstance(call.get("served_model"), str):
                        out.add(call["served_model"])
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return out


def verified(harness: dict, fp: dict) -> str:
    """registered: code, config and added prompt are a released version in agents/registry.json. vendor: a built-in agent, known by
    its version only. declared: the contributor's word."""
    if harness.get("adapter") in ("claude", "codex"):
        return "vendor"
    try:
        entry = json.loads(REGISTRY.read_text())[harness["name"]][harness["version"]]
    except (OSError, KeyError, ValueError, TypeError):
        return "declared"
    same = (fp.get("harness_code_sha256") == entry["harness_code_sha256"] and fp.get("system_prompt_sha256") == entry["system_prompt_sha256"]
            and fp.get("harness_config_sha256") in entry["configs"].values())
    return "registered" if same else "declared"


def system_sha256(run: dict, *, released_sha: str, task_wall: float, task_feedback: dict) -> str:
    """One id for the same system on every task: the full config, with what belongs to the task or the repeat taken out."""
    from .axes import full_config
    c = full_config(run)
    c["config"] = dict(c["config"])
    if c["prompt_sha256"] == released_sha:
        c["prompt_sha256"] = "released"
    if c["budget_wall_seconds"] == task_wall:
        c["budget_wall_seconds"] = "task_default"
    if c["config"].get("feedback_limit") == task_feedback:
        c["config"]["feedback_limit"] = "task_default"
    if c["config"].get("sampling_seed") in (run["seed"], "same_as_sample"):
        c["config"]["sampling_seed"] = "sample"
    fp = run.get("fingerprints") or {}
    if fp.get("harness_code_sha256"):
        c.pop("wrapper_commit", None)                              # the code itself says more than a commit
    c["fingerprints"] = {k: fp.get(k) for k in HASHES}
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
