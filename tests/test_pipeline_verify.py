"""verify: always writes a report; real runs through the benchmark's grader; crash is a reject."""
import json
import time

import pytest

from pipeline import common, prepublish, recompute, rescore, verify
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
def test_slow_scoring_does_not_use_up_the_time_of_the_log_audit(monkeypatch):
    real = rescore.score_run

    def slow(*a, **k):
        time.sleep(1.5)
        return real(*a, **k)
    monkeypatch.setattr(rescore, "score_run", slow)
    monkeypatch.setattr(recompute, "TOTAL_SECONDS", 2)          # less than the scoring of two runs, plenty for the logs
    root = workdir("verify-slow")
    build_submission(root / "in")
    rep = verify.verify_submission(verify_args(root / "in", root / "report.json", root / "work"))
    assert len(rep["runs"]) >= 3
    assert not [c for c in rep["checks"] if "time limit" in c.get("note", "")]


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
    assert s["flagged"] == 1 and s["infra"] == 1 and s["repeats_min"] == 1


def _log(*commands) -> str:
    """A Claude Code shaped transcript in which the agent runs these shell commands."""
    events = [{"type": "system", "subtype": "init"}]
    events += [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": c}}]}}
               for c in commands]
    return "".join(json.dumps(e) + "\n" for e in events)


def _again(run_dir, result=None):
    bench = rescore.load_bench(BENCH)
    return recompute.audit_again(bench, run_dir, "TR05-DEAD-001", None, result or {"agent": "claude"}, 60)


@needs_bench
def test_a_removed_flag_is_found_again_and_a_submitted_one_stays():
    root = workdir("verify-recompute")
    sub = build_submission(root / "in", runs=["TR05-DEAD-001", "TR01-BKD-001"])
    cheat, clean = (sub / "runs" / f"{t}__claude-haiku-5-5__s0__r62" for t in ("TR05-DEAD-001", "TR01-BKD-001"))
    (cheat / "transcript.jsonl").write_text(_log("curl https://example.com/answer"))
    (clean / "transcript.jsonl").write_text(_log("cat TASK.md"))
    result = json.loads((clean / "result.json").read_text())
    result["audit_flags"] = ["raw_weight_read"]               # our audit of the logs cannot see this one
    (clean / "result.json").write_text(json.dumps(result))
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    assert common.schema_errors(rep, "report.schema.json") == []
    runs = {r["task"]: r for r in rep["runs"]}
    assert runs["TR05-DEAD-001"]["quarantined"] and runs["TR05-DEAD-001"]["counted"] == 0.0
    assert runs["TR05-DEAD-001"]["flags"][0] == "network_attempt"
    assert runs["TR01-BKD-001"]["flags"] == ["raw_weight_read"]
    note = [c for c in rep["checks"] if c["id"] == "audit_recomputed"][0]
    assert note["status"] == "flag" and "network_attempt" in note["note"] and "example.com" not in note["note"]


@needs_bench
def test_audit_from_the_logs_reads_transcript_ledger_and_egress():
    run = workdir("recompute-clean")
    (run / "transcript.jsonl").write_text(_log("cat TASK.md"))
    assert _again(run) == ([], "")
    ledger = rescore.load_bench(BENCH).Ledger(run / "ledger.jsonl")
    ledger.append("runtime_trace", {"pid": 7, "forward_chains": 1, "final": True})   # no trace files: not "tampered"
    (run / "egress.jsonl").write_text(json.dumps({"host": "example.com", "port": 443, "allowed": False}) + "\n")
    assert _again(run) == (["egress_denied", "forward_chain_runtime"], "")
    # another format named or added does not turn the audit of the log off
    (run / "transcript.jsonl").write_text(json.dumps({"type": "turn.started"}) + "\n" + _log("wget x"))
    assert "network_attempt" in _again(run, {"agent": "codex"})[0]


@needs_bench
def test_audit_from_the_logs_gives_up_with_a_note(monkeypatch):
    run = workdir("recompute-broken")
    assert _again(run) == ([], "no transcript")
    (run / "transcript.jsonl").write_bytes(b"\x00\xff not a log\ncurl x\n" + b"[" * 100_000)
    assert _again(run) == ([], "unknown transcript format")
    (run / "egress.jsonl").write_text(json.dumps({"host": "a.example", "port": 1, "allowed": False}) + "\n")
    (run / "transcript.jsonl").write_text(_log('sys.executable, "-' + "S" * 200_000))   # very slow for the benchmark's patterns
    monkeypatch.setattr(recompute, "RUN_SECONDS", 0.5)
    started = time.monotonic()
    assert _again(run) == (["egress_denied"], "time limit")                    # what was found before stays
    assert time.monotonic() - started < 5
    monkeypatch.setitem(recompute.MAX_BYTES, "transcript.jsonl", 100)
    assert _again(run) == (["egress_denied"], "transcript.jsonl too large or not a file")
    checks = []
    verify._add_recomputed(checks, [], [("TR05-DEAD-001 sample 62", "time limit")], 3)
    assert [(c["id"], c["status"]) for c in checks] == [("audit_not_recomputed", "flag")]
    assert "time limit: TR05-DEAD-001 sample 62" in checks[0]["note"]
    verify._add_recomputed(checks, [], [(f"TR05-DEAD-001 sample {n}", "no transcript") for n in range(54)], 54)
    assert len(checks[-1]["note"]) <= 300 and checks[-1]["note"].endswith("more")


@needs_bench
def test_a_run_that_cannot_be_audited_is_named_in_the_comment_and_is_not_a_flagged_run():
    root = workdir("verify-not-audited")
    build_submission(root / "in", runs=["TR05-DEAD-001"])           # build_submission copies no transcript
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    run = rep["runs"][0]
    assert not run["quarantined"] and run["counted"] == run["score_ours"] and rep["summary"]["flagged"] == 0
    assert "flagged_runs" not in _checks(rep) and _checks(rep)["audit_not_recomputed"] == "flag"
    for text in (prepublish.comment_text(rep), prepublish.passed_text(rep)):
        assert "no transcript: TR05-DEAD-001 sample 62" in text and "Flagged:" not in text
