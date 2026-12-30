"""The 13 experiment design axes (contract section 5), the config hash (2b), the kind rules (7)
and the completeness level (6). Pure functions over a run dict and the benchmark's task facts.

Axis A (target) and L (start) are not in the benchmark's task classes. They are set here from
docs/tasks.md of commit 8b6c717 by these rules, which the maintainer may overrule:
  report submission -> A read, L pretrained;  "from zero" tasks (TR04-GAME, TR04-GO) -> A scratch, L zero;
  TR05-DEAD (planted dead neurons) -> A repair, L damaged;  everything else -> A edit, L pretrained.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import FIXED_TURNS, PAPER_COMMIT

AXES = tuple("ABCDEFGHIJKLM")
# Keys of the full config that sit at the top level of run.json (the diamond fields, contract 2).
DIAMOND_TOP = ("formation", "n_agents", "model", "reasoning_effort", "provider", "harness", "wrapper_commit",
               "subject_seed", "level", "condition", "code_commit", "prompt_sha256", "budget_turns",
               "budget_tokens", "budget_wall_seconds", "budget_scope")
CONFIG_KEYS = ("temperature", "top_p", "sampling_seed", "max_output_tokens", "system_prompt_sha256",
               "role_prompts_sha256", "prompt_additions", "tools", "tools_changed", "harness_variant",
               "team_topology", "team_messaging", "feedback_limit", "parallel_runs")
MODEL_SETTINGS = ("temperature", "top_p", "sampling_seed", "max_output_tokens")
NETWORK_TOOLS = ("WebFetch", "WebSearch")
CHANGEABLE = ("B", "C", "D", "F", "G", "M", "model_settings")
# Which axis a config field belongs to, for the field an experiment names.
FIELD_AXIS = {"condition": "C", "config.feedback_limit": "C", "config.tools": "D", "config.tools_changed": "D", "config.harness_variant": "D",
              "budget_turns": "F", "budget_tokens": "F", "config.team_topology": "G", "formation": "G", "n_agents": "G", "config.team_messaging": "G",
              "prompt_sha256": "M", "config.prompt_additions": "M", "config.system_prompt_sha256": "M", "config.role_prompts_sha256": "M",
              **{f"config.{k}": "model_settings" for k in MODEL_SETTINGS}}
# What may change by necessity with an axis (follows_from): field -> axis letters. Anything else is a second factor.
MAY_FOLLOW = {
    "C": {"condition": "C", "config.feedback_limit": "C"},
    "D": {"config.tools": "D", "config.tools_changed": "D", "config.harness_variant": "D"},
    "G": {"n_agents": "G", "formation": "G", "config.team_messaging": "G", "config.role_prompts_sha256": "GM"},
    "M": {"prompt_sha256": "M", "config.prompt_additions": "ME", "config.system_prompt_sha256": "M", "config.role_prompts_sha256": "M"},
}
# The 13 axes in words, as column names of the dataset table.
AXIS_NAMES = {"A": "target", "B": "author", "C": "feedback", "D": "tools", "E": "knowledge", "F": "budget", "G": "team", "H": "training",
              "I": "test", "J": "repeats", "K": "released", "L": "start", "M": "prompt"}
FIXED_AXES = {"B": "llm", "H": "forbidden", "I": "hidden", "J": "CI", "L": None}


def task_start(task_id: str, submission: str) -> tuple[str, str]:
    """(A target, L start) for a task, by the rules in the module docstring."""
    if submission == "report":
        return "read", "pretrained"
    if task_id.startswith(("TR04-GAME-", "TR04-GO-")):
        return "scratch", "zero"
    if task_id.startswith("TR05-DEAD-"):
        return "repair", "damaged"
    return "edit", "pretrained"


def full_config(run: dict) -> dict:
    """The full config (contract 2b) as one dict: the diamond fields plus the config object."""
    return {k: run[k] for k in DIAMOND_TOP} | {"config": run["config"]}


def config_sha256(run: dict) -> str:
    data = json.dumps(full_config(run), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def flatten(run: dict) -> dict:
    """Flat map of every compared field: top-level diamond names and 'config.<key>' (extra keys included)."""
    out = {k: run[k] for k in DIAMOND_TOP}
    cfg = run["config"]
    for k, v in cfg.items():
        if k == "extra":
            for name, value in v.items():
                out[f"config.{name}"] = value
        else:
            out[f"config.{k}"] = v
    return out


def derive_axes(run: dict, *, task_id: str, submission: str, released_sha: str, completeness: str,
                repeats: int) -> dict:
    """The 13 axes of a run, from its config and the completeness level."""
    cfg = run["config"]
    a, l = task_start(task_id, submission)
    g = cfg["team_topology"] if run["n_agents"] > 1 else "single"
    tools = cfg["tools"]
    if not tools:
        d = "none"
    elif any(t in NETWORK_TOOLS for t in tools):
        d = "full"
    else:
        d = "sandbox"
    addition = cfg["prompt_additions"]
    e = {"hints": "hint", "examples": "data"}.get(addition, "spec")
    if cfg["role_prompts_sha256"] is not None:
        m = "role prompts"
    elif addition in ("hints", "examples"):
        m = addition
    elif addition == "reworded" or run["prompt_sha256"] != released_sha:
        m = "task text"
    elif cfg["system_prompt_sha256"] != "harness_default":
        m = "system prompt"
    else:
        m = "paper prompt"
    fl = cfg["feedback_limit"]
    c = "k runs" if (fl["n_forward"] or fl["n_probe"]) else "none"
    f: list[str] = []
    if run["budget_turns"] is not None:
        f.append("turns")
    if run["budget_wall_seconds"] is not None:
        f.append("time")
    if run["budget_tokens"] is not None:
        f.append("tokens")
    if not f:
        f = ["none"]
    k = {"L3": ["code", "weights", "logs", "scores"], "L2": ["code", "weights", "scores"],
         "L1": ["logs", "scores"]}.get(completeness, "none")
    return {
        "A": a, "B": "llm", "C": c, "D": d, "E": e, "F": f, "G": g, "H": "forbidden", "I": "hidden",
        "J": "CI" if repeats >= 3 else "none", "K": k, "L": l, "M": m,
    }


def axis_values(run: dict) -> dict[str, list[str]]:
    """The axes of a packed run as lists of words, the same shape for all of them. Empty for a run without them."""
    axes = run.get("axes") or {}
    return {a: [str(v) for v in (axes[a] if isinstance(axes[a], list) else [axes[a]])] for a in AXES if axes.get(a) is not None}


def changed(run: dict, *, axes: dict, task_wall: int, task_feedback: dict) -> list[str]:
    """Which changeable axes (B, C, D, F, G, M, model_settings) differ from the fixed setup."""
    out: list[str] = []
    cfg = run["config"]
    if run["condition"] != "full" or cfg["feedback_limit"] != task_feedback:
        out.append("C")
    if axes["D"] != "sandbox" or cfg["tools_changed"] != "none" or cfg["harness_variant"] != "stock":
        out.append("D")
    if run["budget_turns"] != FIXED_TURNS or run["budget_tokens"] is not None or \
            run["budget_wall_seconds"] != task_wall:
        out.append("F")
    if run["n_agents"] != 1 or cfg["team_topology"] != "single":
        out.append("G")
    if axes["M"] != "paper prompt":
        out.append("M")
    # a custom agent has to choose its own sampling settings: they are part of the system, not a deviation
    if run["harness"]["adapter"] != "cmd" and any(cfg[k] not in ("not_settable", "harness_default") for k in MODEL_SETTINGS):
        out.append("model_settings")
    return out


def experiment_axes(exp: dict) -> set[str]:
    """The axes a plan may move: the declared one, and those of the fields that follow from it by necessity."""
    axis, may = exp.get("axis_changed"), MAY_FOLLOW.get(exp.get("axis_changed"), {})
    follows = [f for f in exp.get("follows_from") or [] if isinstance(f, dict)]
    return {axis} | {f["axis"] for f in follows if f.get("axis") and f["axis"] in may.get(f.get("field"), "")}


def recompute_kind(run: dict, *, changes: list[str], experiment: dict | None) -> str:
    """fixed, experiment or test (contract section 7), for the fixed setup's own rules.

    `experiment` is the plan (experiment.json) this run belongs to. Its baseline runs change nothing and are part of the experiment.

    Rejections (H, I, full network, sandbox off) are not decided here: they are checks.
    """
    if run["level"] is not None or run["subject_seed"] != 0 or run["code_commit"] != PAPER_COMMIT:
        return "test"
    if run["n_agents"] > 1 and run["budget_scope"] == "per_agent":
        return "test"
    if run["n_agents"] > 1 and run["budget_turns"] is not None and run["turns_used"] > run["budget_turns"]:
        return "test"
    if experiment:
        return "experiment" if set(changes) <= experiment_axes(experiment) else "test"
    return "test" if changes else "fixed"


def completeness_level(run_dir: Path) -> str:
    """L0 to L3 from the files present (contract 6). A missing file lowers the level."""
    def has(name: str) -> bool:
        return (run_dir / name).is_file()
    level = "L0"
    if has("result.json") and has("ledger.jsonl"):
        level = "L1"
        try:
            res = json.loads((run_dir / "result.json").read_text())
        except ValueError:
            return "L1"
        empty = not (run_dir / "submission").exists() and res.get("valid") is False and has("transcript.jsonl")  # nothing handed in: a real 0
        offline = res.get("agent") == "cmd" and res.get("egress_denied") == 0  # the benchmark writes no egress.jsonl for an agent with a local model only
        if (run_dir / "submission" / "submission.json").is_file() or empty:
            level = "L2"
            if all(has(n) for n in ("transcript.jsonl", "audit.json", "candidates.jsonl")) and (has("egress.jsonl") or offline):
                level = "L3"
    return level


def files_manifest(run_dir: Path) -> dict[str, dict]:
    """{relative path: {sha256, bytes}} for every file in a run folder except run.json."""
    from .redact import sha256_file
    out: dict[str, dict] = {}
    for p in sorted(run_dir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(run_dir).as_posix()
            if rel == "run.json":
                continue
            out[rel] = {"sha256": sha256_file(p), "bytes": p.stat().st_size}
    return out
