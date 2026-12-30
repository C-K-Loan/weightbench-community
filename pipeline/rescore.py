"""Re-score one submitted run with the benchmark's own grader.

The grader is the code path a finished run goes through in weightbench/runner.py: ``Submission.load`` on the
run's ``submission/`` folder, then ``runner._evaluate_and_log`` (task.evaluate plus the edit cost), then
``runner.score_from_ledger``. The only input taken from the submitted ``ledger.jsonl`` is the metered probe
counts, and only after its hash chain verifies. Nothing is written into the benchmark checkout: bytecode writing is
off, and the evaluation ledger lives in a scratch folder given by the caller.

CLI:  python -m pipeline.rescore --bench DIR --artifacts DIR --run-dir DIR --work DIR
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EXPECTED_BENCH_COMMIT = "8b6c71790a189a5f3482e10f3c270d0d74dd2723"


class RescoreError(Exception):
    """The run cannot be scored (missing files, broken ledger, unknown task, another benchmark checkout)."""


@dataclass
class RunScore:
    score: float | None          # s_wb (formula v3) recomputed by the benchmark's grader
    s_plus: float | None = None
    d_col: float | None = None
    valid: bool = False
    n_forward: int = 0
    n_probe: int = 0
    ledger_ok: bool = False
    formula_version: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def bench_commit(bench_dir: Path) -> str | None:
    """HEAD commit of a checkout, read from .git files (no git binary, no subprocess)."""
    head = bench_dir / ".git" / "HEAD"
    if not head.is_file():
        return None
    text = head.read_text().strip()
    if not text.startswith("ref: "):
        return text
    ref = bench_dir / ".git" / text[5:]
    if ref.is_file():
        return ref.read_text().strip()
    packed = bench_dir / ".git" / "packed-refs"
    if packed.is_file():
        for line in packed.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == text[5:]:
                return parts[0]
    return None


def load_bench(bench_dir: Path) -> types.SimpleNamespace:
    """Import the benchmark package from the given checkout, without writing any bytecode into it."""
    bench_dir = Path(bench_dir).resolve()
    if not (bench_dir / "weightbench" / "runner.py").is_file():
        raise RescoreError(f"not a WeightBench checkout: {bench_dir}")
    sys.dont_write_bytecode = True
    if str(bench_dir) not in sys.path:
        sys.path.insert(0, str(bench_dir))
    try:
        from weightbench import runner, scoring
        from weightbench.ledger import Ledger
        from weightbench.task import REGISTRY, Submission, load_all
    except ImportError as e:
        raise RescoreError(f"cannot import weightbench: {e}") from e
    if not Path(runner.__file__).resolve().is_relative_to(bench_dir):
        raise RescoreError("weightbench was already imported from another location")
    load_all()
    return types.SimpleNamespace(runner=runner, scoring=scoring, Ledger=Ledger, REGISTRY=REGISTRY,
                                 Submission=Submission)


def score_run(bench: types.SimpleNamespace, run_dir: Path, artifacts_dir: Path, work_dir: Path,
              task_id: str, seed: int = 0, level: int | None = None) -> RunScore:
    """Score the submitted ``run_dir/submission`` against our artifacts. ``level`` None = the task's default."""
    run_dir, artifacts_dir, work_dir = Path(run_dir), Path(artifacts_dir), Path(work_dir)
    if task_id not in bench.REGISTRY:
        raise RescoreError(f"unknown task {task_id!r}")
    src_ledger = run_dir / "ledger.jsonl"
    if not src_ledger.is_file():
        raise RescoreError("ledger.jsonl missing")
    src = bench.Ledger(src_ledger)
    if not src.verify():
        raise RescoreError("ledger hash chain broken")
    task = bench.REGISTRY[task_id]().at_level(level)
    suffix = "" if level is None else f"_L{level}"
    src_art = artifacts_dir / task_id / f"seed{seed}{suffix}"
    if not src_art.is_dir():
        raise RescoreError(f"no artifacts for {task_id} seed {seed}{suffix} in {artifacts_dir}")
    work_dir.mkdir(parents=True, exist_ok=True)
    # The evaluators write scratch folders under private/evals/ (and private/tmp). Grade a copy in the work folder
    # so the benchmark's artifacts are never written to, even by a grader's own cache.
    art = work_dir / "artifacts" / task_id / f"seed{seed}{suffix}"
    if not art.is_dir():
        art.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_art, art)
    sub = bench.Submission.load(run_dir / "submission")
    scratch = bench.Ledger(work_dir / f"{run_dir.name}.rescore.jsonl")
    # metered probe counts: the only values taken from the submitted ledger (its chain was checked above)
    for e in src.entries("probe"):
        scratch.append("probe", e["payload"])
    ev = bench.runner._evaluate_and_log(task, art, sub, scratch)
    s = bench.runner.score_from_ledger(task, scratch, None)
    return RunScore(score=s["s_wb"], s_plus=s["s_plus"], d_col=s["d_col"], valid=bool(s["valid"]),
                    n_forward=s["n_forward"], n_probe=s["n_probe"], ledger_ok=True,
                    formula_version=s["formula_version"],
                    detail={"edit_cost": s["edit_cost"], "s_wb_v2": s["s_wb_v2"], "evaluation": ev.details})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bench", required=True)
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--task", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--level", type=int, default=None)
    a = ap.parse_args(argv)
    bench = load_bench(Path(a.bench))
    rs = score_run(bench, Path(a.run_dir), Path(a.artifacts), Path(a.work), a.task, a.seed, a.level)
    out: dict[str, Any] = {"score": rs.score, "s_plus": rs.s_plus, "d_col": rs.d_col, "valid": rs.valid,
                           "n_forward": rs.n_forward, "n_probe": rs.n_probe,
                           "formula_version": rs.formula_version}
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
