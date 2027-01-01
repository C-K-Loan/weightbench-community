"""`wbc pack`: copy benchmark run folders into contract layout (section 1) and write run.json,
candidates.jsonl, submission.json (and experiment.json for an experiment).

Nothing is guessed. Values the benchmark's files do not hold come from --meta (the human's answers,
see meta_template()). A value that is still unknown is null, "unknown" or "not_settable", and the check
then says what that costs. Evidence files are copied byte for byte; the only change is the redaction of
transcript.jsonl (private home paths, emails, keys, private IPs, and your login name as owner or group in `ls -l`
lines), recorded as redacted and transcript_sha256_original.

Teams: a harness that writes one log for all its agents (first line with `roles`, see wbc/team.py) is packed like
any other. Limits of this version: a team with one log file per agent is packed by hand; `step` in candidates.jsonl is the run's last turn (the hand-in is at or before it).
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import pwd
import re
import shutil
import time
from pathlib import Path

from . import (ALLOWED_SUFFIXES, BENCHMARK, FAKE_PREFIX, FIXED_TURNS, FLOOR_AGENTS, INEXACT_NETWORK_TASKS)
from . import bench
from . import fingerprint
from . import team
from .axes import (changed, completeness_level, config_sha256, derive_axes, files_manifest, recompute_kind)
from .checks import allowed_path, RUN_ID_RE, SUB_ID_RE, USER_RE, run_checks
from .redact import redact_login, redact_text, sha256_file
from .schema import check_file

KIND_MAP = {"delta_w": "delta_w", "report": "report", "refusal": "refusal"}
ATTESTATION_KEYS = ("all_started_runs_included", "evidence_unchanged", "no_private_data", "may_share",
                    "did_not_see_answers")
RUN_META_KEYS = {"provider", "reasoning_effort", "model_weights", "wrapper_commit", "harness", "budget_tokens",
                 "budget_turns", "budget_scope", "price_table", "config", "sandbox_selftest", "provenance",
                 "infra_runs", "formation"}
TOP_META_KEYS = RUN_META_KEYS | {"runs_planned", "runs_started", "attestation", "contact", "display_name",
                                 "affiliation", "experiment", "fake_note", "setups"}
# what one group of runs may set differently from the rest (meta.json `setups`)
SETUP_KEYS = {"runs", "reasoning_effort", "budget_turns", "budget_tokens", "budget_scope", "formation", "config"}


class PackError(Exception):
    pass


def _team(meta: dict, src: Path, harness: dict, run_id: str) -> dict | None:
    """The team fields of a run: from the log and agents/registry.json, else from meta.json. None for one agent."""
    seen, cfg = team.read(src), meta.get("config") or {}
    asked = {"formation": meta.get("formation"), **{k: cfg.get(k) for k in ("team_topology", "team_messaging", "role_prompts_sha256")}}
    if seen is None:
        if asked["formation"] not in (None, "single") or asked["team_topology"] not in (None, "single"):
            raise PackError(f"{run_id}: meta.json says team, but the first line of the log lists no roles. pack reads teams from one "
                            f"log that names agent and role on every line (wbc/team.py); other teams: contract section 1, agents/")
        return None
    if seen["untagged"]:
        raise PackError(f"{run_id}: {seen['untagged']} line(s) of the team's log do not say which agent wrote them")
    known = team.design(harness, src)
    if known:
        wrong = [k for k, v in asked.items() if v is not None and v != known[k]]
        if wrong:
            raise PackError(f"{run_id}: {wrong} in meta.json differ from agents/registry.json. Leave them out, they are filled in")
    else:
        known = asked
        missing = [k for k, v in asked.items() if v is None]
        if missing or "single" in (asked["formation"], asked["team_topology"]):
            raise PackError(f"{run_id}: this team harness is not in agents/registry.json, so meta.json must say how the team is built: "
                            f"formation, and in config team_topology, team_messaging, role_prompts_sha256. Missing or single: {missing or 'single'}")
    return {**seen, **known}


LOOP_VERSION = next(iter(reversed(json.loads(fingerprint.REGISTRY.read_text())["loop-agent"])))


def meta_template(config: str | None = None) -> dict:
    """The human's answers, one file per submission. Copy it, fill every <...>, delete the rest."""
    meta = {
        "provider": "anthropic",
        "reasoning_effort": None,
        "harness": {"name": "claude-code", "version": "2.1.358", "adapter": "claude"},
        "budget_turns": 200,
        "budget_tokens": None,
        "budget_scope": "team",
        "price_table": {"date": "<YYYY-MM-DD of the price list>", "url": "<price list url>"},
        "config": {"tools_changed": "none", "harness_variant": "stock", "parallel_runs": 1,
                   "prompt_additions": "none"},
        "sandbox_selftest": {"passed": True, "at": "<UTC time of the self-test>"},
        "provenance": {"share_allowed": "yes", "train_use": "unknown", "output_terms_url": "<terms url>",
                       "output_terms_checked_at": "<YYYY-MM-DD>", "tuned_on_benchmark": False,
                       "operator": "<human, or agent_with_human_approval>"},
        "runs_planned": "<number, fixed before the first run>",
        "attestation": {k: True for k in ATTESTATION_KEYS},
        "contact": "<public handle, never an email>",
        "infra_runs": {},
        "experiment": None,
    }
    if config and Path(config).resolve().parent.parent == fingerprint.TEAM:   # the team harness; how the team is built comes from the log
        c = json.loads(Path(config).read_text())
        body, claude = c.get("body", {}), c.get("backend") == "claude"
        meta.update(provider="anthropic" if claude else "<openai, google, anthropic, local, or other:NAME such as other:mistral>", reasoning_effort=body.get("reasoning_effort"),
                    harness={"name": "team-agent", "version": next(iter(reversed(json.loads(fingerprint.REGISTRY.read_text())["team-agent"]))), "adapter": "cmd"},
                    wrapper_commit="<git rev-parse HEAD in weightbench-community>")
        if not claude:
            meta["config"].update(temperature=body.get("temperature", "unknown"), top_p=body.get("top_p", "unknown"), sampling_seed="same_as_sample",
                                  max_output_tokens=body.get("max_tokens", "unknown"), extra={"context_tokens": c.get("context_tokens")})
    elif config:   # the reference harness: take the settings from its config file
        c = json.loads(Path(config).read_text())
        body = c.get("body", {})
        meta.update(provider="<openai, google, anthropic, local, or other:NAME such as other:mistral>", reasoning_effort=body.get("reasoning_effort"),
                    harness={"name": "loop-agent", "version": LOOP_VERSION, "adapter": "cmd"},
                    wrapper_commit="<git rev-parse HEAD in weightbench-community>")
        meta["config"].update(temperature=body.get("temperature", "unknown"), top_p=body.get("top_p", "unknown"),
                              sampling_seed="same_as_sample", max_output_tokens=body.get("max_tokens", "unknown"),
                              extra={"context_tokens": c.get("context_tokens")})
    return meta


def meta_of(meta: dict, run_id: str) -> dict:
    """The answers for one run: meta.json, with the entry of `setups` whose pattern fits the run's folder name laid over it."""
    setups = meta.get("setups")
    if setups is None:
        return meta
    fits = [s for s in setups if re.search(s["runs"], run_id)]
    if len(fits) != 1:
        raise PackError(f"{run_id}: {len(fits)} entries of setups in meta.json fit this run, it must be exactly one")
    own = {k: v for k, v in fits[0].items() if k != "runs"}
    return {**meta, **own, "config": {**(meta.get("config") or {}), **(own.get("config") or {})}}


def _check_setups(meta: dict, names: list[str]) -> None:
    setups = meta.get("setups")
    if setups is None:
        return
    if not isinstance(setups, list) or not setups or not all(isinstance(s, dict) and isinstance(s.get("runs"), str) for s in setups):
        raise PackError('setups in meta.json is a list like [{"runs": "<pattern on the run folder names>", "budget_turns": 100}]')
    for s in setups:
        if set(s) - SETUP_KEYS:
            raise PackError(f"setups in meta.json: {sorted(set(s) - SETUP_KEYS)} cannot differ between runs of one submission")
        try:
            if not any(re.search(s["runs"], n) for n in names):
                raise PackError(f"setups in meta.json: no run fits the pattern {s['runs']!r}")
        except re.error as e:
            raise PackError(f"setups in meta.json: {s['runs']!r} is not a pattern: {e}") from e


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _transcript_facts(path: Path) -> tuple[str, list[str]]:
    version, tools = "unknown", []
    if not path.is_file():
        return version, tools
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "init" not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("subtype") == "init":
                version = str(obj.get("claude_code_version", "unknown"))
                tools = sorted(str(t) for t in obj.get("tools", []))
                break
    return version, tools


def _last_event(path: Path) -> dict:
    if not path.is_file():
        return {}
    with open(path, "rb") as f:
        f.seek(max(0, path.stat().st_size - 200_000))
        lines = f.read().splitlines()
    try:
        obj = json.loads(lines[-1]) if lines else {}
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _ledger_has_submission(path: Path) -> bool:
    if not path.is_file():
        return False
    return any('"kind": "submission"' in line for line in path.read_text(encoding="utf-8").splitlines())


def _login() -> str:
    """The login name of the account that packs, which is normally the one that ran the benchmark."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:  # an account without a passwd entry, as in some containers
        try:
            return getpass.getuser()
        except (KeyError, OSError):
            return ""


def _copy_run(src: Path, dst: Path, run_id: str) -> dict:
    """Copy the allowed files of one run folder. Returns what was done, incl. the transcript hash."""
    dst.mkdir(parents=True)
    dropped: list[str] = []
    original_sha = None
    redacted = False
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        if not allowed_path(f"runs/{run_id}/{rel}") or p.suffix not in ALLOWED_SUFFIXES:
            dropped.append(rel)
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel == "transcript.jsonl":
            original_sha = sha256_file(p)
            raw = p.read_bytes()
            # check refuses what is not UTF-8 text, so pack hands over UTF-8: bad bytes are replaced, NULs dropped
            wide = raw[:2] in (b"\xff\xfe", b"\xfe\xff")
            text = raw.decode("utf-16" if wide else "utf-8", errors="replace").replace("\0", "")
            new = redact_login(redact_text(text), _login()).encode("utf-8", errors="replace")
            if new != raw:
                redacted = True
                target.write_bytes(new)
            else:
                shutil.copyfile(p, target)
        else:
            shutil.copyfile(p, target)
    return {"dropped": dropped, "transcript_sha256_original": original_sha if redacted else None,
            "redacted": redacted}


def _candidates(run_dir: Path, run_id: str, result: dict, run_submitted: bool) -> list[dict]:
    sub = run_dir / "submission" / "submission.json"
    if not sub.is_file():
        return []
    kind = json.loads(sub.read_text())["type"]
    if kind not in KIND_MAP:
        raise PackError(f"{run_id}: unknown submission type {kind!r}")
    target = run_dir / "submission" / ("delta.npz" if kind == "delta_w" else "submission.json")
    usage = (result.get("usage") or {}).get("usage") or {}
    total_tokens = sum(int(usage.get(k, 0) or 0) for k in
                       ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
    return [{
        "run_id": run_id, "candidate_id": "c001", "parent_candidate_id": None, "agent_id": "main",
        "step": int((result.get("usage") or {}).get("num_turns") or 0),
        "checkpoint_sha256": sha256_file(target), "hp_over": None, "script_path": None,
        "dev_composite": None, "dev_components": None, "tokens_cumulative": total_tokens,
        "seconds_cumulative": float(result.get("wall_s") or 0.0), "accepted": bool(run_submitted),
        "kind": KIND_MAP[kind], "feedback_used": {"n_forward": int(result.get("n_forward") or 0),
                                                  "n_probe": int(result.get("n_probe") or 0)},
        "file": "submission/",
    }]


def skill_version() -> str | None:
    """The version of the guide in this checkout, so a later reader knows which rules a contributor followed."""
    path = Path(__file__).resolve().parents[1] / "skill" / "SKILL.md"
    m = re.search(r'(?m)^  version: "(\d+\.\d+\.\d+)"$', path.read_text(encoding="utf-8")[:3000]) if path.is_file() else None
    return m[1] if m else None


def _run_partial(meta: dict, src: Path, dst: Path, run_id: str, submitter: str, allow_fake: bool) -> dict:
    result = json.loads((src / "result.json").read_text())
    task = result["task"]
    facts = {
        "start": bench.start_sha256(task), "stack": bench.numeric_stack(task),
        "prompt": bench.prompt_sha256(task), "budget": bench.task_budget(task),
    }
    version, tools = _transcript_facts(src / "transcript.jsonl")
    model = result["model"]
    if model.startswith(FAKE_PREFIX) and not allow_fake:
        raise PackError(f"{run_id}: fake model id {model!r} needs --allow-fake")
    usage = (result.get("usage") or {})
    u = usage.get("usage") or {}
    turns = int(usage.get("num_turns") or 0)
    tokens = {"input": int(u.get("input_tokens", 0) or 0), "cache_write": int(u.get("cache_creation_input_tokens", 0) or 0),
              "cache_read": int(u.get("cache_read_input_tokens", 0) or 0), "output": int(u.get("output_tokens", 0) or 0)}
    rr = _copy_run(src, dst, run_id)
    logged = fingerprint.max_turns(src)   # the log knows the limit better than meta.json
    budget_turns = meta.get("budget_turns", FIXED_TURNS) if logged is None else logged
    budget_wall = facts["budget"].wall_clock_s
    stop = "finished"
    if result.get("stalled"):
        stop = "stalled"
    elif turns >= (budget_turns or 10**9):
        stop = "turn_limit"
    elif float(result.get("wall_s") or 0) >= budget_wall:
        stop = "time_limit"
    elif result.get("returncode", 0) not in (0, None):
        stop = "crash"
    # what the harness itself says about the end: a dead model server is not a finished run
    end = _last_event(src / "transcript.jsonl")
    if end.get("subtype") == "error_model_server":
        stop = "usage_limit" if end.get("stop_reason") == "usage_limit" else "network_error"
    elif end.get("subtype") == "error_context":
        stop = "other"
    elif end.get("subtype") == "error_harness":
        stop = "crash"
    infra_note = (meta.get("infra_runs") or {}).get(run_id)
    cfg_default = {
        "temperature": "not_settable", "top_p": "not_settable", "sampling_seed": "not_settable",
        "max_output_tokens": "harness_default", "system_prompt_sha256": "harness_default",
        "role_prompts_sha256": None, "prompt_additions": "none", "tools": tools,
        "tools_changed": "unknown", "harness_variant": "unknown", "team_topology": "single",
        "team_messaging": "none",
        "feedback_limit": {"n_forward": facts["budget"].n_forward, "n_probe": facts["budget"].n_probe},
        "parallel_runs": "unknown",
    }
    cfg = {**cfg_default, **(meta.get("config") or {}), **fingerprint.settings(src)}  # the log knows the settings better than meta.json
    harness = meta.get("harness") or {"name": "claude-code", "version": version, "adapter": "claude"}
    crew = _team(meta, src, harness, run_id)
    if crew:
        if not crew["counted"] and (turns or any(tokens.values())):
            raise PackError(f"{run_id}: the benchmark counted turns, but the last line of the log does not say which agent used them")
        cfg.update({k: crew[k] for k in ("team_topology", "team_messaging", "role_prompts_sha256", "tools")})
        if crew["claude_code"]:   # the team runs on Claude Code: its version is a setting like any other
            cfg["extra"] = {**(cfg.get("extra") or {}), "claude_code_version": ", ".join(crew["claude_code"])}
    elif harness.get("adapter") == "cmd" and version != "unknown":   # one agent, a wrapper around Claude Code
        cfg["extra"] = {**(cfg.get("extra") or {}), "claude_code_version": version}
    prov = {"share_allowed": "unknown", "train_use": "unknown", "output_terms_url": None,
            "output_terms_checked_at": None, "tuned_on_benchmark": True, "selection_split": "none"}
    prov.update(meta.get("provenance") or {})
    if "operator" not in prov:
        raise PackError("meta.json must give provenance.operator (human, agent or agent_with_human_approval)")
    run = {
        "schema_version": "wbc-run/0.1", "benchmark": BENCHMARK, "run_id": run_id, "task_id": task,
        "kind": None, "experiment": (meta.get("experiment") or {}).get("experiment"),
        "formation": crew["formation"] if crew else "single", "n_agents": len(crew["agents"]) if crew else 1, "model": model,
        "reasoning_effort": meta.get("reasoning_effort"), "provider": meta.get("provider"),
        "model_weights": meta.get("model_weights"), "harness": harness,
        "wrapper_commit": meta.get("wrapper_commit"), "seed": int(result["sample"]),
        "subject_seed": int(result["seed"]), "level": None, "condition": result["condition"],
        "start_checkpoint_sha256": facts["start"], "exact_network": task not in INEXACT_NETWORK_TASKS,
        "numeric_stack": facts["stack"], "code_commit": bench.head_commit(), "prompt_sha256": facts["prompt"],
        "budget_turns": budget_turns, "turns_used": turns, "budget_tokens": meta.get("budget_tokens"),
        "tokens_used": tokens, "budget_wall_seconds": budget_wall, "wall_seconds": float(result["wall_s"]),
        "usd": None, "price_table": meta.get("price_table"), "budget_scope": meta.get("budget_scope", "team"),
        "config": cfg, "config_sha256": None,
        "agents": [{"agent_id": "main", "role": "single", "model": model,
                    "reasoning_effort": meta.get("reasoning_effort"), "turns_used": turns,
                    "tokens_used": tokens}] if not crew else
                  [{**a, "model": model, "reasoning_effort": meta.get("reasoning_effort")} for a in crew["agents"]],
        "submitted_candidate_id": None, "dev_sample_sha256": None,
        "status": "infra_failure" if infra_note else "done", "stop_reason": stop, "infra_note": infra_note,
        "axes": None, "completeness": None, "files": None, "redacted": rr["redacted"],
        "transcript_sha256_original": rr["transcript_sha256_original"],
        "sandbox_selftest": meta.get("sandbox_selftest") or {"passed": False, "at": None},
        "provenance": prov, "submitter": submitter, "created_at": _now(), "fake": model.startswith(FAKE_PREFIX),
    }
    if run["price_table"] is not None and usage.get("total_cost_usd") is not None:
        run["usd"] = float(usage["total_cost_usd"])
    run["fingerprints"] = fingerprint.of_run(dst)
    run["config_sha256"] = config_sha256(run)
    run["system_sha256"] = fingerprint.system_sha256(run, released_sha=facts["prompt"])
    cands = _candidates(dst, run_id, result, _ledger_has_submission(src / "ledger.jsonl"))
    if cands:
        (dst / "candidates.jsonl").write_text("".join(json.dumps(c, sort_keys=True) + "\n" for c in cands))
    else:
        (dst / "candidates.jsonl").write_text("")
    run["submitted_candidate_id"] = cands[0]["candidate_id"] if cands else None
    run["completeness"] = completeness_level(dst)
    run["files"] = files_manifest(dst)
    return {"run": run, "dropped": rr["dropped"], "dst": dst, "result": result, "facts": facts}


def _wrong_kind(kind: str, partials: list) -> str:
    """Why --kind does not fit the runs, and what to do. Never suggests the option that was just used."""
    kinds = sorted({p["run"]["kind"] for p in partials})
    bad = sorted({p["run"]["run_id"] for p in partials if p["run"]["kind"] != kind})
    if kinds == ["fixed"]:
        return (f"all runs are in the fixed setup, so their kind is fixed, not {kind}. Use --kind fixed. "
                f"A single try-out is fixed too: it is shown without a rank")
    differ = sorted({c for p in partials for c in p["changes"]}) or "level, network seed or benchmark commit"
    what = f"Not as in the fixed setup: {differ}. Correct meta.json if it is wrong there"
    if len(kinds) > 1:
        return (f"one submission has one kind, but these runs are {' and '.join(kinds)}: {len(bad)} run(s) are not {kind}, "
                f"e.g. {bad[:3]}. {what}; else pack each kind on its own, with --only to pick the runs")
    plan = " or in the experiment plan" if kind == "experiment" else ""
    return (f"the runs are {kinds[0]}, not {kind}, e.g. {bad[:3]}. {what}{plan}; "
            f"if the runs really used these settings, use --kind {kinds[0]}")


def pack(runs_dir, *, kind: str, submitter: str, slug: str, out, meta_path=None, allow_fake: bool = False,
         bench_root=None, only: str | None = None, include_floor: bool = False, date: str | None = None) -> dict:
    """Pack run folders. Returns a summary dict. Raises PackError on anything that must not be packed."""
    if kind not in ("fixed", "experiment", "test"):
        raise PackError("kind must be fixed, experiment or test")
    if not USER_RE.match(submitter or ""):
        raise PackError(f"submitter {submitter!r} is not a valid user name")
    if not re.match(r"^[a-z0-9-]{3,40}$", slug or ""):
        raise PackError("slug must match [a-z0-9-]{3,40}")
    date = date or time.strftime("%Y%m%d", time.gmtime())
    sub_id = f"{date}-{slug}"
    if not SUB_ID_RE.match(sub_id):
        raise PackError(f"bad submission id {sub_id}")
    meta = json.loads(Path(meta_path).read_text()) if meta_path else {}
    unknown = set(meta) - TOP_META_KEYS - {"include_floor"}
    if unknown:
        raise PackError(f"meta.json keys not known: {sorted(unknown)}")
    if meta.get("provider") is None:
        raise PackError("meta.json must give provider")
    bench.load(bench_root)
    if include_floor:
        meta["include_floor"] = True
    runs_src = Path(runs_dir)
    picked, unfinished, unexplained = [], [], []
    for d in sorted(p for p in runs_src.iterdir() if p.is_dir()):
        if not RUN_ID_RE.match(d.name):
            continue
        if only and not re.search(only, d.name):
            continue
        if not (d / "result.json").is_file():   # started, never scored: it cannot be handed in, but it must not vanish
            why = (meta.get("infra_runs") or {}).get(d.name)
            if isinstance(why, str) and why.strip():
                unfinished.append({"run_id": d.name, "reason": why.strip()})
            else:
                unexplained.append(d.name)
            continue
        agent = json.loads((d / "result.json").read_text()).get("agent")
        if agent in FLOOR_AGENTS and not meta.get("include_floor") and not include_floor:
            continue
        picked.append(d)
    if unexplained:
        raise PackError(f"{len(unexplained)} started run(s) have no result.json, e.g. {unexplained[:3]}. If one is still running, wait. "
                        f"If it broke or was stopped, say why in meta.json: \"infra_runs\": {{\"<run_id>\": \"what happened\"}}. "
                        f"The submission then shows it. Use --only for runs of another submission")
    if not picked:
        raise PackError(f"no run folders in {runs_src}")
    root = Path(out) / "submissions" / submitter / sub_id
    if root.exists():
        raise PackError(f"{root} exists: a submission folder is never overwritten")
    if kind == "experiment":
        errors = check_file(meta.get("experiment"), "submission_experiment")
        if errors:
            raise PackError("an experiment needs its plan as the experiment object in meta.json: " + "; ".join(errors[:4]))
    _check_setups(meta, [d.name for d in picked])
    root.mkdir(parents=True)
    partials = []
    try:
        for d in picked:
            dst = root / "runs" / d.name
            partials.append(_run_partial(meta_of(meta, d.name), d, dst, d.name, submitter, allow_fake))
        # repeats per cell, then axes and the kind of each run
        counts: dict[tuple, int] = {}
        for p in partials:
            key = (p["run"]["task_id"], p["run"]["config_sha256"])
            counts[key] = counts.get(key, 0) + 1
        plan = meta.get("experiment") if kind == "experiment" else None
        exp_name = (plan or {}).get("experiment")
        kinds = set()
        for p in partials:
            run = p["run"]
            facts = p["facts"]
            feedback = {"n_forward": facts["budget"].n_forward, "n_probe": facts["budget"].n_probe}
            repeats = counts[(run["task_id"], run["config_sha256"])]
            run["axes"] = derive_axes(run, task_id=run["task_id"], submission=bench.task_submission(run["task_id"]),
                                      released_sha=facts["prompt"], completeness=run["completeness"],
                                      repeats=repeats)
            changes = changed(run, axes=run["axes"], task_wall=facts["budget"].wall_clock_s,
                              task_feedback=feedback)
            p["changes"] = changes
            run["kind"] = recompute_kind(run, changes=changes, experiment=plan)
            run["experiment"] = exp_name if run["kind"] == "experiment" else None
            kinds.add(run["kind"])
        if kinds - {kind}:
            raise PackError(_wrong_kind(kind, partials))
        for p in partials:
            (p["dst"] / "run.json").write_text(json.dumps(p["run"], indent=2, sort_keys=True) + "\n")
        models = {p["run"]["model"] for p in partials}
        if len(models) != 1:
            raise PackError(f"one submission has one model, found {sorted(models)}")
        fake = any(m.startswith(FAKE_PREFIX) for m in models)
        harnesses = {json.dumps(p["run"]["harness"], sort_keys=True) for p in partials}
        if len(harnesses) != 1:
            raise PackError("one submission has one harness; split the runs")
        n_started = int(meta.get("runs_started", len(partials)))
        n_planned = int(meta.get("runs_planned", len(partials)))
        sub = {
            "schema_version": "wbc-submission/0.1", "submission_id": sub_id, "submitter": submitter,
            "kind": kind, "experiment": exp_name if kind == "experiment" else None,
            "model": next(iter(models)), "harness": partials[0]["run"]["harness"],
            "runs_planned": n_planned, "runs_started": n_started,
            "runs": sorted(p["run"]["run_id"] for p in partials),
            "attestation": {k: bool((meta.get("attestation") or {}).get(k, False)) for k in ATTESTATION_KEYS},
            "fake": fake,
        }
        if skill_version():
            sub["skill_version"] = skill_version()
        if unfinished:
            sub["unfinished_runs"] = unfinished
        for key in ("contact", "display_name", "affiliation"):
            if key in meta:
                sub[key] = meta[key]
        if kind == "experiment":
            (root / "experiment.json").write_text(json.dumps(meta["experiment"], indent=2, sort_keys=True) + "\n")
        (root / "submission.json").write_text(json.dumps(sub, indent=2, sort_keys=True) + "\n")
        _validate_written(root, partials, sub, kind)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    dropped = sorted({f"{p['run']['run_id']}/{x}" for p in partials for x in p["dropped"]})
    return {"root": str(root), "runs": len(partials), "unfinished": [u["run_id"] for u in unfinished], "kind": kind, "dropped": dropped,
            "redacted": [p["run"]["run_id"] for p in partials if p["run"]["redacted"]],
            "fake": fake, "sub_id": sub_id}


def _validate_written(root: Path, partials, sub: dict, kind: str) -> None:
    problems = []
    for p in partials:
        problems += [f"{p['run']['run_id']}: {e}" for e in check_file(p["run"], "run")]
    problems += [f"submission.json: {e}" for e in check_file(sub, "submission")]
    if problems:
        raise PackError("written files do not follow the schemas: " + "; ".join(problems[:5]))


def pack_and_check(*args, **kw):
    """Pack, then run every check. Returns (summary, findings)."""
    summary = pack(*args, **kw)
    findings = run_checks(summary["root"], allow_fake=summary["fake"], bench_root=kw.get("bench_root"))
    return summary, findings
