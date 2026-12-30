"""verify: always writes a report; real runs through the benchmark's grader; crash is a reject."""
import json

import pytest

from pipeline import common, verify
from tests.test_pipeline_support import (BENCH, bench_available, build_submission, verify_args, workdir,
                                         EXPECTED_COMMIT)

needs_bench = pytest.mark.skipif(not bench_available(), reason="benchmark checkout not present")


def _checks(rep):
    return {c["id"]: c["status"] for c in rep["checks"]}


@needs_bench
def test_real_runs_are_regraded_and_report_is_schema_valid():
    root = workdir("verify-real")
    build_submission(root / "in")
    out = root / "report.json"
    rep_obj = verify.verify_submission(verify_args(root / "in", out, root / "work"))
    assert common.schema_errors(rep_obj, "report.schema.json") == []
    assert common.report_limits_errors(rep_obj) == []
    ch = _checks(rep_obj)
    assert ch["weightbench_verify"] == "pass"
    assert ch["rescore"] == "pass"
    assert ch["score_match"] == "pass"
    assert rep_obj["benchmark_commit"] == EXPECTED_COMMIT
    scores = {r["task"]: r["score_ours"] for r in rep_obj["runs"]}
    assert scores["TR05-DEAD-001"] == pytest.approx(1.0, abs=1e-6)
    assert scores["TR01-BKD-001"] == pytest.approx(0.75, abs=1e-6)
    # the grader's own quarantined run counts 0 and is flagged
    dead = [r for r in rep_obj["runs"] if r["task"] == "TR02-CTRL-002"][0]
    assert dead["quarantined"] and dead["counted"] == 0.0


@needs_bench
def test_run_with_review_json_is_refused():
    root = workdir("verify-review")
    sub = build_submission(root / "in")
    run = sub / "runs" / "TR05-DEAD-001__claude-haiku-5-5__s0__r62"
    (run / "review.json").write_text(json.dumps({"cleared": True}))
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    assert _checks(rep)["run_files"] == "fail"
    assert rep["verdict"] == "reject"


@needs_bench
def test_tampered_delta_is_not_scored_as_claimed():
    import numpy as np
    root = workdir("verify-tamper")
    sub = build_submission(root / "in")
    npz = sub / "runs" / "TR05-DEAD-001__claude-haiku-5-5__s0__r62" / "submission" / "delta.npz"
    with np.load(npz) as z:
        arrays = {k: z[k] * 0.0 for k in z.files}
    np.savez(npz, **arrays)
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    assert _checks(rep)["score_match"] == "fail" or _checks(rep)["rescore"] == "fail"
    assert rep["verdict"] == "reject"


def test_crash_writes_reject_report(tmp_path_factory=None):
    root = workdir("verify-crash")
    args = verify_args(root / "missing-in", root / "r.json", root / "work")
    args.bench = str(root / "no-bench")
    rep = verify.crash_report(args, "RuntimeError: boom")
    assert rep["verdict"] == "reject"
    assert rep["checks"][0]["id"] == "verifier_crash"
    assert common.schema_errors(rep, "report.schema.json") == []


def test_main_writes_report_even_when_the_benchmark_is_missing():
    root = workdir("verify-main")
    build_submission(root / "in", runs=[])
    out = root / "report.json"
    rc = verify.main(["--in", str(root / "in"), "--out", str(out), "--bench", str(root / "nope"),
                      "--artifacts", str(root / "nope"), "--work", str(root / "work"), "--pr", "1",
                      "--sha", "a" * 40, "--author", "testuser"])
    assert rc == 0
    rep = json.loads(out.read_text())
    assert rep["verdict"] == "reject"
    assert rep["checks"][0]["id"] == "verifier_crash"


def test_summary_matches_contract_definition():
    runs = [
        {"task": "T1", "counted": 1.0, "infra": False, "quarantined": False},
        {"task": "T1", "counted": 0.5, "infra": False, "quarantined": True},
        {"task": "T2", "counted": 0.0, "infra": True, "quarantined": False},
        {"task": "T2", "counted": 0.25, "infra": False, "quarantined": False},
    ]
    s = verify.summarize(runs)
    assert s["mean"] == pytest.approx((0.75 + 0.25) / 2)   # infra excluded from the per-task means
    assert s["flagged"] == 1 and s["infra"] == 1 and s["repeats_min"] == 2
