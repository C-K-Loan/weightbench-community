"""One test per hole found by the security review of 2026-12-30. No benchmark needed."""
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pytest

from pipeline import approve, common, gh_run, last_check, prepublish, verify, watch
from pipeline.common import Refused
from tests.test_pipeline_health import SHA, _approvable, _board, _pr, _publish, _setup
from tests.test_pipeline_publish import _hub_with_pr, _report_file
from tests.test_pipeline_support import (bench_available, build_submission, synthetic_report, verify_args, workdir,
                                         write_json)
from wbc import checks, pack, redact
from wbc.hub import HubError, LocalHub


@pytest.fixture(autouse=True)
def own_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("WBC_BOARD_LOCK", str(tmp_path / "lock"))


def test_one_long_line_does_not_stop_the_scan():
    t = time.time()
    assert redact.scan_text("a" * 3_000_000) == []
    assert redact.scan_text("a." * 1_000_000 + "@" + "a." * 1_000_000 + "1") is not None
    assert time.time() - t < 20


@pytest.mark.parametrize("text, hit", [("write to jane.doe@mail.org now", True), ("x" * 500 + "jane@mail.org", True), ("noreply@anthropic.com", False),
                                       ("a@example.com b", False), ("@pytest.fixture", False), ("a @ b.com", False), ("jane@mail.org,bob@x.de", True)])
def test_emails_are_found_and_removed(text, hit):
    assert (redact.scan_text(text) == ["email"]) is hit
    out = redact.redact_text(text)
    assert ("mail.org" not in out and "x.de" not in out) if hit else out == text


@pytest.mark.parametrize("text", [
    "a.b+runs@mail.org", "jane@mail.eng.uni-x.ac.uk", '{"author": "jane@mail.org"}', "EMAIL=jane@mail.org", "Jane <jane@mail.org>",
    "write to jane@mail.org.", "(jane@mail.org)", "jane@studio.photography", "jane@post.museum", "jane@bk.xn--p1ai", "git log\\njane@mail.org",
    # looks a little like code, but may be an address: removed
    "jane@np.org(home)", "jane@self.de(", "jane@torch.io[1]", "jane@np.company.com(", "jane@self.example.photography", "jane@F.dev_x",
    "jane@mail.photography(work)", "jane@np.photography.", "pos@np.zeros(3) jane@mail.org"])
def test_every_form_of_address_is_removed(text):
    assert redact.scan_text(text) == ["email"]
    out = redact.redact_text(text)
    assert "<redacted-email>" in out and "jane@" not in out and "runs@" not in out


@pytest.mark.parametrize("code", [
    "np.argmax(W2@np.maximum(W1@x+b1,0)+b2)", "pos@np.zeros(16)+neg@np.ones(16)", "np.linalg.eigvals(A-B@K.reshape(1,4))",
    "W@x.T", "h@self.W_dec", "h@self.decoder_weights+b", "h@self.weights[0]", "z = x@torch.nn.functional.relu(y)", "y=W@jnp.tanh(x)",
    "y=W@scipy.special.expit(x)", "y=a@F.relu(x)", "y=a@numpy.abs(x)", "g=W@x.astype(float)", "r=A@v.ravel()"])
def test_matrix_products_are_left_alone(code):
    assert redact.redact_text(code) == code and redact.scan_text(code) == []


def test_fake_entries_never_reach_a_real_board(monkeypatch):
    root = workdir("rev-fake")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha)
    rep["fake"] = True
    monkeypatch.setattr(prepublish, "LocalHub", type("Other", (), {}))   # as if this were the real hub
    with pytest.raises(Refused):
        prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    assert hub.read("results", "board.json") is None


def test_a_test_run_does_not_mark_the_whole_board_as_test_data():
    root = workdir("rev-kind")
    hub, num, sha = _hub_with_pr(root)
    rep = synthetic_report(pr=num, sha=sha)
    rep["kind"] = "test"
    prepublish.prepublish(hub, _report_file(root, rep), root / "tmp")
    assert json.loads(hub.read("board", "data/board.json"))["test_data"] is False


def test_pending_entry_goes_when_the_next_commit_fails_or_the_author_closes():
    root = workdir("rev-gone")
    hub, num, sha = _hub_with_pr(root)
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha)), root / "tmp")
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha, verdict="reject")), root / "tmp")
    assert json.loads(hub.read("results", "board.json"))["entries"] == []
    prepublish.prepublish(hub, _report_file(root, synthetic_report(pr=num, sha=sha)), root / "tmp")
    hub.close_pr("inbox", num, "changed my mind")
    assert approve.reject(hub, num, "ckl", "closed by the author", tmp_dir=root / "t2")["removed"]
    assert json.loads(hub.read("results", "board.json"))["entries"] == []


def test_a_bad_run_cannot_be_called_an_outside_failure(tmp_path):
    ran = {"usage": {"usage": {"output_tokens": 900}}, "s_wb": 0.0}
    (tmp_path / "transcript.jsonl").write_text('{"type": "tool_use"}\n')
    assert not verify.never_worked(tmp_path, ran)
    assert not verify.never_worked(tmp_path, {"usage": {}, "s_wb": 0.0})      # tokens removed, but the log shows a command
    assert not verify.never_worked(tmp_path, None)                           # result removed, but there is a log
    (tmp_path / "transcript.jsonl").write_text("python: can't open file\n")
    assert verify.never_worked(tmp_path, {"usage": {}, "s_wb": 0.0})
    runs = [{"task": t, "counted": c, "infra": i, "quarantined": False} for t, c, i in (("A", 0.9, False), ("B", 0.0, True))]
    assert verify.summarize(runs)["n_tasks"] == 1


def test_deeply_nested_json_is_a_refusal(tmp_path):
    (tmp_path / "x.json").write_text("[" * 200_000)
    with pytest.raises(Refused):
        common.read_json_file(tmp_path / "x.json")


def test_no_report_or_an_odd_one_becomes_a_reject(tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    def last():
        monkeypatch.setattr("sys.argv", ["x", str(path), "--pr", "7", "--sha", "a" * 40, "--author", "jane"])
        last_check.main()
        rep = json.loads(path.read_text())
        assert (rep["verdict"], rep["pr"], rep["author"]) == ("reject", 7, "jane") and not path.is_symlink()
    last()
    path.unlink(); os.symlink("/etc/hostname", path); last()
    path.write_text("{}"); last()
    good = json.dumps(synthetic_report(pr=7))
    path.write_text(good)
    monkeypatch.setattr("sys.argv", ["x", str(path), "--pr", "7", "--sha", "a" * 40, "--author", "jane"])
    last_check.main()
    assert path.read_text() == good


def test_the_list_of_changes_stays_short():
    board = {"entries": [], "changes": [], "updated": ""}
    for i in range(600):
        common.add_change(board, f"c{i}")
    assert len(board["changes"]) == 500 and board["changes"][-1]["text"] == "c599"


def test_watcher_has_a_daily_limit_and_answers_after_a_day_of_failures():
    root = workdir("rev-watch")
    hub, num, sha = _hub_with_pr(root)
    state = {"started": {}, "over_limit": []}
    watch.cycle(hub, state, ["false"])
    state["failed"][f"{num}:{sha}"].update(first=time.time() - 86400, next=0)
    watch.cycle(hub, state, ["false"])
    said = (hub._repo_dir("inbox") / "prs" / str(num) / "comments.jsonl").read_text()
    assert "not your fault" in said and state["started"][str(num)] == sha
    state = {"started": {}, "over_limit": [], "checks": {"testuser": [time.time()] * watch.MAX_CHECKS_PER_DAY}}
    assert watch.cycle(hub, state, ["false"])[0]["action"] == "waits"
    assert watch.cycle(hub, state, ["false"]) == []   # told once, then quiet
    said = (hub._repo_dir("inbox") / "prs" / str(num) / "comments.jsonl").read_text()
    assert said.count("in the queue") == 1 and str(num) not in state["started"]


# ---------------------------------------------------------------- review of 2027-01-01

BENCH_ONLY = pytest.mark.skipif(not bench_available(), reason="benchmark checkout not present")


def _odd_npz(path):
    """An archive whose list names a compression method that does not exist."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("a.npy", b"x" * 20)
    data = bytearray(path.read_bytes())
    for mark, at in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
        data[data.index(mark) + at] = 99
    path.write_bytes(bytes(data))


def test_an_unreadable_archive_member_is_a_finding_not_a_crash(tmp_path):
    pytest.importorskip("numpy")
    _odd_npz(tmp_path / "delta.npz")
    assert checks._npz_problems(tmp_path / "delta.npz")


@BENCH_ONLY
@pytest.mark.parametrize("finding", [{"id": "wbc_c_npz", "status": "fail"}, {"id": "wbc_c_run_kind", "status": "fail"},
                                     {"id": "wbc_privacy_names", "status": "fail"}, None])
def test_nothing_is_graded_unless_all_safety_checks_ran_and_passed(finding, monkeypatch):
    root = workdir("rev-safe")
    build_submission(root / "in")
    real, opened = verify._contract_findings, []

    def findings(*a):
        out = real(*a)
        if finding is None:                                            # one safety check did not report at all
            return [f for f in out if f["id"] != "wbc_sizes"]
        return [f for f in out if f["id"] != finding["id"]] + [{**finding, "note": "x"}]
    monkeypatch.setattr(verify, "_contract_findings", findings)
    monkeypatch.setattr(verify.rescore, "score_run", lambda *a, **k: opened.append(1))
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    assert not opened and rep["verdict"] == "reject"


HIDDEN = [r'{"t":"C:\\Users\\alice\\x"}', r"see C:\Users\alice", "C:/Users/alice/a", r'{"t":"\/home\/alice"}',
          r'{"t":"alice\u0040corp.com"}', r"write alice\u0040corp.com", r'{"t":"\u002fhome\u002falice"}',
          r'{"t":"\u002fhome/\u0061lice"}', r'{"t":"{\"p\": \"C:\\\\Users\\\\alice\"}"}', r'{"t":"C:\\Users\\alice Smith\\x"}']


@pytest.mark.parametrize("text", HIDDEN)
def test_private_data_is_found_however_it_is_written_and_pack_removes_it(text):
    assert redact.scan_text(text)
    out = redact.redact_text(text + "\n" + '{"keep":1}')
    assert redact.scan_text(out) == [] and "alice" not in out and "Smith" not in out and out.endswith('\n{"keep":1}')
    if text.startswith("{"):
        json.loads(out.split("\n")[0])


@pytest.mark.parametrize("text", [r'{"t":"C:\\Users\\<redacted>\\x"}', r"C:\Users\Public\a", r"C:\Users\%USERNAME%",
                                  r're.compile(r"C:\\Users\\[^\\]+")', r'{"t":"\"secret\": make_secret.now(1)"}', r'{"t":"a\/b x\u0040 y"}'])
def test_code_and_placeholders_are_no_false_alarm(text):
    assert redact.scan_text(text) == [] and redact.redact_text(text) == text


def test_a_text_file_that_is_not_utf8_is_refused_and_pack_makes_the_transcript_utf8(tmp_path):
    sub = tmp_path / "u" / "20270110-abc"
    run = sub / "runs" / "r"
    run.mkdir(parents=True)
    for i, data in enumerate(("mail jane@corp.io".encode("utf-16"), "jane@corp.io".encode("utf-16-le"), b"caf\xe9")):
        (run / "review_note.md").write_bytes(data)
        assert any("UTF-8" in f.note for f in checks.run_checks(sub, only={"c_privacy"})), i
    src = tmp_path / "src"
    src.mkdir()
    for i, data in enumerate(('{"a":"jane@corp.io"}\n'.encode("utf-16"), b'{"a":"caf\xe9\x00"}\r\n')):
        (src / "transcript.jsonl").write_bytes(data)
        dst = tmp_path / f"dst{i}"
        assert pack._copy_run(src, dst, "r")["redacted"]
        text = (dst / "transcript.jsonl").read_bytes().decode("utf-8")
        assert "\0" not in text and redact.scan_text(text) == []


@BENCH_ONLY
def test_a_claimed_score_that_is_no_number_does_not_match():
    root = workdir("rev-nan")
    sub = build_submission(root / "in", runs=["TR05-DEAD-001"])
    path = next(sub.glob("runs/*/result.json"))
    path.write_text(json.dumps({**json.loads(path.read_text()), "s_wb": float("nan"), "wall_s": float("inf")}))
    rep = verify.verify_submission(verify_args(root / "in", root / "r.json", root / "work"))
    assert {c["id"]: c["status"] for c in rep["checks"]}["score_match"] == "fail"
    assert rep["runs"][0]["score_claimed"] is None and rep["runs"][0]["wall_s"] is None


@pytest.mark.parametrize("rep", [[], {"summary": 1}, {"checks": 5}, {"runs": [3]}, {"pr": 1, "summary": {}, "runs": 7}])
def test_a_report_of_another_shape_is_an_error_not_a_crash(rep, tmp_path):
    assert common.report_limits_errors(rep)
    (tmp_path / "r.json").write_text(json.dumps(rep))
    assert last_check.problem(tmp_path / "r.json")


def test_a_report_with_a_number_that_is_not_finite_is_out_of_bounds():
    rep = synthetic_report()
    rep["runs"][0]["score_claimed"] = float("nan")
    assert common.report_limits_errors(rep)


def test_one_pull_request_has_one_pending_entry_also_after_a_rename(tmp_path):
    hub, num, sha = _setup(tmp_path)
    _publish(hub, tmp_path, num, sha, sid="20270110-aaa")
    _publish(hub, tmp_path, num, sha, sid="20270110-bbb")
    assert [e["id"] for e in _board(hub)["entries"]] == ["alice/20270110-bbb"]


def test_a_refused_or_incomplete_commit_removes_the_pending_entry(tmp_path):
    hub, num, sha = _setup(tmp_path)
    _publish(hub, tmp_path, num, sha)
    assert gh_run.answer(hub, num, sha, "alice", "incomplete", "a run is missing", tmp_path / "w")["status"] == "incomplete"
    assert _board(hub)["entries"] == [] == _board(hub, "board", "data/board.json")["entries"]


def test_a_missing_state_is_rebuilt_and_a_reject_is_posted_once(tmp_path):
    hub, num, sha = _setup(tmp_path)
    for _ in range(2):
        _publish(hub, tmp_path, num, sha, verdict="reject")
    assert len(hub.comments("inbox", num)) == 1
    assert watch.load_state(tmp_path / "no-state.json", hub)["started"] == {str(num): sha}


def test_a_state_that_cannot_be_written_costs_the_author_nothing(tmp_path):
    hub, num, sha = _setup(tmp_path)
    state = {"started": {}, "over_limit": [], "served": {"alice": 5.0}}

    def full():
        raise OSError(28, "No space left on device")
    with pytest.raises(OSError):
        watch.cycle(hub, state, ["true"], save=full)
    assert state["checks"]["alice"] == [] and state["served"] == {"alice": 5.0}


def test_rejecting_an_approved_pull_request_is_refused_and_approve_closes_it(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    num = _pr(hub, tmp_path)
    _approvable(hub, tmp_path, num, None)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(hub, "close_pr", lambda *a: (_ for _ in ()).throw(ConnectionError()))
        with pytest.raises(ConnectionError):
            approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=tmp_path / "a")
    with pytest.raises(Refused, match="approved"):
        approve.reject(hub, num, "ckl", "close it", tmp_dir=tmp_path / "r")
    assert not any("rejected" in c["text"] for c in _board(hub)["changes"])
    assert approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=tmp_path / "b")["action"] == "closed"
    assert hub.list_prs("inbox")[0]["status"] == "closed"


def test_a_board_that_cannot_be_read_is_a_hub_error(tmp_path, monkeypatch):
    hub = LocalHub(tmp_path / "hub")
    monkeypatch.setattr(hub, "read", lambda *a, **k: None)
    with pytest.raises(HubError):
        common.publish_board(hub, "m", tmp_path)


def _silent_hub(*prs):
    class Hub:
        def list_prs(self, repo):
            return [{"num": n, "sha": SHA, "author": a, "status": "open"} for n, a in prs]

        def comment(self, *a):
            raise ConnectionError()
    return Hub()


def test_a_comment_that_fails_never_stops_the_cycle():
    state = {"started": {}, "over_limit": []}
    acts = watch.cycle(_silent_hub((1, "a"), (2, "a"), (3, "a"), (4, "a"), (5, "b")), state, ["true"])
    assert sorted(state["started"]) == ["1", "2", "3", "5"] and any(a["action"] == "error" for a in acts)
    state = {"started": {}, "over_limit": [], "checks": {"a": [time.time()] * watch.MAX_CHECKS_PER_DAY}}
    watch.cycle(_silent_hub((1, "a"), (5, "b")), state, ["true"])
    assert list(state["started"]) == ["5"]
    state = {"started": {}, "over_limit": [], "failed": {f"1:{SHA}": {"tries": 9, "first": 0, "next": 0}}}
    watch.cycle(_silent_hub((1, "a")), state, ["false"])
    assert state["started"] == {"1": SHA} and state["failed"] == {}


def test_an_author_name_that_is_not_one_is_never_started(tmp_path):
    state = {"started": {}, "over_limit": []}
    acts = watch.cycle(_silent_hub((1, "--repo=x")), state, ["true"])
    assert state["started"] == {} and [a["action"] for a in acts] == ["skipped"]


def test_leftovers_are_removed_while_the_watcher_runs(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(watch, "remove_leftovers", lambda t: calls.append(1))
    monkeypatch.setattr(watch.common, "make_hub", lambda spec: LocalHub(tmp_path / "hub"))
    watch.main(["--hub", "x", "--state", str(tmp_path / "s.json"), "--run", "true", "--interval", "0",
                "--cycles", str(2 * watch.LEFTOVER_EVERY)])
    assert len(calls) == 2


def _gh_job(monkeypatch, conclusion, minutes, step, delete_fails=False):
    """gh_run with a GitHub whose one job ended like this."""
    lists = []

    def fake_gh(*args):
        if args[:2] == ("run", "list"):
            lists.append(1)
            return "[]" if len(lists) == 1 else json.dumps([{"databaseId": 7, "displayTitle": f"verify pr 1 {lists_sha[0]}",
                                                              "status": "completed", "conclusion": conclusion, "url": "u"}])
        if args[:2] == ("run", "view"):
            return json.dumps({"jobs": [{"startedAt": "2027-01-01T00:00:00Z", "completedAt": f"2027-01-01T00:{minutes:02d}:10Z",
                                         "steps": [{"name": "verify inside the sandbox (no network)", "conclusion": step}]}]})
        if args[:2] == ("release", "delete") and delete_fails:
            raise RuntimeError("gh release delete: away")
        if args[:2] == ("run", "download"):
            write_json(Path(args[args.index("--dir") + 1]) / "report.json", synthetic_report(pr=1, sha=lists_sha[0], author="alice"))
        return ""
    lists_sha = []
    monkeypatch.setattr(gh_run, "gh", fake_gh)
    monkeypatch.setattr(gh_run.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(gh_run.fetch, "fetch", lambda hub, pr, at, out: (lists_sha.append(at), write_json(out / "x", {})))


@pytest.mark.parametrize("conclusion, minutes, step, status", [
    ("cancelled", 30, "cancelled", "refused"),   # the job's limit cut the check: answered
    ("cancelled", 30, "skipped", "failed"),      # the check never started: ours
    ("cancelled", 3, "cancelled", "failed"),     # stopped by hand: ours
    ("failure", 5, "skipped", "failed")])
def test_a_job_over_its_time_limit_is_answered_an_outage_is_not(tmp_path, monkeypatch, conclusion, minutes, step, status):
    hub, num, sha = _setup(tmp_path)
    _gh_job(monkeypatch, conclusion, minutes, step)
    assert gh_run.run(hub, num, sha, "alice", "o/r", tmp_path / "w", step=0)["status"] == status
    assert len(hub.comments("inbox", num)) == (status == "refused")


def test_a_release_that_cannot_be_removed_keeps_the_result(tmp_path, monkeypatch):
    hub, num, sha = _setup(tmp_path)
    _gh_job(monkeypatch, "success", 5, "success", delete_fails=True)
    assert gh_run.run(hub, num, sha, "alice", "o/r", tmp_path / "w", step=0)["status"] == "ok"


def test_the_wait_is_longer_than_the_job_and_the_watcher_waits_longer_still(tmp_path):
    workflow = (Path(__file__).parent.parent / ".github" / "workflows" / "verify.yml").read_text()
    assert f"timeout-minutes: {gh_run.JOB_MINUTES}\n" in workflow and f"name: {gh_run.CHECK_STEP}" in workflow
    assert gh_run.JOB_MINUTES * 60 < gh_run.LONG_WAIT < gh_run.LONG_DEADLINE < gh_run.START_LIMIT
    hub, num, sha = _setup(tmp_path)
    code = "import os, sys; sys.exit(os.environ['WBC_START_LIMIT'] != '77')"
    watch.cycle(hub, state := {"started": {}, "over_limit": []}, [sys.executable, "-c", code], timeout=77)
    assert str(num) in state["started"]
