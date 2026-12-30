"""Shared helpers for the package B tests. Test data lives under the community-test b-tmp folder only."""
from __future__ import annotations

import os

import pytest
import json
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

B_TMP = Path(os.environ.get("WBC_TEST_TMP") or tempfile.gettempdir()) / "wbc-pipeline-tests"
BENCH = Path(os.environ.get("WBC_TEST_BENCH") or "no-benchmark-checkout")
EXPECTED_COMMIT = "8b6c71790a189a5f3482e10f3c270d0d74dd2723"
REAL_RUNS = ["TR02-CTRL-002", "TR05-DEAD-001", "TR01-BKD-001"]
HEX40 = "a" * 40


def workdir(name: str = "t") -> Path:
    B_TMP.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"pipe-{name}-", dir=B_TMP))


def bench_available() -> bool:
    return (BENCH / "weightbench" / "runner.py").is_file() and (BENCH / "artifacts").is_dir()


def build_submission(root: Path, user: str = "testuser", sid: str = "20270110-b-test", runs=REAL_RUNS) -> Path:
    """submissions/<user>/<sid>/ with real run folders copied from the benchmark (result, ledger, submission/)
    and a minimal run.json. Not a contract-complete submission: only the pipeline's own checks are meant to pass."""
    if not (BENCH / "runs").is_dir():
        pytest.skip("benchmark runs not present")
    sub = root / "submissions" / user / sid
    sub.mkdir(parents=True, exist_ok=True)
    names = []
    for t in runs:
        rid = f"{t}__claude-haiku-5-5__s0__r62"
        dst = sub / "runs" / rid
        dst.mkdir(parents=True, exist_ok=True)
        for name in ("result.json", "ledger.jsonl", "audit.json"):
            shutil.copy(BENCH / "runs" / rid / name, dst / name)
        shutil.copytree(BENCH / "runs" / rid / "submission", dst / "submission", dirs_exist_ok=True)
        meta = {"schema_version": "wbc-run/0.1", "run_id": rid, "task_id": t, "model": "claude-haiku-5-5",
                "reasoning_effort": None, "harness": {"name": "claude-code", "version": "2.1.358",
                                                      "adapter": "claude"},
                "seed": 62, "subject_seed": 0, "level": None, "status": "done", "submitter": user}
        (dst / "run.json").write_text(json.dumps(meta, indent=1))
        names.append(rid)
    (sub / "submission.json").write_text(json.dumps(
        {"schema_version": "wbc-submission/0.1", "submission_id": sid, "submitter": user, "kind": "fixed",
         "experiment": None, "model": "claude-haiku-5-5", "runs_planned": len(names),
         "runs_started": len(names), "runs": names}, indent=1))
    return sub


def verify_args(in_dir: Path, out: Path, work: Path, *, author="testuser", pr=1, sha=HEX40, allow_fake=False):
    import argparse
    return argparse.Namespace(in_dir=str(in_dir), out=str(out), bench=str(BENCH),
                              artifacts=str(BENCH / "artifacts"), work=str(work), pr=pr, sha=sha,
                              author=author, allow_fake=allow_fake)


def synthetic_report(pr=1, sha=HEX40, author="testuser", sid="20270110-b-test", verdict="pass", runs=()):
    """A schema-valid report for hub-level tests (no grading)."""
    runs = list(runs) or [{
        "run_id": "TR05-DEAD-001__claude-haiku-5-5__s0__r62", "task": "TR05-DEAD-001", "sample": 62,
        "score_ours": 1.0, "score_claimed": 1.0, "counted": 1.0, "valid": True, "quarantined": False,
        "flags": [], "level": None, "output_tokens": 100, "wall_s": 3.0, "infra": False,
        "files": {"result.json": "b" * 64},
    }]
    return {
        "schema": "wbc-report/0.1", "verifier_version": "pipeline-0.1", "benchmark_commit": EXPECTED_COMMIT,
        "pr": pr, "sha": sha, "author": author, "submission_id": sid, "kind": "fixed", "fake": False,
        "verdict": verdict, "level": "L2",
        "system": {"model": "claude-haiku-5-5", "harness": "claude-code", "harness_version": "2.1.358",
                   "reasoning_effort": None},
        "checks": [{"id": "layout", "status": "pass", "note": "ok"}],
        "runs": runs,
        "summary": {"n_runs": len(runs), "n_tasks": len({r["task"] for r in runs}), "repeats_min": 1,
                    "mean": 1.0, "lo": 1.0, "hi": 1.0, "flagged": 0, "infra": 0},
    }


def write_json(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True), encoding="utf-8")
    return path


def open_pr_fixture(hub, src_dir: Path, author: str = "testuser", title: str = "test") -> int:
    """Open a pull request in a LocalHub the way LocalHub.open_pr is meant to. wbc/hub.py open_pr currently fails
    (its _write_meta needs the meta.json it is about to write), so the same layout is written here."""
    from wbc.hub import tree_entries, tree_sha
    import shutil as _sh
    repo_dir = hub._repo_dir("inbox")
    num = hub._next_num("inbox")
    pr = repo_dir / "prs" / str(num)
    _sh.copytree(src_dir, pr / "files")
    meta = {"num": num, "author": author, "title": title, "status": "open", "updated": "2027-01-01T00:00:00Z",
            "sha": tree_sha(tree_entries(src_dir)), "reason": None}
    (pr / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    return num
