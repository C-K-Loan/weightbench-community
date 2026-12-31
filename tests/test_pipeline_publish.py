"""prepublish, approve, reject, watch: against a LocalHub in b-tmp. No network, no HF, no GitHub."""
import json
import shutil
import sys
from pathlib import Path

import pytest

from pipeline import approve, common, prepublish, watch
from pipeline.common import Refused
from tests.test_pipeline_support import (HEX40, build_submission, open_pr_fixture, synthetic_report, workdir,
                                         write_json, bench_available, verify_args)
from wbc.hub import LocalHub
from pipeline import verify


def _hub_with_pr(root, author="testuser", sid="20270110-b-test"):
    hub = LocalHub(root / "hub")
    src = root / "src"
    build_submission(src, user=author, sid=sid)
    num = open_pr_fixture(hub, src, author=author)
    sha = hub.list_prs("inbox")[-1]["sha"]
    return hub, num, sha


def _report_file(root, rep):
    return write_json(root / "report.json", rep)


def test_pass_report_adds_pending_entry_and_keeps_the_report():
    root = workdir("pub-pass")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha)
    res = prepublish.prepublish(hub, _report_file(root, rep), root / "tmp", now="2027-01-10T09:00:00Z")
    assert res["action"] == "pending"
    board = json.loads(hub.read("results", "board.json"))
    entry = board["entries"][0]
    assert entry["id"] == "testuser/20270110-b-test" and entry["status"] == "pending"
    assert entry["per_task"] == {"TR05-DEAD-001": 1.0}
    assert json.loads(hub.read("board", "data/board.json")) == board
    assert json.loads(hub.read("results", f"reports/{num}.json"))["sha"] == sha


def test_reject_report_comments_only():
    root = workdir("pub-reject")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha, verdict="reject")
    rep["checks"] = [{"id": "run_files", "status": "fail", "note": "review.json present"}]
    res = prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    assert res["action"] == "comment"
    assert hub.read("results", "board.json") is None
    comments = (hub._repo_dir("inbox") / "prs" / str(num) / "comments.jsonl").read_text()
    assert "run_files" in comments


def test_stale_sha_is_refused():
    root = workdir("pub-stale")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha="c" * 40)
    with pytest.raises(Refused):
        prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")


def test_invalid_report_is_refused_before_anything_is_written():
    root = workdir("pub-invalid")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha)
    rep["extra"] = 1                                   # additionalProperties false
    with pytest.raises(Refused):
        prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    assert hub.read("results", "board.json") is None


def test_approved_entry_is_not_replaced():
    root = workdir("pub-approved")
    hub, num, sha = _hub_with_pr(root)
    board = {"schema": "wbc-board/0.1", "updated": "2027-01-01T00:00:00Z", "test_data": False, "changes": [],
             "entries": [{"id": "testuser/20270110-b-test", "status": "approved", "pr": num, "author": "testuser",
                          "kind": "fixed", "level": "L2", "fake": False,
                          "system": {"model": "claude-haiku-5-5", "harness": "claude-code",
                                     "harness_version": "2.1.358", "reasoning_effort": None},
                          "mean": 1.0, "lo": 1.0, "hi": 1.0, "n_runs": 1, "n_tasks": 1, "repeats": 1,
                          "flagged": 0, "infra": 0, "per_task": {"TR05-DEAD-001": 1.0},
                          "submitted_at": "2027-01-01T00:00:00Z", "approved_at": "2027-01-02T00:00:00Z",
                          "approved_by": "ckl", "trace_path": "submissions/testuser/20270110-b-test"}]}
    hub.commit("results", {"board.json": write_json(root / "b.json", board)}, "seed")
    rep = synthetic_report(pr=num, sha=sha)
    with pytest.raises(Refused):
        prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")


def test_author_cannot_approve_own_submission_unless_recorded():
    root = workdir("approve-self")
    hub, num, sha = _hub_with_pr(root)
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha)), root / "tmp")
    with pytest.raises(Refused):
        approve.approve(hub, num, "testuser", own_runs=False, tmp_dir=root / "a")


def test_approve_compares_hashes_and_copies_to_runs():
    root = workdir("approve-ok")
    hub, num, sha = _hub_with_pr(root)
    rep = _real_report(root, hub, num, sha)
    prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    res = approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=root / "a")
    assert res["action"] == "approved"
    board = json.loads(hub.read("results", "board.json"))
    entry = board["entries"][0]
    assert entry["status"] == "approved" and entry["approved_by"] == "ckl"
    assert entry["trace_path"] == "submissions/testuser/20270110-b-test"
    assert hub.read("runs", "submissions/testuser/20270110-b-test/submission.json") is not None


def test_approve_refuses_when_a_run_file_differs_from_the_report():
    root = workdir("approve-tamper")
    hub, num, sha = _hub_with_pr(root)
    rep = _real_report(root, hub, num, sha)
    rep["runs"][0]["files"]["result.json"] = "0" * 64
    prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    with pytest.raises(Refused):
        approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=root / "a")


def test_own_runs_is_recorded_in_changes():
    root = workdir("approve-own")
    hub, num, sha = _hub_with_pr(root)
    rep = _real_report(root, hub, num, sha)
    prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    approve.approve(hub, num, "testuser", own_runs=True, tmp_dir=root / "a")
    board = json.loads(hub.read("results", "board.json"))
    assert "(own runs)" in board["changes"][-1]["text"]


def test_reject_removes_pending_entry_and_closes_pr():
    root = workdir("approve-reject")
    hub, num, sha = _hub_with_pr(root)
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha)), root / "tmp")
    approve.reject(hub, num, "ckl", "fails the rescore review", tmp_dir=root / "r")
    board = json.loads(hub.read("results", "board.json"))
    assert board["entries"] == []
    assert "rejected pull request" in board["changes"][-1]["text"]
    assert next(p for p in hub.list_prs("inbox") if p["num"] == num)["status"] == "closed"


def _real_report(root, hub, num, sha):
    """A report whose run hashes match the PR tree (graded for real when the benchmark is there)."""
    if bench_available():
        local = workdir("real-report")
        shutil.copytree(hub._repo_dir("inbox") / "prs" / str(num) / "files", local / "in")
        rep = verify.verify_submission(verify_args(local / "in", local / "r.json", local / "work", pr=num, sha=sha))
    else:
        from pipeline.approve import _tree_hashes
        sub = hub._repo_dir("inbox") / "prs" / str(num) / "files" / "submissions" / "testuser" / "20270110-b-test"
        rep = synthetic_report(pr=num, sha=sha)
        rep["runs"] = [{**rep["runs"][0], "run_id": d.name, "task": d.name.split("__")[0],
                        "files": _tree_hashes(d)} for d in sorted((sub / "runs").iterdir())]
        rep["summary"]["n_runs"] = len(rep["runs"])
        rep["summary"]["n_tasks"] = len(rep["runs"])
    rep["verdict"] = "pass"          # the grading checks are tested elsewhere; here the mechanics are tested
    return rep


def test_watch_starts_once_per_sha_and_limits_open_prs(tmp_path_factory=None):
    root = workdir("watch")
    hub = LocalHub(root / "hub")
    for i in range(4):
        src = root / f"s{i}"
        build_submission(src, user="alice", sid=f"2027010{i + 1}-slug{i}")
        open_pr_fixture(hub, src, author="alice")
    log = root / "log.txt"
    template = [sys.executable, "-B", "-c", "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')",
                str(log), "{num}"]
    state = watch.load_state(root / "state.json")
    acts = watch.cycle(hub, state, template)
    started = [a for a in acts if a["action"] == "started"]
    assert len(started) == 3
    assert [a["action"] for a in acts].count("over_limit") == 1
    again = watch.cycle(hub, state, template)
    assert again == [a for a in again if a["action"] == "over_limit"]   # nothing restarted
    assert log.read_text().split() == ["1", "2", "3"]


def test_watch_restarts_when_the_sha_changes(tmp_path_factory=None):
    root = workdir("watch-sha")
    hub = LocalHub(root / "hub")
    src = root / "s"
    build_submission(src, user="bob", sid="20270110-bob-one")
    num = open_pr_fixture(hub, src, author="bob")
    log = root / "log.txt"
    template = [sys.executable, "-B", "-c", "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + ' ' + sys.argv[3] + '\\n')",
                str(log), "{num}", "{sha}"]
    state = watch.load_state(root / "state.json")
    watch.cycle(hub, state, template)
    # a new commit on the pull request
    (src / "extra.txt").write_text("x")
    hub.update_pr("inbox", num, src)
    watch.cycle(hub, state, template)
    lines = log.read_text().splitlines()
    assert len(lines) == 2 and lines[0].split()[0] == lines[1].split()[0] == str(num)
    assert lines[0] != lines[1]


def test_watch_template_is_split_without_a_shell():
    assert watch.argv_for(["gh", "workflow", "run", "x.yml", "-f", "pr={num}", "-f", "sha={sha}"], 7, "ab" * 20)[-2:] \
        == ["-f", "sha=" + "ab" * 20]


def test_watch_passes_the_author_and_pauses_after_a_failed_start(tmp_path):
    from pipeline import watch
    assert watch.argv_for(["a={author}", "{num}"], 7, "ab" * 20, "x{num}") == ["a=x{num}", "7"]

    class Hub:
        def comment(self, *a): pass
        def list_prs(self, repo):
            return [{"num": 1, "sha": "ab" * 20, "author": "u", "status": "open"}]
    state = {"started": {}, "over_limit": []}
    runs = [len(watch.cycle(Hub(), state, ["false"])) for _ in range(5)]
    assert runs == [1, 0, 0, 0, 0]   # tried again only after a pause
    state = {"started": {}, "over_limit": []}
    assert [len(watch.cycle(Hub(), state, ["true"])) for _ in range(2)] == [1, 0]


def test_a_run_that_is_in_the_dataset_is_answered_and_gets_no_entry():
    root = workdir("pub-twice")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha)
    prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")   # an earlier commit was fine and gray
    assert json.loads(hub.read("results", "board.json"))["entries"]
    rep["runs"][0]["log_sha256"] = "d" * 64
    old = {"author": "somebody", "run_id": "TR05-DEAD-001__m__s0__r7", "transcript_sha256": "d" * 64, "path": "submissions/somebody/20270101-old/runs/x"}
    (root / "i").write_text(json.dumps(old) + "\n"); hub.commit("runs", {"index.jsonl": root / "i"}, "old")
    res = prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    assert res["action"] == "comment" and json.loads(hub.read("results", "board.json"))["entries"] == []
    assert "already in the dataset" in (hub._repo_dir("inbox") / "prs" / str(num) / "comments.jsonl").read_text()


def test_an_experiment_has_one_score_per_setting_on_the_board():
    from pipeline import common
    from pipeline.approve import experiment_sides
    row = lambda task, value, score, infra=False: {"experiment": "turns", "field_changed": "budget_turns", "field_value": value, "task": task, "score": score, "infra": infra}
    got = experiment_sides([row("A", "200", 1.0), row("A", "200", 0.0), row("B", "200", 1.0), row("A", "5", 0.0), row("B", "5", 0.5), row("B", "5", 1.0, True)])
    assert got == {"name": "turns", "field": "budget_turns", "sides": [{"value": "200", "mean": 0.75, "runs": 3}, {"value": "5", "mean": 0.25, "runs": 2}]}
    assert experiment_sides([{"infra": False, "task": "A", "score": 1.0}]) is None
    assert common.board_limits_errors({"entries": [{"id": "x", "n_runs": 1, "n_tasks": 1, "repeats": 1, "flagged": 0, "infra": 0, "pr": 1, "experiment": {"sides": [{"value": "5", "mean": 2.0, "runs": 1}]}}]})


# ---------------------------------------------------------------- the answer to a submission that passed

def _comments(hub, num):
    path = hub._repo_dir("inbox") / "prs" / str(num) / "comments.jsonl"
    return [json.loads(x)["text"] for x in path.read_text().splitlines()] if path.exists() else []


def _flagged_report(num, sha):
    rep = synthetic_report(pr=num, sha=sha)
    rep["runs"][0].update(quarantined=True, counted=0.0, flags=["suspect"])
    rep["summary"].update(flagged=1, mean=0.0, lo=0.0, hi=0.0)
    rep["checks"] += [{"id": "flagged_runs", "status": "flag", "note": "1 runs quarantined (count 0)"},
                      {"id": "wbc_run_quarantine", "status": "flag",
                       "note": "TR05-DEAD-001__claude-haiku-5-5__s0__r62: quarantined, ask @someone"}]
    return rep


def test_a_pass_with_a_flag_is_answered_once():
    root = workdir("pub-answer-flag")
    hub, num, sha = _hub_with_pr(root)
    path = _report_file(root, _flagged_report(num, sha))
    assert prepublish.prepublish(hub, path, root / "tmp")["comment"] == "posted"
    (text,) = _comments(hub, num)
    assert "(1 check passed)" in text and "1 run on 1 task" in text
    assert "A flagged run counts 0." in text
    assert "quarantined, ask (at)someone" in text and "@" not in text and "1 runs" not in text
    assert '"pending approval": https://ckl-weightbench-board.static.hf.space/community.html' in text
    assert text.endswith("You do not have to do anything.")
    assert prepublish.prepublish(hub, path, root / "tmp")["comment"] == "already posted"
    assert len(_comments(hub, num)) == 1


def test_a_clean_pass_is_answered_without_flag_lines():
    root = workdir("pub-answer-clean")
    hub, num, sha = _hub_with_pr(root)
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha)), root / "tmp")
    (text,) = _comments(hub, num)
    assert "passed the check" in text and "lag" not in text and "pending approval" in text


def test_a_failed_comment_keeps_the_entry_and_is_no_failure(monkeypatch, capsys):
    root = workdir("pub-answer-fails")
    hub, num, sha = _hub_with_pr(root)

    def down(*a, **k):
        raise RuntimeError("hub is away")
    path = _report_file(root, synthetic_report(pr=num, sha=sha))
    with monkeypatch.context() as m:
        m.setattr(hub, "comment", down)
        res = prepublish.prepublish(hub, path, root / "tmp")
    assert res["action"] == "pending" and res["comment"] == "failed"
    assert json.loads(hub.read("results", "board.json"))["entries"][0]["status"] == "pending"
    assert "NOT posted" in capsys.readouterr().err
    assert prepublish.prepublish(hub, path, root / "tmp")["comment"] == "posted"   # a later run of the same commit makes up for it
    assert len(_comments(hub, num)) == 1


def test_the_answer_stays_within_the_limit_and_keeps_its_end():
    rep = synthetic_report()
    rep["checks"] += [{"id": "wbc_run_budget", "status": "flag", "note": f"run {i}: " + "x" * 280} for i in range(200)]
    text = prepublish.passed_text(rep)
    assert len(text) <= prepublish.COMMENT_LIMIT
    assert "more, see the check's report" in text and prepublish.BOARD_URL in text
    assert text.endswith("You do not have to do anything.")
