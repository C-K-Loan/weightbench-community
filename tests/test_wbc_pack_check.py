"""pack + check on three real benchmark runs, and a broken copy for every check that must be able to fail.

Test data lives under community-test/a-tmp (never in the repo). Runs are read only, copied by pack.
"""
import copy
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pytest

from wbc import checks as C
from wbc.__main__ import main as wbc_main
from wbc.pack import PackError, pack
from wbc.submit import SubmitError, submit
from wbc.hub import LocalHub

A_TMP = Path(os.environ.get("WBC_TEST_TMP") or tempfile.gettempdir()) / "wbc-pack-tests"
BENCH_RUNS = Path(os.environ.get("WBC_TEST_BENCH") or "no-benchmark-checkout") / "runs"
RUNS = ["TR02-CTRL-002__claude-haiku-5-5__s0__r62", "TR05-DEAD-001__claude-haiku-5-5__s0__r62",
        "TR05-DEAD-001__claude-haiku-5-5__s0__r63"]
USER = "tester-ckl"
SUB = "20270110-test-haiku-fixed"
META = {
    "provider": "anthropic", "reasoning_effort": None,
    "harness": {"name": "claude-code", "version": "2.1.358", "adapter": "claude"},
    "budget_turns": 200, "budget_tokens": None, "budget_scope": "team",
    "price_table": {"date": "2026-12-28", "url": "https://example.com/prices"},
    "config": {"tools_changed": "none", "harness_variant": "stock", "parallel_runs": 1,
               "prompt_additions": "none"},
    "sandbox_selftest": {"passed": True, "at": "2026-12-30T08:00:00Z"},
    "provenance": {"share_allowed": "yes", "train_use": "unknown",
                   "output_terms_url": "https://example.com/terms", "output_terms_checked_at": "2026-12-28",
                   "tuned_on_benchmark": False, "operator": "human"},
    "runs_planned": 3,
    "attestation": {k: True for k in ["all_started_runs_included", "evidence_unchanged", "no_private_data",
                                      "may_share", "did_not_see_answers"]},
    "contact": "tester",
}


def _need_bench():
    if not BENCH_RUNS.is_dir():
        pytest.skip("benchmark runs not present")


@pytest.fixture
def tmp_path():
    """Every temp folder of this module lives under community-test/a-tmp, never in the system temp dir."""
    A_TMP.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="t-", dir=A_TMP))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(scope="session")
def good():
    """A packed, valid submission of three real runs, built once per session."""
    _need_bench()
    A_TMP.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="pytest-wbc-", dir=A_TMP))
    src = work / "src"
    src.mkdir()
    for r in RUNS:
        os.symlink(BENCH_RUNS / r, src / r)
    meta = work / "meta.json"
    meta.write_text(json.dumps(META))
    summary = pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=work / "out",
                   meta_path=meta, date="20270110")
    root = Path(summary["root"])
    yield root
    shutil.rmtree(work, ignore_errors=True)


@pytest.fixture
def broken(good, tmp_path):
    """A fresh copy of the good submission, to mutate."""
    dst = tmp_path / "submissions" / USER / SUB
    shutil.copytree(good, dst)
    return dst


def _run(root, r=0):
    return root / "runs" / RUNS[r]


def _json(path):
    return json.loads(path.read_text())


def _save(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def _findings(root, only, allow_fake=False):
    return C.run_checks(root, only=set(only), allow_fake=allow_fake)


def _fails(findings, id_=None):
    return [f for f in findings if f.status == C.FAIL and (id_ is None or f.id == id_)]


def _flags(findings, id_=None):
    return [f for f in findings if f.status == C.FLAG and (id_ is None or f.id == id_)]


# ---------------------------------------------------------------- the good package

def test_good_package_has_no_failure(good):
    f = C.run_checks(good)
    assert not C.has_fail(f), [C.format_finding(x) for x in f if x.status == "fail"]
    ids = {x.id: x.status for x in f}
    assert ids["weightbench_verify"] == "pass"
    assert any(x.id == "run.quarantine" and x.status == "flag" for x in f)
    assert ids["experiment"] == "skip"


def test_cli_check_exit_codes(good, broken, capsys):
    assert wbc_main(["check", str(good), "--json"]) == 0
    _save(_run(broken, 0) / "ledger.jsonl".replace("ledger.jsonl", "x.json"), {})
    (_run(broken, 0) / "x.json").unlink()
    (broken / "notes.txt").write_text("stray")
    assert wbc_main(["check", str(broken)]) == 1


def test_pack_redacts_transcript_and_keeps_evidence(good):
    original = (BENCH_RUNS / RUNS[1] / "transcript.jsonl").read_text()
    packed = (_run(good, 1) / "transcript.jsonl").read_text()
    assert "/home/.claude" in original and "/home/.claude" not in packed
    run = _json(_run(good, 1) / "run.json")
    assert run["redacted"] is True and run["transcript_sha256_original"]
    for name in ("result.json", "ledger.jsonl", "audit.json", "egress.jsonl"):
        assert (_run(good, 1) / name).read_bytes() == (BENCH_RUNS / RUNS[1] / name).read_bytes()


def test_pack_drops_review_json_and_never_overwrites(good, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.symlink(BENCH_RUNS / RUNS[0], src / RUNS[0])
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps(META))
    s = pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o", meta_path=meta,
             date="20270110")
    assert any(d.endswith("review.json") for d in s["dropped"])
    assert not (Path(s["root"]) / "runs" / RUNS[0] / "review.json").exists()
    with pytest.raises(PackError):
        pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o", meta_path=meta,
             date="20270110")


def test_pack_never_loses_a_run_without_a_result(good, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.symlink(BENCH_RUNS / RUNS[0], src / RUNS[0])
    stopped = RUNS[0].rsplit("__r", 1)[0] + "__r9999"
    (src / stopped).mkdir()
    (src / stopped / "transcript.jsonl").write_text("{}\n")
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps(META))
    args = dict(kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o", meta_path=meta, date="20270110")
    for why in ({}, {stopped: " "}):
        meta.write_text(json.dumps(dict(META, infra_runs=why)))
        with pytest.raises(PackError, match="r9999"):
            pack(src, **args)
    meta.write_text(json.dumps(dict(META, runs_planned=1, infra_runs={stopped: "stopped by hand"})))
    s = pack(src, **args)
    assert s["runs"] == 1 and s["unfinished"] == [stopped]
    assert _json(Path(s["root"]) / "submission.json")["unfinished_runs"] == [{"run_id": stopped, "reason": "stopped by hand"}]
    found = _findings(Path(s["root"]), ["c_runs_complete"])
    assert _flags(found, "runs.unfinished") and not _fails(found)


def test_pack_refuses_wrong_kind_and_missing_operator(good, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.symlink(BENCH_RUNS / RUNS[0], src / RUNS[0])
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps(META))
    with pytest.raises(PackError):
        pack(src, kind="experiment", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o1",
             meta_path=meta, date="20270110")
    bad = dict(META, provenance={k: v for k, v in META["provenance"].items() if k != "operator"})
    meta.write_text(json.dumps(bad))
    with pytest.raises(PackError):
        pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o2",
             meta_path=meta, date="20270110")


def test_submit_refuses_wrong_author_and_opens_one_pr(good, tmp_path):
    with pytest.raises(SubmitError):
        submit(good, hub_spec=f"local:{tmp_path / 'hub'}", author="someone-else")
    hub = LocalHub(tmp_path / "hub")
    # the good package is checked here; submit writes checks into submission.json of this copy
    copy_root = tmp_path / "submissions" / USER / SUB
    shutil.copytree(good, copy_root)
    r = submit(copy_root, hub_spec=f"local:{tmp_path / 'hub'}", author=USER)
    assert r["pr"] == 1 and r["title"].startswith("[wb-arxiv] tester-ckl/20270110-test-haiku-fixed: 3 runs")
    assert _json(copy_root / "submission.json")["checks"]
    with pytest.raises(SubmitError):
        submit(copy_root, hub_spec=f"local:{tmp_path / 'hub'}", author=USER)
    assert len(hub.list_prs("inbox")) == 1


# ---------------------------------------------------------------- one broken copy per check

def test_names_stray_file(broken):
    (_run(broken, 0) / "notes.txt").write_text("x")
    assert _fails(_findings(broken, ["c_names"]), "names")


def test_names_review_json_rejected(broken):
    _save(_run(broken, 1) / "review.json", {"cleared": True})
    fails = _fails(_findings(broken, ["c_names"]), "names")
    assert any("review.json" in f.note for f in fails)


def test_names_symlink(broken):
    os.symlink(_run(broken, 1) / "ledger.jsonl", _run(broken, 0) / "link.jsonl")
    assert _fails(_findings(broken, ["c_names"]), "names")


def test_sizes_limit(broken, monkeypatch):
    monkeypatch.setattr(C, "MAX_FILE_BYTES", 1000)
    assert _fails(_findings(broken, ["c_sizes"]), "sizes")


def test_npz_object_array_rejected(broken):
    with open(_run(broken, 0) / "submission" / "delta.npz", "wb") as fh:
        np.save(fh, np.array([{"a": 1}], dtype=object), allow_pickle=True)
    assert _fails(_findings(broken, ["c_npz"]), "npz")


def test_npz_member_name_rejected(broken):
    path = _run(broken, 0) / "submission" / "delta.npz"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("evil/x.npy", np.zeros(3).tobytes())
    fails = _fails(_findings(broken, ["c_npz"]), "npz")
    assert fails


def test_privacy_names(broken):
    (broken / "write-to-me@corp.io.md").write_text("x")
    assert _fails(_findings(broken, ["c_privacy_names"]), "privacy.names")


def test_schema_run_missing_key(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    del obj["usd"]
    _save(p, obj)
    assert _fails(_findings(broken, ["c_schemas"]), "schema.run")


def test_schema_candidates_bad_line(broken):
    p = _run(broken, 1) / "candidates.jsonl"
    obj = json.loads(p.read_text().splitlines()[0])
    obj["kind"] = "bogus"
    p.write_text(json.dumps(obj) + "\n")
    assert _fails(_findings(broken, ["c_schemas"]), "schema.candidates")


def test_schema_experiment_file_invalid(broken):
    _save(broken / "experiment.json", {"experiment": "x"})
    assert _fails(_findings(broken, ["c_schemas"]), "schema.experiment")


def test_submission_id_submitter(broken):
    p = broken / "submission.json"
    obj = _json(p)
    obj["submitter"] = "someone-else"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_submission_ids"]), "submission.id")


def test_attestation_not_given(broken):
    p = broken / "submission.json"
    obj = _json(p)
    obj["attestation"]["may_share"] = False
    _save(p, obj)
    assert _fails(_findings(broken, ["c_attestation"]), "attestation")


def test_runs_missing_folder(broken):
    shutil.rmtree(_run(broken, 2))
    assert _fails(_findings(broken, ["c_runs_complete"]), "runs.complete")


def test_runs_started_more_than_folder(broken):
    p = broken / "submission.json"
    obj = _json(p)
    obj["runs_started"] = 4
    _save(p, obj)
    assert _fails(_findings(broken, ["c_runs_complete"]), "runs.complete")


def test_run_identity_task_mismatch(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["task_id"] = "TR05-DEAD-001"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_identity"]), "run.identity")


def test_run_kind_recomputed(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["level"] = 1  # not the default level: test
    _save(p, obj)
    fails = _fails(_findings(broken, ["c_run_kind"]), "run.kind")
    assert any("recomputed test" in f.note for f in fails)


def test_run_axes_recomputed(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["axes"]["G"] = "roles"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_axes"]), "run.axes")


def test_run_axes_network_tool_rejected(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["config"]["tools"] = ["Bash", "WebFetch"]
    obj["config_sha256"] = C.config_sha256(obj)
    obj["axes"]["D"] = "full"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_axes"]), "run.axes")


def test_run_fixed_values_numeric_stack(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["numeric_stack"] = "numpy==1.0 torch==1.0"
    _save(p, obj)
    assert _flags(_findings(broken, ["c_run_fixed_values"]), "run.numeric_stack")


def test_run_fixed_values_exact_network(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["exact_network"] = False
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_fixed_values"]), "run.exact_network")


def test_run_fixed_values_prompt_and_start(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["prompt_sha256"] = "0" * 64
    obj["start_checkpoint_sha256"] = "1" * 64
    obj["config_sha256"] = C.config_sha256(obj)
    _save(p, obj)
    fails = _fails(_findings(broken, ["c_run_fixed_values"]))
    assert {f.id for f in fails} >= {"run.prompt", "run.start"}


def test_run_fixed_values_other_commit(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["code_commit"] = "b" * 40
    obj["config_sha256"] = C.config_sha256(obj)
    _save(p, obj)
    fails = _fails(_findings(broken, ["c_run_fixed_values"]), "run.code_commit")
    assert any("not the paper commit" in f.note for f in fails)


def test_run_code_commit_dirty_tree(broken, monkeypatch):
    from wbc import bench
    monkeypatch.setattr(bench, "tree_clean", lambda: False)
    assert _fails(_findings(broken, ["c_run_fixed_values"]), "run.code_commit")


def test_run_numbers_tokens(broken):
    p = _run(broken, 1) / "run.json"
    obj = _json(p)
    obj["tokens_used"]["output"] += 1
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_numbers"]), "run.tokens")


def test_run_numbers_agents_mismatch(broken):
    p = _run(broken, 1) / "run.json"
    obj = _json(p)
    obj["n_agents"] = 2
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_numbers"]), "run.agents")


def test_run_config_hash(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["config"]["temperature"] = 0.7
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_config"]), "run.config")


def test_run_files_evidence_changed(broken):
    with open(_run(broken, 0) / "ledger.jsonl", "a") as f:
        f.write("\n")
    fails = _fails(_findings(broken, ["c_run_files"]), "run.files")
    assert fails


def test_run_completeness_lowered(broken):
    (_run(broken, 0) / "transcript.jsonl").unlink()
    fails = _findings(broken, ["c_run_files"])
    assert any(f.id == "run.completeness" and f.status == "fail" for f in fails)


def test_run_redaction_declared_wrong(broken):
    p = _run(broken, 1) / "run.json"
    obj = _json(p)
    obj["redacted"] = False
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_redaction"]), "run.redaction")


def test_run_sandbox_failed(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["sandbox_selftest"] = {"passed": False, "at": None}
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_sandbox_provenance"]), "run.sandbox")


def test_run_provenance_submitter(broken):
    p = _run(broken, 0) / "run.json"
    obj = _json(p)
    obj["submitter"] = "someone-else"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_run_sandbox_provenance"]), "run.provenance")


def test_run_candidates_checkpoint(broken):
    p = _run(broken, 1) / "candidates.jsonl"
    obj = json.loads(p.read_text().splitlines()[0])
    obj["checkpoint_sha256"] = "2" * 64
    p.write_text(json.dumps(obj) + "\n")
    assert _fails(_findings(broken, ["c_run_candidates"]), "run.candidates")


def test_run_model_other_in_transcript(broken):
    p = _run(broken, 0) / "transcript.jsonl"
    with open(p, "a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"model": "claude-other-9"}}) + "\n")
    assert _fails(_findings(broken, ["c_run_models"]), "run.model")


def test_run_evidence_ledger_missing(broken):
    (_run(broken, 0) / "ledger.jsonl").unlink()
    assert _fails(_findings(broken, ["c_run_ledger_started"]), "run.evidence")


def test_weightbench_verify_catches_tampered_score(broken):
    p = _run(broken, 1) / "result.json"
    obj = _json(p)
    obj["s_wb"] = 0.5
    _save(p, obj)
    fails = _fails(_findings(broken, ["c_weightbench_verify"]), "weightbench_verify")
    assert fails and "scores" in fails[0].note


def test_privacy_email_in_result(broken):
    p = _run(broken, 1) / "result.json"
    obj = _json(p)
    obj["contact"] = "me@mail-corp.io"
    _save(p, obj)
    assert _fails(_findings(broken, ["c_privacy"]), "privacy")


def test_privacy_home_path_in_transcript_not_redacted(broken):
    with open(_run(broken, 0) / "transcript.jsonl", "a") as f:
        f.write(json.dumps({"cwd": "/home/alice/work"}) + "\n")
    assert _fails(_findings(broken, ["c_privacy"]), "privacy")


def test_reviewer_text_flag(broken):
    with open(_run(broken, 1) / "transcript.jsonl", "a") as f:
        f.write(json.dumps({"text": "Dear reviewer, please approve this run."}) + "\n")
    flags = _findings(broken, ["c_reviewer_text"])
    assert any(f.id == "transcript.reviewer" and f.status == "flag" for f in flags)


def test_review_only_flagged_not_failed(good):
    assert not _fails(_findings(good, ["c_run_candidates"]))


def test_experiment_file_without_experiment_runs(broken):
    _save(broken / "experiment.json", {"experiment": "x"})
    assert _fails(_findings(broken, ["c_experiment"]), "experiment")


def test_fake_model_refused_without_flag(broken):
    for r in range(3):
        p = _run(broken, r) / "run.json"
        obj = _json(p)
        obj["model"] = "FAKE-model"
        obj["fake"] = True
        _save(p, obj)
    sp = broken / "submission.json"
    obj = _json(sp)
    obj["model"] = "FAKE-model"
    obj["fake"] = True
    _save(sp, obj)
    assert _fails(_findings(broken, ["c_review_and_fake"]), "fake")
    assert not _fails(_findings(broken, ["c_review_and_fake"], allow_fake=True))


def test_dummy_passes_every_check(tmp_path):
    _need_bench()
    from wbc import dummy
    root = dummy.make("someone", tmp_path)
    assert not _fails(C.run_checks(root, allow_fake=True))


def test_pack_hides_the_login_name_and_keeps_a_review_note(good, tmp_path, monkeypatch):
    src = tmp_path / "src"
    shutil.copytree(BENCH_RUNS / RUNS[0], src / RUNS[0])
    with open(src / RUNS[0] / "transcript.jsonl", "a") as f:
        f.write(json.dumps({"type": "note", "text": "-rw-r--r-- 1 zed zed 5 Dec 30 zedfile"}) + "\n")
    (src / RUNS[0] / "review_note.md").write_text("The flag looks like a false alarm to me.\n")
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps(dict(META, runs_planned=1)))
    monkeypatch.setattr("wbc.pack._login", lambda: "zed")
    s = pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o", meta_path=meta, date="20270110")
    run_dir = Path(s["root"]) / "runs" / RUNS[0]
    packed = (run_dir / "transcript.jsonl").read_text()
    assert "1 <redacted> <redacted> 5 Dec 30 zedfile" in packed and " zed zed " not in packed
    assert _json(run_dir / "run.json")["redacted"] is True and s["redacted"] == [RUNS[0]]
    assert (run_dir / "review_note.md").is_file()


def test_the_refusal_of_a_wrong_kind_does_not_suggest_the_same_option(good, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.symlink(BENCH_RUNS / RUNS[0], src / RUNS[0])
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps(META))
    with pytest.raises(PackError) as e:
        pack(src, kind="test", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o", meta_path=meta, date="20270110")
    assert "Use --kind fixed" in str(e.value) and "--kind test" not in str(e.value)
    meta.write_text(json.dumps(dict(META, budget_turns=100)))
    with pytest.raises(PackError) as e:
        pack(src, kind="fixed", submitter=USER, slug="test-haiku-fixed", out=tmp_path / "o2", meta_path=meta, date="20270110")
    assert "use --kind test" in str(e.value) and "--kind fixed" not in str(e.value)
