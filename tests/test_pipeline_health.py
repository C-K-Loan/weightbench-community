"""One test per problem of the pipeline review of 2026-12-31. No benchmark, no network."""
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from pipeline import approve, backfill_old_rows, common, gh_run, prepublish, watch
from pipeline.common import Refused
from tests.test_pipeline_support import open_pr_fixture, synthetic_report, write_json
from wbc import hub as hubmod
from wbc.hub import LocalHub

ROOT = Path(__file__).resolve().parent.parent
SHA = "ab" * 20
SID = "20270110-b-test"


@pytest.fixture(autouse=True)
def own_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("WBC_BOARD_LOCK", str(tmp_path / "lock"))


def _pr(hub, root, author="alice", n=1):
    src = root / f"src-{author}-{n}"
    write_json(src / "submissions" / author / SID / "submission.json", {"runs": ["T__m__s0__r1"], "n": n})
    return open_pr_fixture(hub, src, author=author)


def _setup(tmp_path, author="alice"):
    hub = LocalHub(tmp_path / "hub")
    num = _pr(hub, tmp_path, author)
    return hub, num, hub.list_prs("inbox")[-1]["sha"]


def _publish(hub, tmp_path, num, sha, author="alice", sid=SID, **change):
    rep = synthetic_report(pr=num, sha=sha, author=author, sid=sid)
    rep.update(change)
    return prepublish.prepublish(hub, write_json(tmp_path / "rep.json", rep), tmp_path / "tmp")


def _entry(eid, status="approved", pr=9):
    return {"id": eid, "status": status, "pr": pr, "author": eid.split("/")[0], "kind": "fixed", "level": "L2", "fake": False,
            "system": {"model": "m", "harness": "h", "harness_version": "1", "reasoning_effort": None},
            "mean": 0.0, "lo": 0.0, "hi": 0.0, "n_runs": 1, "n_tasks": 1, "repeats": 1, "flagged": 0, "infra": 0,
            "per_task": {"TR05-DEAD-001": 0.0}, "submitted_at": "2027-01-01T00:00:00Z", "approved_at": None,
            "approved_by": None, "trace_path": None}


def _put_board(hub, tmp_path, *entries):
    board = {"schema": "wbc-board/0.1", "updated": "2027-01-01T00:00:00Z", "test_data": False, "changes": [], "entries": list(entries)}
    f = write_json(tmp_path / "seed.json", board)
    hub.commit("results", {"board.json": f}, "seed")
    hub.commit("board", {"data/board.json": f}, "seed")


def _board(hub, repo="results", path="board.json"):
    return json.loads(hub.read(repo, path))


# ---------------------------------------------------------------- 1: reading and writing the hub

def _fake_hf(monkeypatch, tmp_path, state):
    """The library's error classes as they really relate, and a download that serves a stale copy when the hub is away."""
    class EntryNotFoundError(Exception):
        pass

    class LocalEntryNotFoundError(FileNotFoundError, EntryNotFoundError):
        pass

    class HfHubHTTPError(Exception):
        def __init__(self, code=500):
            self.response = types.SimpleNamespace(status_code=code)

    class RemoteEntryNotFoundError(HfHubHTTPError, EntryNotFoundError):
        pass

    (tmp_path / "cached").write_bytes(b"old copy")

    def hf_hub_download(repo_id, path, repo_type=None, revision=None):
        if state["mode"] == "missing":
            raise RemoteEntryNotFoundError(404)
        if state["mode"] == "not reached":
            raise LocalEntryNotFoundError()
        return str(tmp_path / "cached")

    class HfApi:
        def repo_info(self, *a, **k):
            if state["mode"] == "away":
                raise ConnectionError("hub is away")
            return types.SimpleNamespace(sha=state["head"])

        def create_commit(self, parent_commit=None, **k):
            if parent_commit is not None and parent_commit != state["head"]:
                raise HfHubHTTPError(412)

    errors = types.SimpleNamespace(EntryNotFoundError=EntryNotFoundError, RemoteEntryNotFoundError=RemoteEntryNotFoundError,
                                   HfHubHTTPError=HfHubHTTPError, LocalEntryNotFoundError=LocalEntryNotFoundError)
    top = types.SimpleNamespace(HfApi=HfApi, hf_hub_download=hf_hub_download, errors=errors, utils=errors,
                                CommitOperationAdd=lambda **k: k, CommitOperationDelete=lambda **k: k)
    for name, mod in (("huggingface_hub", top), ("huggingface_hub.errors", errors), ("huggingface_hub.utils", errors)):
        monkeypatch.setitem(sys.modules, name, mod)


def test_hub_read_raises_when_the_hub_is_not_reached_and_is_none_only_for_a_missing_file(tmp_path, monkeypatch):
    state = {"mode": "away", "head": "a" * 40}
    _fake_hf(monkeypatch, tmp_path, state)
    hub = hubmod.HFHub("me")
    with pytest.raises(ConnectionError):          # the old copy on disk is not handed out
        hub.read("runs", "index.jsonl")
    state["mode"] = "not reached"
    with pytest.raises(FileNotFoundError):
        hub.read("runs", "index.jsonl")
    state["mode"] = "missing"
    assert hub.read("runs", "index.jsonl") is None
    with pytest.raises(hubmod.Moved):
        hub.commit("runs", {}, "m", parent="b" * 40)
    hub.commit("runs", {}, "m", parent=state["head"])


class Racing(LocalHub):
    """Another writer gets in right after the first read of one file."""
    def race(self, repo, path, other):
        self.pending = (repo, path, other)

    def read(self, repo, path, revision=None):
        out = super().read(repo, path, revision)
        if getattr(self, "pending", None) and self.pending[:2] == (repo, path):
            other, self.pending = self.pending[2], None
            other()
        return out


def test_a_write_in_between_is_not_overwritten(tmp_path):
    hub = Racing(tmp_path / "hub")
    num = _pr(hub, tmp_path)
    sha = hub.list_prs("inbox")[0]["sha"]
    _put_board(hub, tmp_path)
    hub.race("results", "board.json", lambda: _put_board(LocalHub(hub.root), tmp_path, _entry("bob/20270101-other")))
    _publish(hub, tmp_path, num, sha)
    ids = {e["id"] for e in _board(hub)["entries"]}
    assert ids == {f"alice/{SID}", "bob/20270101-other"} == {e["id"] for e in _board(hub, "board", "data/board.json")["entries"]}


def _approvable(hub, tmp_path, num, sha):
    """A gray entry whose report matches the files of the pull request."""
    sub = hub._repo_dir("inbox") / "prs" / str(num) / "files" / "submissions" / "alice" / SID
    run = sub / "runs" / "TR05-DEAD-001__m__s0__r1"
    write_json(run / "run.json", {"run_id": run.name})
    meta = json.loads((sub.parents[3] / "meta.json").read_text())
    meta["sha"] = hubmod.tree_sha(hubmod.tree_entries(sub.parents[2]))
    write_json(sub.parents[3] / "meta.json", meta)
    rep = synthetic_report(pr=num, sha=meta["sha"], author="alice")
    rep["runs"][0].update(run_id=run.name, files=approve._tree_hashes(run))
    prepublish.prepublish(hub, write_json(tmp_path / "rep.json", rep), tmp_path / "tmp")


def _index(hub, tmp_path, *rows):
    f = tmp_path / "idx"
    f.write_text("".join(json.dumps(r) + "\n" for r in rows))
    hub.commit("runs", {"index.jsonl": f}, "seed")


def _row(path, run_id="x__m__s0__r9"):
    return {"author": "bob", "run_id": run_id, "path": path}


def test_approve_keeps_a_row_that_arrives_while_it_works(tmp_path):
    hub = Racing(tmp_path / "hub")
    num = _pr(hub, tmp_path)
    _approvable(hub, tmp_path, num, None)
    _index(hub, tmp_path, _row("submissions/bob/a/runs/1"))
    hub.race("runs", "index.jsonl", lambda: _index(LocalHub(hub.root), tmp_path, _row("submissions/bob/a/runs/1"), _row("submissions/bob/b/runs/2", "y__m__s0__r8")))
    approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=tmp_path / "a")
    assert len(hub.read("runs", "index.jsonl").splitlines()) == 3


def test_approve_never_makes_the_index_shorter_unless_asked(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    num = _pr(hub, tmp_path)
    _approvable(hub, tmp_path, num, None)
    mine = [_row(f"submissions/alice/{SID}/runs/{i}") for i in (1, 2)]   # two old rows of this submission, one new one
    _index(hub, tmp_path, *mine)
    with pytest.raises(Refused, match="shrink"):
        approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=tmp_path / "a")
    assert len(hub.read("runs", "index.jsonl").splitlines()) == 2
    approve.approve(hub, num, "ckl", own_runs=False, tmp_dir=tmp_path / "b", allow_fewer=True)
    assert len(hub.read("runs", "index.jsonl").splitlines()) == 1


def test_a_board_with_fewer_approved_entries_is_not_written(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    _put_board(hub, tmp_path, _entry("bob/20270101-other"))
    rev = hub.head("results")
    board = common.read_board(hub, rev)
    board["entries"] = []
    with pytest.raises(Refused, match="fewer approved"):
        common.write_board(hub, board, "m", tmp_path / "w", parent=rev)
    assert _board(hub)["entries"]
    common.write_board(hub, board, "m", tmp_path / "w", parent=rev, allow_fewer=True)
    assert _board(hub, "board", "data/board.json")["entries"] == []


# ---------------------------------------------------------------- 2: the 18 tasks

def test_python_and_the_page_have_the_same_18_main_tasks():
    js = (ROOT / "board" / "app.js").read_text()
    block = js[js.index("const MAIN_TASKS = ["):]
    assert prepublish.MAIN_TASKS == re.findall(r'"(TR0\d-[A-Z0-9]+-\d{3})"', block[:block.index("];")])
    assert len(prepublish.MAIN_TASKS) == 18
    run = synthetic_report()["runs"][0]
    runs = [{**run, "task": t, "counted": c} for t in prepublish.MAIN_TASKS for c in (0.0, 1.0)]
    rep = synthetic_report(runs=runs)
    entry = prepublish.pending_entry(rep, "now")
    assert entry["se_runs"] == pytest.approx((18 * 0.25) ** 0.5 / 18) and entry["mean"] == 0.5 and entry["repeats"] == 2


# ---------------------------------------------------------------- 3: the watcher's state

def _template(tmp_path, code="pass"):
    return [sys.executable, "-B", "-c", f"import sys; open(sys.argv[1], 'a').write(sys.argv[2] + ' '); {code}", str(tmp_path / "log"), "{num}"]


def _started(tmp_path):
    return (tmp_path / "log").read_text().split() if (tmp_path / "log").exists() else []


def test_a_broken_state_is_kept_and_rebuilt_from_the_hub(tmp_path, monkeypatch):
    hub = LocalHub(tmp_path / "hub")
    done, rejected, new = (_pr(hub, tmp_path, a) for a in ("a", "b", "c"))
    shas = {p["num"]: p["sha"] for p in hub.list_prs("inbox")}
    hub.commit("results", {f"reports/{done}.json": write_json(tmp_path / "r.json", {"sha": shas[done]})}, "report")
    hub.comment("inbox", rejected, f"verdict reject at {shas[rejected][:12]} (pipeline x)")
    hub.comment("inbox", new, "verdict reject at 000000000000 (an older commit)")
    path = tmp_path / "state.json"
    path.write_text('{"started": {')
    with monkeypatch.context() as m:              # the hub is away during the rebuild: nothing is started, not even later
        m.setattr(hub, "list_prs", lambda repo: (_ for _ in ()).throw(ConnectionError()))
        with pytest.raises(ConnectionError):
            watch.load_state(path, hub)
    state = watch.load_state(path, hub)
    assert [p.read_text() for p in tmp_path.glob("state.json.broken-*")] == ['{"started": {']
    watch.cycle(hub, state, _template(tmp_path))
    assert _started(tmp_path) == [str(new)]


def test_the_loop_survives_a_disk_that_cannot_be_written(tmp_path, monkeypatch):
    hub = LocalHub(tmp_path / "hub")
    _pr(hub, tmp_path)
    real, calls = watch.save_state, []

    def full(path, state):
        calls.append(1)
        if len(calls) <= 2:
            raise OSError(28, "No space left on device")
        real(path, state)

    def no_print(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(watch, "save_state", full)
    monkeypatch.setattr(watch, "print", no_print, raising=False)
    monkeypatch.setattr(watch.common, "make_hub", lambda spec: hub)
    run = " ".join(f"'{t}'" if " " in t else t for t in [sys.executable, "-c", "pass"])
    assert watch.main(["--hub", "x", "--state", str(tmp_path / "state.json"), "--run", run, "--interval", "0", "--cycles", "3"]) == 0
    assert json.loads((tmp_path / "state.json").read_text())["started"]


# ---------------------------------------------------------------- 4 and 5: whose fault, whose turn

def test_our_failures_cost_the_author_nothing_and_are_tried_for_a_day(tmp_path, monkeypatch):
    hub, num, sha = _setup(tmp_path)
    now = [1000.0]
    monkeypatch.setattr(watch.time, "time", lambda: now[0])
    state, pauses = {"started": {}, "over_limit": []}, []
    while str(num) not in state["started"]:
        assert watch.cycle(hub, state, ["false"])[0]["rc"] == 1
        assert state["checks"]["alice"] == []
        if f"{num}:{sha}" in state["failed"]:
            pauses.append(state["failed"][f"{num}:{sha}"]["next"] - now[0])
            assert watch.cycle(hub, state, ["false"]) == []          # not before the pause is over
            assert len(hub.comments("inbox", num)) == (len(pauses) >= 3)   # told once, after the third failure
        now[0] += pauses[-1]
    assert pauses[:4] == [60, 120, 240, 480] and pauses[-1] == 3600 and 86400 <= now[0] - 1000 <= 86400 + 3 * 3600
    early, text = hub.comments("inbox", num)
    assert "our side" in early and sha[:12] not in early              # no commit named: a rebuilt state must not take it for an answer
    assert "not your fault" in text and sha[:12] in text


def test_authors_take_turns_oldest_first(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    for n in range(3):
        _pr(hub, tmp_path, "alice", n)
    _pr(hub, tmp_path, "bob")
    watch.cycle(hub, {"started": {}, "over_limit": []}, _template(tmp_path))
    assert _started(tmp_path) == ["1", "4", "2", "3"]


def test_the_maintainer_has_his_own_daily_limit(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    mine, other = _pr(hub, tmp_path, "CKL"), _pr(hub, tmp_path, "bob")
    used = [time.time()] * 12
    state = {"started": {}, "over_limit": [], "checks": {"CKL": list(used), "bob": list(used)}}
    watch.cycle(hub, state, _template(tmp_path))
    assert _started(tmp_path) == [str(mine)] and "at most 12" in hub.comments("inbox", other)[0]
    assert watch.MAINTAINER_CHECKS_PER_DAY == 40


@pytest.mark.parametrize("files, status", [({"submissions/alice/20270110-b-test/x.json": "{}"}, "incomplete"),
                                           ({"other/@bob.json": "{}"}, "refused")])
def test_incomplete_and_refused_are_answered_once_per_commit(tmp_path, files, status):
    hub = LocalHub(tmp_path / "hub")
    for name, text in files.items():
        (tmp_path / "s" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "s" / name).write_text(text)
    num = open_pr_fixture(hub, tmp_path / "s", author="alice")
    sha = hub.list_prs("inbox")[0]["sha"]

    def download(repo, pr, at, dest):              # LocalHub refuses nothing here; fetch judges the tree
        import shutil
        shutil.copytree(tmp_path / "s", dest, dirs_exist_ok=True)
    hub.download_pr = download
    for _ in range(2):
        assert gh_run.run(hub, num, sha, "alice", "o/r", tmp_path / f"w{_}")["status"] == status
    (text,) = hub.comments("inbox", num)
    assert text.startswith(f"{status} at {sha[:12]}: `")


def test_an_answer_that_cannot_be_posted_is_tried_again(tmp_path, monkeypatch):
    hub, num, sha = _setup(tmp_path)
    monkeypatch.setattr(hub, "comment", lambda *a: (_ for _ in ()).throw(ConnectionError()))
    assert gh_run.answer(hub, num, sha, "alice", "refused", "why", tmp_path / "w")["status"] == "failed"


# ---------------------------------------------------------------- 6: contributor text in our comments

def test_contributor_text_is_only_shown_in_code_spans(tmp_path):
    bad = "`[x](http://evil.test) ![i](http://evil.test/i.png) @someone`"
    rep = synthetic_report(verdict="reject")
    rep["checks"] = [{"id": "run_files", "status": "fail", "note": bad}] + [{"id": "wbc_run_budget", "status": "flag", "note": bad + "x" * 200}] * 100
    text = prepublish.comment_text(rep)
    assert len(text) <= 4000 and "@" not in text
    assert all(line.count("`") == 2 and line.endswith("`") for line in text.splitlines()[1:])
    for line in prepublish.passed_text(rep).splitlines():
        if "evil" in line:
            assert line.count("`") == 2 and "evil" not in re.sub(r"`[^`]*`", "", line)
    why = approve.already_in({"author": "u", "submission_id": "s", "runs": [{"infra": False, "run_id": "T__@x__s0__r1", "log_sha256": "l"}]},
                             [json.dumps({"author": "v", "run_id": "r", "transcript_sha256": "l", "path": "submissions/v/@y"}).encode()])
    assert "@" not in re.sub(r"`[^`]*`", "", why)
    hub, num, sha = _setup(tmp_path)
    gh_run.answer(hub, num, sha, "alice", "refused", bad, tmp_path / "w")
    assert hub.comments("inbox", num)[0].count("`") == 2


# ---------------------------------------------------------------- 7: deadline and leftovers

def test_gh_run_stops_itself_and_cleans_up(tmp_path, monkeypatch, capsys):
    hub, num, sha = _setup(tmp_path)
    called = []

    def fake_gh(*args):
        called.append(args[:2])
        if args[:2] == ("run", "list") and called.count(("run", "list")) > 1:
            time.sleep(30)
        return "[]"
    monkeypatch.setattr(gh_run, "gh", fake_gh)
    monkeypatch.setattr(gh_run.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(gh_run.fetch, "fetch", lambda hub, pr, at, out: write_json(out / "x", {}))
    monkeypatch.setattr(gh_run.common, "make_hub", lambda spec: hub)
    monkeypatch.setattr(sys, "argv", ["gh_run", "--hub", "x", "--pr", str(num), "--sha", sha, "--author", "alice",
                                      "--repo", "o/r", "--work", str(tmp_path / "w"), "--deadline", "1"])
    start = time.time()
    assert gh_run.main() == 1 and time.time() - start < 20
    assert ("release", "delete") in called and not list((tmp_path / "w").glob("*/in")) and not list((tmp_path / "w").glob("*/*.gz"))
    assert gh_run.DEADLINE < 2400


def test_the_watcher_removes_only_old_leftovers_of_its_own(tmp_path, monkeypatch):
    work, old = tmp_path / "work", int(time.time()) - 3 * 3600
    names = [f"pr-1-{'a' * 12}-{old}", f"pr-2-{'b' * 12}-{int(time.time())}", "something-else"]
    for n in names:
        write_json(work / n / "in" / "x.json", {})
        write_json(work / n / "out" / "report.json", {})
        (work / n / "submission.tar.gz").write_text("x")
    stamp = lambda ago: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
    releases = [{"tagName": f"intake-1-{'a' * 12}", "publishedAt": stamp(3 * 3600)}, {"tagName": f"intake-2-{'b' * 12}", "publishedAt": stamp(600)},
                {"tagName": "networks", "publishedAt": stamp(9 * 86400)}]
    deleted = []

    def fake_gh(*args):
        if args[:2] == ("release", "delete"):
            deleted.append(args[2])
        return json.dumps(releases)
    monkeypatch.setattr(gh_run, "gh", fake_gh)
    watch.remove_leftovers(["python", "-m", "pipeline.gh_run", "--repo", "o/r", "--work", str(work)])
    assert deleted == [f"intake-1-{'a' * 12}"]
    assert [(work / n / "in").exists() for n in names] == [False, True, True]
    assert (work / names[0] / "out" / "report.json").exists() and not (work / names[0] / "submission.tar.gz").exists()


# ---------------------------------------------------------------- 8: what did not count

def test_the_entry_carries_the_declared_unfinished_runs(tmp_path):
    from wbc import checks
    import inspect
    assert 'f"{len(unfinished)} started run(s)' in inspect.getsource(checks)      # the note the number is read from
    rep = synthetic_report()
    assert "unfinished" not in prepublish.pending_entry(rep, "2027-01-01T00:00:00Z")
    rep["checks"].append({"id": "wbc_runs_unfinished", "status": "flag", "note": "4 started run(s) without a result, declared by the submitter"})
    entry = prepublish.pending_entry(rep, "2027-01-01T00:00:00Z")
    assert entry["unfinished"] == 4
    board = {"schema": "wbc-board/0.1", "updated": "2027-01-01T00:00:00Z", "test_data": False, "changes": [], "entries": [entry]}
    assert not common.schema_errors(board, "board.schema.json") and not common.board_limits_errors(board)
    assert common.board_limits_errors({**board, "entries": [{**entry, "unfinished": -1}]})
    js = (ROOT / "board" / "app.js").read_text()
    assert "if (e.infra > 0) chips.append(" in js and "if (e.unfinished > 0) chips.append(" in js


# ---------------------------------------------------------------- 9: the backfill

def test_backfill_takes_only_what_is_stored_and_writes_only_when_asked(tmp_path):
    import hashlib
    hub = LocalHub(tmp_path / "hub")
    path = f"submissions/alice/{SID}/runs/TR05-DEAD-001__m__s0__r1"
    result = write_json(tmp_path / "result.json", {"quarantined": True, "audit_flags": ["f"]})
    rep = synthetic_report(pr=3, author="alice")
    rep["runs"][0].update(run_id=path.rsplit("/", 1)[1], counted=0.0, valid=False, score_ours=0.5, quarantined=True, flags=["f"],
                          files={"result.json": hashlib.sha256(result.read_bytes()).hexdigest()})
    other = path.replace("r1", "r2")                                    # no run of it in any report
    hub.commit("results", {"reports/3.json": write_json(tmp_path / "rep.json", rep)}, "r")
    hub.commit("runs", {f"{path}/result.json": result, f"{other}/result.json": result}, "r")
    _index(hub, tmp_path, {"path": path, "run_id": path.rsplit("/", 1)[1], "score": 0.0}, {"path": other, "run_id": "x", "score": 0.0},
           {"path": "submissions/bob/a/runs/1", "run_id": "y", "score": 1.0})
    _put_board(hub, tmp_path, _entry("alice/20270110-b-test", pr=3), _entry("bob/20270101-other", pr=7))
    before = hub.head("runs"), hub.head("results"), hub.head("board")
    lines = backfill_old_rows.backfill(hub, False, tmp_path / "t")
    assert before == (hub.head("runs"), hub.head("results"), hub.head("board")) and "dry run" in lines[-1]
    backfill_old_rows.backfill(hub, True, tmp_path / "t")
    rows = [json.loads(x) for x in hub.read("runs", "index.jsonl").splitlines()]
    assert rows[0]["score_raw"] == 0.5 and rows[0]["valid"] is False and rows[0]["quarantined"] is True
    assert rows[1]["quarantined"] is True and "valid" not in rows[1] and "score_raw" not in rows[1] and "valid" not in rows[2]
    got = {e["pr"]: (e["lo"], e["hi"]) for e in _board(hub, "board", "data/board.json")["entries"]}
    assert got == {3: (None, None), 7: (0.0, 0.0)}


def test_a_silent_server_does_not_block_a_hub_call_for_ever(monkeypatch):
    """The library's own default is to wait without limit; HFHub puts a limit on every request, also where the library passes None."""
    hf_utils = pytest.importorskip("huggingface_hub.utils")
    import socket
    silent = socket.create_server(("127.0.0.1", 0))        # accepts, never answers
    url = f"http://127.0.0.1:{silent.getsockname()[1]}"
    monkeypatch.setitem(hubmod.HF_WAIT, "read", 0.5)
    try:
        for own in ({}, {"timeout": None}):
            hubmod.HFHub("me")._api()
            hubmod.HFHub("me")._api()                       # added once, not once per call
            client = hf_utils.get_session()
            assert client.event_hooks["request"].count(hubmod._fill_limit) == 1
            began = time.time()
            with pytest.raises(Exception, match="(?i)timed out|timeout"):
                client.get(url, **own)
            assert time.time() - began < 5
    finally:
        silent.close()
        hf_utils.close_session()
