"""One test per hole found by the security review of 2026-12-30. No benchmark needed."""
import json
import os
import time

import pytest

from pipeline import approve, common, last_check, prepublish, verify, watch
from pipeline.common import Refused
from tests.test_pipeline_publish import _hub_with_pr, _report_file
from tests.test_pipeline_support import synthetic_report, workdir
from wbc import redact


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
