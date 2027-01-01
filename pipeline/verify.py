"""Verify one fetched submission. No token, no network: run it inside pipeline/sandbox.sh.

    python -I -B pipeline/verify.py --in DIR --out report.json --bench DIR --artifacts DIR --work DIR \
        --pr N --sha S --author U [--allow-fake]

DIR is the fetch output (submissions/<user>/<id>/ inside). The report is always written, also after a crash:
then verdict is reject and the check id is `verifier_crash`. Verdicts: pass, reject, incomplete.
Checks: the wbc contract checks (wbc.checks.CHECKS), the benchmark's own weightbench-verify on every run, our
re-scoring of every submission/ folder with the benchmark's grader and OUR artifacts (pipeline/rescore.py), and the
benchmark's audit computed again from the run's logs (pipeline/recompute.py; it only adds flags).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from pipeline import common, fetch, recompute, rescore  # noqa: E402
from wbc import fingerprint  # noqa: E402
from pipeline.common import Refused, clean_text  # noqa: E402

TOL = 1e-4  # other processors round a little differently; the board always shows our own value
LEVELS = ("L0", "L1", "L2", "L3")


# grading opens the submitted files only when each of these ran and said one of these words, and no check crashed
SAFETY_CHECKS = {"wbc_names": {"pass"}, "wbc_sizes": {"pass"}, "wbc_npz": {"pass", "skip"},
                 "wbc_privacy_names": {"pass"}, "wbc_privacy": {"pass"}}


def safe_to_grade(findings: list[dict]) -> bool:
    said: dict[str, set] = {}
    for f in findings:
        said.setdefault(f["id"], set()).add(f["status"])
    crashed = any(cid.startswith("wbc_c_") and "fail" in words for cid, words in said.items())
    return not crashed and all(said.get(cid) and said[cid] <= ok for cid, ok in SAFETY_CHECKS.items())


def _add(checks: list, check_id: str, status: str, note: str) -> None:
    checks.append({"id": check_id, "status": status, "note": clean_text(note, 300)})


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def summarize(runs: list[dict]) -> dict:
    """mean = mean over tasks of the per-task mean of counted runs (runs that never started excluded). lo/hi = 2.5 and 97.5
    percent, drawing tasks and then runs within each task, as the benchmark does. Null with one task, or with a task that ran
    only once: then nothing is known about the luck of a single run."""
    per_task: dict[str, list[float]] = {}
    runs_per_task: dict[str, int] = {}
    for r in runs:
        if not r["infra"]:
            per_task.setdefault(r["task"], []).append(float(r["counted"]))
            runs_per_task[r["task"]] = runs_per_task.get(r["task"], 0) + 1
    means = [_mean(v) for v in per_task.values()]
    mean = lo = hi = None
    if means:
        mean = _mean(means)
        if len(means) > 1 and min(runs_per_task.values()) > 1:
            rng = random.Random(0)
            per = list(per_task.values())
            stats = sorted(_mean([_mean(rng.choices(v, k=len(v))) for v in rng.choices(per, k=len(per))]) for _ in range(2000))
            lo, hi = stats[int(0.025 * 2000)], stats[int(0.975 * 2000) - 1]
    return {"n_runs": len(runs), "n_tasks": len(runs_per_task),
            "repeats_min": min(runs_per_task.values()) if runs_per_task else 0,
            "mean": mean, "lo": lo, "hi": hi,
            "flagged": sum(1 for r in runs if r["quarantined"]), "infra": sum(1 for r in runs if r["infra"])}


def _run_files(run_dir: Path) -> tuple[dict[str, str], list[str]]:
    """sha256 of every file of a run folder, plus problems (links, names, types, review.json)."""
    files: dict[str, str] = {}
    problems: list[str] = []
    for path in sorted(run_dir.rglob("*")):
        rel = path.relative_to(run_dir).as_posix()
        if path.is_symlink():
            problems.append(f"link {clean_text(rel, 60)}")
            continue
        if path.is_dir():
            continue
        if not path.is_file():
            problems.append(f"not a file {clean_text(rel, 60)}")
            continue
        if not path.name.endswith(common.ALLOWED_SUFFIXES):
            problems.append(f"type not allowed {clean_text(rel, 60)}")
        if path.name == "review.json":
            problems.append("review.json is written only by the benchmark's reviewer")
        if not common._FILE_PATH.match(rel) or ".." in rel.split("/"):
            problems.append(f"name not allowed {clean_text(rel, 60)}")
            continue
        if path.stat().st_size > common.MAX_FILE_BYTES:
            problems.append(f"file over 25 MB {clean_text(rel, 60)}")
            continue
        files[rel] = common.sha256_file(path)
    return files, problems


def _contract_findings(sub_dir: Path, allow_fake: bool, bench_root: Path) -> list[dict]:
    """The wbc contract checks (package A): wbc.checks.run_checks, the same code `wbc check` runs. A check that
    crashes comes back as a fail from run_checks itself. Ids are mapped into the report's id pattern."""
    from wbc import checks as wc
    out = []
    for f in wc.run_checks(sub_dir, allow_fake=allow_fake, bench_root=bench_root):
        cid = "wbc_" + re.sub(r"[^a-z0-9_]", "_", f.id.lower())[:59]
        out.append({"id": cid, "status": f.status, "note": clean_text(f.note, 300)})
    return out


def _level_of(run_dir: Path) -> str:
    from wbc.axes import completeness_level
    return completeness_level(run_dir)


def _score_run(run_dir: Path, run_meta: dict, result: dict | None, bench, art_root: Path, work: Path):
    """Our re-score of one run. Returns (score or None, valid, problem or None)."""
    if art_root is None:
        return None, False, "not scored: the submission failed a safety check"
    level = run_meta.get("level")
    try:
        rs = rescore.score_run(bench, run_dir, art_root, work, run_meta["task_id"], int(run_meta.get("subject_seed", 0)),
                               level if isinstance(level, int) else None)
    except Exception as e:                                   # any grader failure is a finding, not a crash
        return None, False, f"rescore failed: {type(e).__name__}: {clean_text(e, 120)}"
    return rs.score, rs.valid, None


def verify_submission(args: argparse.Namespace) -> dict:
    """Build the full report for the fetched folder args.in_dir. Raises on unexpected errors (caller reports)."""
    bench_root = Path(args.bench)
    commit = rescore.bench_commit(bench_root)
    if commit != rescore.EXPECTED_BENCH_COMMIT:
        raise RuntimeError(f"benchmark checkout is at {commit}, expected {rescore.EXPECTED_BENCH_COMMIT}")
    bench = rescore.load_bench(bench_root)
    from wbc.bench import verify_run as weightbench_verify
    checks: list[dict] = []
    in_dir = Path(args.in_dir)
    try:
        sub_dir = fetch._submission_dir(in_dir)
    except Refused as e:
        _add(checks, "layout", "fail", str(e))
        return build_report(args, commit, checks, [], None, None, incomplete=False)
    _add(checks, "layout", "pass", "one submitter folder, one submission folder, nothing else")
    user, sub_id = sub_dir.parent.name, sub_dir.name
    try:
        sub = common.read_json_file(sub_dir / "submission.json")
    except Refused as e:
        _add(checks, "submission_json", "fail", str(e))
        return build_report(args, commit, checks, [], None, None, incomplete=False, user=user, sub_id=sub_id)
    if not isinstance(sub, dict):
        _add(checks, "submission_json", "fail", "submission.json is not an object")
        return build_report(args, commit, checks, [], None, None, incomplete=False, user=user, sub_id=sub_id)
    _add(checks, "submission_json", "pass", "submission.json read")
    kind = sub.get("kind")
    if kind not in ("fixed", "experiment", "test"):
        _add(checks, "kind", "fail", f"kind {kind!r} is not fixed, experiment or test")
        kind = "test"
    else:
        _add(checks, "kind", "pass", f"kind {kind}")
    if user != args.author or sub.get("submitter", user) != user:
        _add(checks, "author_match", "fail", "pull request author differs from the submitter folder")
    else:
        _add(checks, "author_match", "pass", "pull request author is the submitter")
    listed = sub.get("runs") if isinstance(sub.get("runs"), list) else None
    runs_dir = sub_dir / "runs"
    present = sorted(p.name for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []
    incomplete = False
    if listed is None:
        _add(checks, "runs_listed", "fail", "submission.json has no runs list")
        listed = []
    missing = sorted(set(listed) - set(present))
    unlisted = sorted(set(present) - set(listed))
    if missing:
        incomplete = True
        _add(checks, "runs_listed", "flag", f"{len(missing)} listed runs not in the pull request yet")
    elif unlisted:
        _add(checks, "runs_listed", "fail", f"{len(unlisted)} run folders not listed in submission.json")
    else:
        _add(checks, "runs_listed", "pass", f"all {len(listed)} listed runs are in the folder")
    started = sub.get("runs_started")
    if isinstance(started, int) and started > len(present):
        incomplete = True
        _add(checks, "runs_started", "flag", f"runs_started {started} > {len(present)} runs in the folder")
    elif started != len(listed):
        _add(checks, "runs_started", "fail", "runs_started differs from the runs list")
    else:
        _add(checks, "runs_started", "pass", f"runs_started {started}")

    art_root = Path(args.artifacts)
    work = Path(args.work)
    runs: list[dict] = []
    run_problems: list[str] = []
    verify_fail: list[str] = []
    rescore_fail: list[str] = []
    score_mismatch: list[str] = []
    added_flags: list[tuple[str, list[str]]] = []
    unseen: list[tuple[str, str]] = []
    audit_left = [recompute.TOTAL_SECONDS]                   # only the audit itself uses it up, not the scoring between
    systems: set[tuple] = set()
    fake = False
    levels: list[str] = []
    from wbc import dummy
    dry_run = bool(present) and all(dummy.is_dummy(_run_files(runs_dir / r)[0]) for r in present)
    args.allow_fake = args.allow_fake or dry_run  # the ready-made dry run may pass; prepublish never puts it on the board
    contract = _contract_findings(sub_dir, args.allow_fake, bench_root)
    if not safe_to_grade(contract):
        art_root = None                                      # no file is opened for grading without all safety checks
    for name in present:
        run_dir = runs_dir / name
        rec, problems, failed_wb, failed_rs, mismatch, system, model_fake, added, not_seen = _run_one(
            run_dir, name, bench, weightbench_verify, art_root, work, audit_left)
        runs.append(rec)
        which = f"{rec['task']} sample {rec['sample']}"[:40]
        if added:
            added_flags.append((which, added))
        if not_seen:
            unseen.append((which, not_seen))
        run_problems += [f"{name}: {p}" for p in problems]
        if failed_wb:
            verify_fail.append(name)
        if failed_rs:
            rescore_fail.append(name)
        if mismatch:
            score_mismatch.append(name)
        if system is not None:
            systems.add(system)
        fake = fake or model_fake
        levels.append(_level_of(run_dir))
    _add(checks, "run_files", "fail" if run_problems else "pass",
         "; ".join(run_problems[:5]) or f"{len(present)} run folders hold only allowed files")
    _add(checks, "weightbench_verify", "fail" if verify_fail else "pass",
         f"weightbench-verify fails on {len(verify_fail)} runs" if verify_fail else
         f"weightbench-verify passes on {len(present)} runs")
    _add(checks, "rescore", "fail" if rescore_fail else "pass",
         f"our re-score failed on {len(rescore_fail)} runs" if rescore_fail else
         f"our re-score ran on {len(present)} runs")
    _add(checks, "score_match", "fail" if score_mismatch else "pass",
         f"re-scored value differs from result.json on {len(score_mismatch)} runs" if score_mismatch else
         f"re-scored values equal result.json s_wb within {TOL:g}")
    _add_recomputed(checks, added_flags, unseen, len(present))
    ids = {r["system_sha256"] for r in runs if not r["infra"]}
    logs = [r["log_sha256"] for r in runs if r["log_sha256"]]
    _add(checks, "run_once", "fail" if len(set(logs)) < len(logs) else "pass",
         "no transcript twice" if len(set(logs)) == len(logs) else "the same transcript is in more than one run")
    _add(checks, "system_same_settings", "fail" if len(ids) > 1 and kind == "fixed" else "pass",
         "same settings on every run" if len(ids) <= 1 else f"{len(ids)} different settings in one submission")
    _add(checks, "system_same", "fail" if len(systems) > 1 else "pass",
         "one system in the submission" if len(systems) <= 1 else f"{len(systems)} systems in one submission")
    if fake:
        if args.allow_fake:
            _add(checks, "fake_model", "flag", "FAKE- model id, allowed by --allow-fake (test data)")
        else:
            _add(checks, "fake_model", "fail", "FAKE- model id refused without --allow-fake")
    if any(r["quarantined"] for r in runs):
        _add(checks, "flagged_runs", "flag", f"{sum(r['quarantined'] for r in runs)} runs quarantined (count 0)")
    if any(r["infra"] for r in runs):
        _add(checks, "infra_runs", "flag", f"{sum(r['infra'] for r in runs)} runs in which the agent never started, not counted")
    checks += contract
    system = next(iter(systems)) if len(systems) == 1 else None
    return build_report(args, commit, checks, runs, system, kind, incomplete=incomplete,
                        user=user, sub_id=sub_id, levels=levels, fake=fake)


def _add_recomputed(checks: list, added: list[tuple[str, list[str]]], unseen: list[tuple[str, str]], n_runs: int) -> None:
    """The checks audit_recomputed and, only when something could not be looked at, audit_not_recomputed. Only our own
    words, flag names and task ids in the notes. A check with status flag quarantines nothing and fails nothing."""
    if added:
        names = ", ".join(sorted({f for _, flags in added for f in flags}))
        _add(checks, "audit_recomputed", "flag", f"{len(added)} runs count 0: the logs show {names}, the submitted "
             f"result does not; {', '.join(run for run, _ in added)}")
    elif not unseen:
        _add(checks, "audit_recomputed", "pass", f"the logs of {n_runs} runs show no flag that is not submitted")
    if not unseen:
        return
    by_reason: dict[str, list[str]] = {}
    for run, why in unseen:
        by_reason.setdefault(why, []).append(run)
    note = f"audit of the logs not possible or not complete on {len(unseen)} of {n_runs} runs, no score changed"
    left = len(unseen)
    for why, runs in sorted(by_reason.items()):
        lead = f". {why}: "
        for run in runs:
            if len(note) + len(lead) + len(run) > 280:     # room for "and N more" within the 300 of a note
                break
            note += lead + run
            lead = ", "
            left -= 1
    _add(checks, "audit_not_recomputed", "flag", note + (f"; and {left} more" if left else ""))


def never_worked(run_dir: Path, result: dict | None) -> bool:
    """No model output and no command in the evidence: the run never got going. A run that worked and then broke is counted as it is."""
    if result is None:
        return not (run_dir / "transcript.jsonl").exists() and not (run_dir / "submission").exists()
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    inner = usage.get("usage") if isinstance(usage.get("usage"), dict) else {}
    log = run_dir / "transcript.jsonl"
    if inner.get("output_tokens") or not log.is_file() or log.stat().st_size > common.MAX_FILE_BYTES:
        return False
    return b"tool_use" not in log.read_bytes() and not result.get("s_wb")


def _run_one(run_dir: Path, name: str, bench, weightbench_verify, art_root: Path, work: Path, audit_left: list[float]):
    """Returns (run record, problems, weightbench failed, rescore failed, score mismatch, system tuple, fake,
    flags added by our audit of the logs, what that audit could not look at)."""
    problems: list[str] = []
    try:
        meta = common.read_json_file(run_dir / "run.json")
    except Refused as e:
        meta = {}
        problems.append(str(e))
    if not isinstance(meta, dict):
        meta = {}
    task = meta.get("task_id") if isinstance(meta.get("task_id"), str) else "TR00-NONE-000"
    model = str(meta.get("model", ""))
    harness = meta.get("harness") if isinstance(meta.get("harness"), dict) else {}
    system = (clean_text(model, 80), clean_text(harness.get("name", "unknown"), 40),
              clean_text(harness.get("version", "unknown"), 40), meta.get("reasoning_effort"))
    fake = model.startswith("FAKE-")
    files, file_problems = _run_files(run_dir)
    problems += file_problems
    try:
        result = common.read_json_file(run_dir / "result.json") if (run_dir / "result.json").exists() else None
    except Refused as e:
        result = None
        problems.append(str(e))
    result = result if isinstance(result, dict) else None
    # "broke from outside" is the contributor's word: it takes a run out of the mean only if the agent never did anything
    infra = meta.get("status") == "infra_failure" and never_worked(run_dir, result)
    if not infra and result is None:
        problems.append("result.json missing")
    if result is not None and result.get("run_id") != run_dir.name:
        problems.append("result.json run_id differs from the folder")
    if not infra and meta.get("run_id", run_dir.name) != run_dir.name:
        problems.append("run.json run_id differs from the folder")
    if result is not None and result.get("task") != task:
        problems.append("task differs between run.json and result.json")
    if not infra and (task not in bench.REGISTRY or not common._TASK_ID.match(task)):
        problems.append("unknown task")
    failed_wb = failed_rs = mismatch = False
    score = None
    valid = False
    claimed = None
    quarantined = bool(result.get("quarantined")) if result else False
    flags = []
    if result is not None:
        flags = [clean_text(f, 40) for f in (result.get("audit_flags") or []) if isinstance(f, str)][:20]
        if isinstance(result.get("s_wb"), (int, float)) and not isinstance(result.get("s_wb"), bool):
            claimed = float(result["s_wb"])
            claimed = claimed if math.isfinite(claimed) else None
    if not infra and task in bench.REGISTRY and result is not None and not problems:
        rep = weightbench_verify(run_dir)
        if not rep.ok:
            failed_wb = True
            problems.append("weightbench-verify: " + ",".join(c.name for c in rep.checks if c.status == "FAIL"))
        score, valid, problem = _score_run(run_dir, meta, result, bench, art_root, work)
        if problem:
            failed_rs = True
            problems.append(problem)
        elif claimed is None or not abs(score - claimed) <= TOL:
            mismatch = True
            problems.append(f"re-scored {score!r} differs from result.json s_wb {claimed!r}")
    output_tokens = None
    if result is not None and isinstance(result.get("usage"), dict):
        inner = result["usage"].get("usage") if isinstance(result["usage"].get("usage"), dict) else {}
        out_tok = inner.get("output_tokens")
        output_tokens = out_tok if isinstance(out_tok, int) and not isinstance(out_tok, bool) else None
    wall = result.get("wall_s") if result else None
    sample = result.get("sample") if result and isinstance(result.get("sample"), int) else meta.get("seed", 0)
    added: list[str] = []
    not_seen = ""
    if not infra and result is not None and task in bench.REGISTRY:
        level = meta.get("level") if isinstance(meta.get("level"), int) else None
        t0 = time.monotonic()
        found, not_seen = recompute.audit_again(bench, run_dir, task, level, result, audit_left[0])
        audit_left[0] -= time.monotonic() - t0
        added = [f for f in found if f not in flags or not quarantined]     # submitted flags stay, we only add
        if added:
            quarantined = True
            flags = (added + [f for f in flags if f not in added])[:20]
    counted = 0.0
    if not (quarantined or infra or not valid) and score is not None:
        counted = float(score)
    rec = {"run_id": clean_text(run_dir.name, 160), "task": task if common._TASK_ID.match(task) else "TR00-NONE-000",
           "sample": sample if isinstance(sample, int) else 0,
           "score_ours": score, "score_claimed": claimed, "counted": counted, "valid": bool(valid),
           "quarantined": quarantined, "flags": flags, "level": meta.get("level") if isinstance(meta.get("level"), int) else None,
           "output_tokens": output_tokens, "wall_s": float(wall) if isinstance(wall, (int, float)) and not isinstance(wall, bool) and math.isfinite(wall) else None,
           "infra": infra, "files": files, "log_sha256": log_hash(run_dir, files),
           "tuned": bool((meta.get("provenance") if isinstance(meta.get("provenance"), dict) else {}).get("tuned_on_benchmark", True)),
           "harness_verified": fingerprint.verified(harness, run_dir),
           "system_sha256": meta["system_sha256"] if re.fullmatch("[0-9a-f]{64}", str(meta.get("system_sha256"))) else None}
    return rec, problems, failed_wb, failed_rs, mismatch, system, fake, added, not_seen


def log_hash(run_dir: Path, files: dict) -> str | None:
    """hash of the transcript, to find a run that is handed in twice; None when it is too short to tell two runs apart"""
    try:
        with open(run_dir / "transcript.jsonl", "rb") as f:
            lines = sum(1 for _ in zip(f, range(3)))
    except OSError:
        return None
    return files.get("transcript.jsonl") if lines > 2 else None


def build_report(args, commit, checks, runs, system, kind, *, incomplete, user=None, sub_id=None, levels=None,
                 fake=False) -> dict:
    user = user or _safe_name(args.author, "unknown-author")
    sub_id = sub_id or "00000000-unknown"
    failed = any(c["status"] == "fail" for c in checks)
    verdict = "incomplete" if incomplete and not failed else ("reject" if failed else "pass")
    if system is None:
        system = ("unknown", "unknown", "unknown", None)
    level = min(levels, key=LEVELS.index) if levels else "L0"
    rep = {
        "schema": "wbc-report/0.1", "verifier_version": common.VERIFIER_VERSION, "benchmark_commit": commit,
        "pr": args.pr, "sha": args.sha, "author": common.user_ok(args.author) and args.author or user,
        "submission_id": sub_id, "kind": kind or "test", "fake": bool(fake), "verdict": verdict, "level": level,
        "system": {"model": system[0], "harness": system[1], "harness_version": system[2],
                   "reasoning_effort": system[3]},
        "checks": checks, "runs": runs, "summary": summarize(runs),
    }
    return finalize(rep, args)


def finalize(rep: dict, args) -> dict:
    """Schema and bounds check of the report itself. A report that fails them is turned into a reject."""
    errors = common.schema_errors(rep, "report.schema.json") + common.report_limits_errors(rep)
    if errors:
        return crash_report(args, "report_schema: " + "; ".join(clean_text(e, 120) for e in errors[:3]),
                            check_id="report_schema")
    return rep


def _safe_name(value, fallback: str) -> str:
    return value if common.user_ok(value) else fallback


def crash_report(args, reason, check_id: str = "verifier_crash") -> dict:
    """A reject report that needs no contributor data. Used after a crash and for a report that fails its schema."""
    sha = args.sha if isinstance(args.sha, str) and len(args.sha) in (40, 64) and all(
        c in "0123456789abcdef" for c in args.sha) else "0" * 40
    pr = args.pr if isinstance(args.pr, int) and 1 <= args.pr <= 1_000_000 else 1
    commit = "0" * 40
    try:
        commit = rescore.bench_commit(Path(args.bench)) or commit
    except Exception:
        pass
    rep = {
        "schema": "wbc-report/0.1", "verifier_version": common.VERIFIER_VERSION, "benchmark_commit": commit,
        "pr": pr, "sha": sha, "author": _safe_name(getattr(args, "author", None), "unknown-author"),
        "submission_id": "00000000-unknown", "kind": "test", "fake": False, "verdict": "reject", "level": "L0",
        "system": {"model": "unknown", "harness": "unknown", "harness_version": "unknown",
                   "reasoning_effort": None},
        "checks": [{"id": check_id, "status": "fail", "note": clean_text(reason, 300)}],
        "runs": [], "summary": summarize([]),
    }
    if not common.schema_errors(rep, "report.schema.json"):
        return rep
    rep["checks"] = [{"id": "verifier_crash", "status": "fail", "note": "crash"}]
    return rep


def _write_report(path: Path, rep: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rep, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--in", dest="in_dir", required=True)
    ap.add_argument("--out", required=True, help="report.json to write")
    ap.add_argument("--bench", required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--work", required=True, help="scratch folder (grading copies of the artifacts)")
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True)
    ap.add_argument("--allow-fake", action="store_true")
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        Path(args.work).mkdir(parents=True, exist_ok=True)
        rep = verify_submission(args)
    except BaseException as e:                             # a crash is a reject, and the report is still written
        if isinstance(e, KeyboardInterrupt):
            raise
        rep = crash_report(args, f"{type(e).__name__}: {e}")
    _write_report(out, rep)
    print(f"verdict {rep['verdict']}  runs {rep['summary']['n_runs']}  checks {len(rep['checks'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
