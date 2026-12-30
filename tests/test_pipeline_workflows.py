"""Workflow files: valid YAML, minimal permissions, verify job with no token and no secrets, pins marked."""
import re
from pathlib import Path

import pytest

from tests.test_pipeline_support import REPO

yaml = pytest.importorskip("yaml")
WF = REPO / ".github" / "workflows"


def _load(name):
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["verify.yml", "tests.yml"])
def test_valid_yaml_with_empty_top_level_permissions(name):
    doc = _load(name)
    assert isinstance(doc, dict) and doc["permissions"] == {}


def test_verify_job_can_only_read_code_and_has_no_secrets():
    jobs = _load("verify.yml")["jobs"]
    job = jobs["verify"]
    assert job["permissions"] == {"contents": "read"}
    text = yaml.safe_dump(job)
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"SEAL"} and "HF_TOKEN" not in text
    assert "actions/cache" not in text
    assert list(_load("verify.yml")[True]) == ["workflow_dispatch"]


def test_no_workflow_uses_an_account_login():
    for name in ("verify.yml", "tests.yml"):
        assert "secrets.HF" not in (WF / name).read_text() and "HF_TOKEN" not in (WF / name).read_text()


def test_sandbox_is_used_for_verification():
    text = (WF / "verify.yml").read_text(encoding="utf-8")
    assert "pipeline/sandbox.sh" in text and "pipeline.verify" not in text and "pipeline/verify" not in text


def test_every_action_is_pinned_by_full_commit():
    for name in ("verify.yml", "tests.yml"):
        for line in (WF / name).read_text(encoding="utf-8").splitlines():
            if re.search(r"^\s*(- )?uses:", line):
                assert re.search(r"@[0-9a-f]{40}  # v\d", line), f"{name}: unpinned action: {line.strip()}"


def test_no_repo_creation_or_gh_calls():
    for name in ("verify.yml", "tests.yml"):
        text = (WF / name).read_text(encoding="utf-8")
        assert "gh repo create" not in text and "gh api" not in text


def test_networks_list_catches_changed_extra_and_missing_files(tmp_path):
    from pipeline import networks
    d = tmp_path / "n"; d.mkdir(); (d / "a.npz").write_bytes(b"1"); (d / "b.npz").write_bytes(b"2")
    lst = tmp_path / "list"; lst.write_text("\n".join(f"{h}  {n}" for n, h in networks.files(d).items()))
    assert networks.check(d, lst) == []
    (d / "a.npz").write_bytes(b"x"); (d / "b.npz").rename(d / "c.npz")
    assert networks.check(d, lst) == ["missing: b.npz", "not in the list: c.npz", "changed: a.npz"]
