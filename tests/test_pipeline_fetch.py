"""fetch: bytes only, layout enforced, incomplete (exit 3) versus refused (exit 2)."""
import json
import os
import subprocess
import sys

import pytest

from pipeline import common, fetch
from pipeline.common import Incomplete, Refused
from tests.test_pipeline_support import REPO, build_submission, open_pr_fixture, workdir
from wbc.hub import LocalHub


def _pr(tree_root, files_src):
    hub = LocalHub(tree_root / "hub")
    num = open_pr_fixture(hub, files_src)
    sha = hub.list_prs("inbox")[-1]["sha"]
    return hub, num, sha


def _fixture_tree(name):
    root = workdir(name)
    build_submission(root / "src")
    return root


def test_complete_submission_fetches_and_lists_runs():
    root = _fixture_tree("fetch-ok")
    hub, num, sha = _pr(root, root / "src")
    summary = fetch.fetch(hub, num, sha, root / "out")
    assert summary["runs_listed"] == 3 and summary["n_missing"] == 0
    assert (root / "out" / "submissions" / "testuser").is_dir()


def test_missing_run_folder_is_incomplete():
    root = _fixture_tree("fetch-incomplete")
    import shutil
    shutil.rmtree(root / "src" / "submissions" / "testuser" / "20270110-b-test" / "runs"
                  / "TR01-BKD-001__claude-haiku-5-5__s0__r62")
    hub, num, sha = _pr(root, root / "src")
    with pytest.raises(Incomplete):
        fetch.fetch(hub, num, sha, root / "out")


def test_wrong_sha_is_refused():
    root = _fixture_tree("fetch-sha")
    hub, num, _ = _pr(root, root / "src")
    with pytest.raises(Refused):
        fetch.fetch(hub, num, "0" * 40, root / "out")
    assert not (root / "out").exists()


def test_extra_top_level_file_is_refused(tmp_path_factory=None):
    root = _fixture_tree("fetch-extra")
    (root / "src" / "README.md").write_text("x")
    hub, num, sha = _pr(root, root / "src")
    with pytest.raises(Refused):
        fetch.fetch(hub, num, sha, root / "out")


def test_symlink_is_refused():
    root = _fixture_tree("fetch-link")
    sub = root / "src" / "submissions" / "testuser" / "20270110-b-test"
    link = sub / "runs" / "evil.json"
    os.symlink("/etc/passwd", link)
    # a link is not a regular file: the hub copy may not carry it, so fetch must see it in the output tree
    with pytest.raises(Refused):
        fetch._walk(_linked_tree(root, link))


def _linked_tree(root, link):
    out = root / "linked"
    out.mkdir()
    os.symlink("/etc/passwd", out / "bad.json")
    return out


def test_file_limit_is_enforced(monkeypatch):
    root = _fixture_tree("fetch-limit")
    monkeypatch.setattr(common, "MAX_FILES", 2)
    hub, num, sha = _pr(root, root / "src")
    with pytest.raises(Refused):
        fetch.fetch(hub, num, sha, root / "out")


def test_cli_exit_codes(tmp_path_factory=None):
    root = _fixture_tree("fetch-cli")
    hub_root = root / "hub"
    hub = LocalHub(hub_root)
    num = open_pr_fixture(hub, root / "src")
    sha = hub.list_prs("inbox")[-1]["sha"]
    env = dict(os.environ)
    r = subprocess.run([sys.executable, "-B", "-m", "pipeline.fetch", "--hub", f"local:{hub_root}",
                        "--pr", str(num), "--sha", sha, "--out", str(root / "cli-out")],
                       cwd=REPO, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(r.stdout)["status"] == "ok"
