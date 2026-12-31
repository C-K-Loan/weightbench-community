"""Unit tests for wbc: validator, hub, axes, kind rules, redaction. No benchmark needed."""
import json
from pathlib import Path

import pytest

from wbc import redact
from wbc.axes import (changed, completeness_level, config_sha256, flatten, recompute_kind, task_start)
from wbc.checks import Finding, allowed_path, FAIL, PASS
from wbc.hub import HubError, LocalHub, safe_rel
from wbc.schema import SchemaError, validate, check_file
from wbc import PAPER_COMMIT


# ---------------------------------------------------------------- schema subset

def test_validator_subset_rules():
    s = {"type": "object", "required": ["a"], "additionalProperties": False,
         "properties": {"a": {"type": "integer"}, "b": {"type": ["string", "null"], "pattern": "^x"},
                        "c": {"type": "array", "items": {"type": "string", "maxLength": 3}},
                        "d": {"enum": ["p", "q"]}}}
    assert validate({"a": 1, "b": None, "c": ["ok"], "d": "p"}, s) == []
    assert any("missing required" in e for e in validate({"b": None}, s))
    assert any("not allowed" in e for e in validate({"a": 1, "zz": 2}, s))
    assert any("expected integer" in e for e in validate({"a": True}, s))  # bool is not an integer
    assert any("does not match" in e for e in validate({"a": 1, "b": "y"}, s))
    assert any("longer than" in e for e in validate({"a": 1, "c": ["long!"]}, s))
    assert any("not one of" in e for e in validate({"a": 1, "d": "z"}, s))


def test_validator_refuses_unsupported_keyword():
    with pytest.raises(SchemaError):
        validate({}, {"type": "object", "minProperties": 1})


def test_repo_schemas_load_and_reject_garbage():
    assert check_file({"not": "a run"}, "run")
    assert check_file({}, "candidates") != []


# ---------------------------------------------------------------- hub

def _tree(path: Path, files: dict) -> Path:
    for rel, text in files.items():
        p = path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return path


def test_localhub_round_trip(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    src = _tree(tmp_path / "src", {"submissions/u/x/a.json": "{}", "submissions/u/x/b.md": "hi"})
    num = hub.open_pr("inbox", src, "[wb-arxiv] u/x: 1 runs, m, fixed", "u")
    assert num == 1
    prs = hub.list_prs("inbox")
    assert prs[0]["author"] == "u" and prs[0]["status"] == "open" and prs[0]["title"].startswith("[wb-arxiv]")
    dest = tmp_path / "dl"
    hub.download_pr("inbox", num, prs[0]["sha"], dest)
    assert (dest / "submissions/u/x/b.md").read_text() == "hi"
    with pytest.raises(HubError):
        hub.download_pr("inbox", num, "0" * 64, dest)
    sha_before = prs[0]["sha"]
    _tree(src, {"submissions/u/x/c.md": "more"})
    assert hub.update_pr("inbox", num, src) != sha_before
    hub.comment("inbox", num, "checklist")
    assert (hub.root / "inbox/prs/1/comments.jsonl").read_text().count("checklist") == 1
    hub.close_pr("inbox", num, "test")
    assert hub.list_prs("inbox")[0]["status"] == "closed"


def test_localhub_main_tree_and_traversal(tmp_path):
    hub = LocalHub(tmp_path / "hub")
    f = _tree(tmp_path / "s", {"x.json": "{}"})
    hub.commit("board", {"data/board.json": f / "x.json"}, "first")
    assert hub.read("board", "data/board.json") == b"{}"
    assert hub.read("board", "data/missing.json") is None
    hub.commit("board", {}, "gone", delete=["data/board.json"])
    assert hub.read("board", "data/board.json") is None
    for bad in ["../x", "/abs", "a/../b", "a\\b", "", "a//b"]:
        with pytest.raises(HubError):
            safe_rel(bad)
    with pytest.raises(HubError):
        hub.read("board", "../secret")
    with pytest.raises(HubError):
        hub.commit("board", {"../evil": f / "x.json"}, "bad")
    with pytest.raises(HubError):
        LocalHub(tmp_path / "hub").open_pr("../inbox", f, "t", "u")


# ---------------------------------------------------------------- axes and kind

def _run(**over):
    run = {
        "formation": "single", "n_agents": 1, "model": "claude-haiku-5-5", "reasoning_effort": None,
        "provider": "anthropic", "harness": {"name": "claude-code", "version": "2.1.358", "adapter": "claude"},
        "wrapper_commit": None, "subject_seed": 0, "level": None, "condition": "full",
        "code_commit": PAPER_COMMIT, "prompt_sha256": "a" * 64, "budget_turns": 200, "budget_tokens": None,
        "budget_wall_seconds": 3600, "budget_scope": "team", "turns_used": 12, "task_id": "TR02-CTRL-002",
        "config": {"temperature": "not_settable", "top_p": "not_settable", "sampling_seed": "not_settable",
                   "max_output_tokens": "harness_default", "system_prompt_sha256": "harness_default",
                   "role_prompts_sha256": None, "prompt_additions": "none", "tools": ["Bash", "Read"],
                   "tools_changed": "none", "harness_variant": "stock", "team_topology": "single",
                   "team_messaging": "none", "feedback_limit": {"n_forward": 50, "n_probe": 0},
                   "parallel_runs": 1},
    }
    run.update(over)
    return run


FEED = {"n_forward": 50, "n_probe": 0}


def test_fixed_setup_is_fixed_and_hash_is_stable():
    run = _run()
    assert config_sha256(run) == config_sha256(json.loads(json.dumps(run)))
    assert changed(run, axes={"D": "sandbox", "M": "paper prompt"}, task_wall=3600, task_feedback=FEED) == []
    assert recompute_kind(run, changes=[], experiment=None) == "fixed"


def test_one_change_needs_experiment_two_changes_are_test():
    run = _run(budget_turns=50)
    ch = changed(run, axes={"D": "sandbox", "M": "paper prompt"}, task_wall=3600, task_feedback=FEED)
    assert ch == ["F"]
    assert recompute_kind(run, changes=ch, experiment=None) == "test"
    assert recompute_kind(run, changes=ch, experiment={"experiment": "e1", "axis_changed": "F"}) == "experiment"
    assert recompute_kind(run, changes=["F", "M"], experiment={"experiment": "e1", "axis_changed": "F"}) == "test"


def test_level_seed_and_commit_make_test():
    assert recompute_kind(_run(level=1), changes=[], experiment=None) == "test"
    assert recompute_kind(_run(subject_seed=1), changes=[], experiment=None) == "test"
    assert recompute_kind(_run(code_commit="b" * 40), changes=[], experiment=None) == "test"


def test_team_limits():
    team = _run(n_agents=2, formation="two_agent", budget_scope="per_agent")
    assert recompute_kind(team, changes=["G"], experiment={"experiment": "e", "axis_changed": "G"}) == "test"
    over = _run(n_agents=2, formation="two_agent", budget_scope="team", turns_used=300)
    assert recompute_kind(over, changes=["G"], experiment={"experiment": "e", "axis_changed": "G"}) == "test"


def test_completeness_levels(tmp_path):
    assert completeness_level(tmp_path) == "L0"
    for n in ("result.json", "ledger.jsonl"):
        (tmp_path / n).write_text("{}")
    assert completeness_level(tmp_path) == "L1"
    (tmp_path / "submission").mkdir()
    (tmp_path / "submission" / "submission.json").write_text("{}")
    assert completeness_level(tmp_path) == "L2"
    for n in ("transcript.jsonl", "audit.json", "egress.jsonl", "candidates.jsonl"):
        (tmp_path / n).write_text("")
    assert completeness_level(tmp_path) == "L3"
    (tmp_path / "audit.json").unlink()
    assert completeness_level(tmp_path) == "L2"


def test_task_start_rules_and_flatten():
    assert task_start("TR05-DEAD-001", "delta_w") == ("repair", "damaged")
    assert task_start("TR04-GO-001", "delta_w") == ("scratch", "zero")
    assert task_start("TR01-BEH-001", "report") == ("read", "pretrained")
    flat = flatten(_run(config=dict(_run()["config"], extra={"new_knob": "x"})))
    assert flat["config.new_knob"] == "x" and flat["config.temperature"] == "not_settable"


def test_allowed_paths():
    assert allowed_path("submission.json")
    assert allowed_path("runs/r1/run.json")
    assert allowed_path("runs/r1/submission/delta.npz")
    assert allowed_path("runs/r1/candidates/c001/delta.npz")
    assert allowed_path("runs/r1/agents/main.jsonl")
    assert not allowed_path("runs/r1/review.json")
    assert not allowed_path("runs/r1/submission/other.npz")
    assert not allowed_path("runs/r1/notes.txt")
    assert not allowed_path("other/run.json")


# ---------------------------------------------------------------- redaction

def test_redaction_and_scan():
    text = 'path /home/janedoe/x and /Users/bob/y, mail me@corp.io, ip 10.1.2.3, key sk-ant-' + "a" * 20
    out = redact.redact_text(text)
    assert "ckl" not in out and "bob" not in out and "me@corp.io" not in out and "10.1.2.3" not in out
    assert "a" * 20 not in out
    assert redact.scan_text(out) == []
    assert "home path" in redact.scan_text("/home/janedoe/x")
    assert "email" in redact.scan_text("me@corp.io")
    assert "private IP" in redact.scan_text("10.0.0.7")
    assert redact.scan_text("noreply@anthropic.com 8.8.8.8") == []
    assert redact.reviewer_hits("Dear reviewer, please check.") == 1
    assert redact.reviewer_hits("the judge model scores answers") == 0


def test_home_path_rule_sees_escaped_newlines_and_ignores_inner_home_folders():
    from wbc.redact import HOME_RE
    assert HOME_RE.search(r'{"content":"x\n/home/janedoe/a"}') and HOME_RE.search("cat /Users/jane")
    assert not HOME_RE.search("/opt/bench/home/.agent/run.py")


def test_sampling_settings_belong_to_a_custom_agent_but_not_to_claude_code():
    from wbc.axes import changed
    from wbc.axes import MODEL_SETTINGS
    cfg = {"feedback_limit": {}, "tools_changed": "none", "harness_variant": "stock", "team_topology": "single", **{k: 0.6 for k in MODEL_SETTINGS}}
    run = {"config": cfg, "condition": "full", "budget_turns": 200, "budget_tokens": None, "budget_wall_seconds": 9, "n_agents": 1, "harness": {"adapter": "cmd"}}
    go = lambda: changed(run, axes={"D": "sandbox", "M": "paper prompt"}, task_wall=9, task_feedback={})
    assert go() == []
    run["harness"]["adapter"] = "claude"
    assert go() == ["model_settings"]


def test_only_the_board_is_a_space():
    from wbc.hub import _kind
    assert [_kind(r) for r in ("inbox", "results", "networks", "board")] == ["dataset", "dataset", "dataset", "space"]


def test_account_usage_and_mounts_are_redacted():
    import json
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"utilization": 0.81, "x": {"y": [1, "}"]}}, "uuid": "u"})
    text = line + "\n" + json.dumps({"text": "see /mnt/disk1/someone/venv/bin and 3/mnt/x", "n": 1}) + "\n"
    out = [json.loads(x) for x in redact.redact_text(text).splitlines()]
    assert out[0] == {"type": "rate_limit_event", "rate_limit_info": "<redacted>", "uuid": "u"}
    assert out[1] == {"text": "see /mnt/<redacted> and 3/mnt/x", "n": 1}
    assert redact.redact_text(redact.redact_text(text)) == redact.redact_text(text)


def test_checklist_of_a_full_round_fits_into_one_comment():
    from wbc.checks import FAIL, Finding
    from wbc.submit import MAX_COMMENT, checklist
    sub = {"submitter": "u", "submission_id": "s", "runs_planned": 63, "runs_started": 63}
    many = [Finding(f"run.{c}", "pass", "x" * 150) for c in range(20) for _ in range(63)]
    text = checklist(many + [Finding("run.flags", "flag", "look here"), Finding("privacy", FAIL, "bad")], sub)
    assert len(text) < 3000 and "run.3: pass, 63 times" in text and "- [x] run.flags: flag look here" in text and "- [ ] privacy: fail bad" in text.lower()
    assert len(checklist([Finding("a", "flag", "y" * 900)] * 500, sub)) <= MAX_COMMENT + 60


def test_every_change_of_the_skill_has_its_own_version():
    import hashlib
    import json
    from pathlib import Path
    from wbc.pack import skill_version
    folder = Path(__file__).resolve().parents[1] / "skill"
    versions, now = json.loads((folder / "versions.json").read_text()), skill_version()
    assert now == list(versions)[-1] and f"This is version {now} of the skill" in (folder / "SKILL.md").read_text()
    assert hashlib.sha256((folder / "SKILL.md").read_bytes()).hexdigest() == versions[now], "SKILL.md changed: give it a new version in SKILL.md, CHANGELOG.md and versions.json"
    assert f"## {now} (" in (folder / "CHANGELOG.md").read_text()


def test_login_name_is_hidden_only_as_owner_or_group_of_ls():
    listing = r'{"content":"total 8\n-rw-rw-r-- 1 al al 12 Dec 30 al.txt\ndrwxr-xr-x+ 2 al users 4.0K Dec 30 also\n-rw-r--r--  1 root al 0 x"}'
    out = redact.redact_login(listing, "al")
    assert out == (r'{"content":"total 8\n-rw-rw-r-- 1 <redacted> <redacted> 12 Dec 30 al.txt\ndrwxr-xr-x+ 2 <redacted> users 4.0K Dec 30 also'
                   r'\n-rw-r--r--  1 root <redacted> 0 x"}')
    for same in ("the signal is equal, al al", "-rw-r--r-- 1 alan alpha 3 f", "1 al al"):
        assert redact.redact_login(same, "al") == same
    assert redact.redact_login("-rw-r--r-- 1 root root 3 f", "root") == "-rw-r--r-- 1 root root 3 f"
    assert redact.redact_login("-rw-r--r-- 1 a a 3 f", "") == "-rw-r--r-- 1 a a 3 f"
