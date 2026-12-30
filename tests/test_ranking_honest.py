"""The attacks of the second review: nobody gets a rank, a label or a better row by words alone."""
import json, shutil, subprocess
from pathlib import Path

import pytest

from pipeline import approve, prepublish
from wbc import fingerprint as fp

ROOT = Path(__file__).resolve().parent.parent
TASKS = prepublish.MAIN_TASKS


def log(folder, harness):
    folder.mkdir(parents=True)
    (folder / "transcript.jsonl").write_text(json.dumps({"type": "system", "subtype": "init", "harness": harness}) + "\n")
    return folder


def test_labels(tmp_path):
    assert fp.verified({"name": "my-fleet", "version": "0.1", "adapter": "claude"}, tmp_path / "T__m__s0__r1") == "declared"
    assert fp.verified({"name": "claude-code", "version": "2", "adapter": "claude"}, tmp_path / "T__cmd-m__s0__r1") == "declared"
    assert fp.verified({"name": "claude-code", "version": "2", "adapter": "claude"}, tmp_path / "T__m__s0__r1") == "declared"      # no log, no label
    own = tmp_path / "T__m__s0__r2"; own.mkdir(); (own / "transcript.jsonl").write_text('{"subtype": "init", "claude_code_version": "2"}\n')
    assert fp.verified({"name": "claude-code", "version": "2", "adapter": "claude"}, own) == "vendor"
    assert fp.verified({"name": "claude-code", "version": "2-b", "adapter": "claude"}, own) == "declared"
    v = fp.entry()["loop-agent"]; version = next(iter(v)); mine = {"name": "loop-agent", "version": version, "adapter": "cmd"}
    cfg = {"model": "new", "body": {"max_tokens": 5}, "command_seconds": 120, "output_chars": 5000}
    h = {"fingerprint": {**v[version], "harness_config_sha256": fp.config_hash(cfg), "launch_prompt_sha256": "0" * 64}, "config": cfg}
    assert fp.verified(mine, log(tmp_path / "a", h)) == "registered"                       # new model, same harness
    assert fp.verified(mine, log(tmp_path / "b", {**h, "config": {**cfg, "model": "x"}})) == "declared"
    long = {**cfg, "command_seconds": 9999}
    assert fp.verified(mine, log(tmp_path / "c", {"fingerprint": {**h["fingerprint"], "harness_config_sha256": fp.config_hash(long)}, "config": long})) == "declared"


def test_free_words_do_not_make_a_new_system():
    cfg = {k: None for k in ("role_prompts_sha256", "prompt_additions", "team_topology", "team_messaging", "temperature", "top_p", "max_output_tokens", "system_prompt_sha256", "tools", "parallel_runs")}
    run = {k: None for k in ("model", "formation", "n_agents", "budget_turns", "budget_tokens", "budget_scope", "harness", "reasoning_effort", "provider", "wrapper_commit")}
    run |= {"prompt_sha256": "p", "config": cfg, "fingerprints": {k: "0" * 64 for k in fp.HASHES}}
    a = fp.system_sha256(run, released_sha="p")
    assert a == fp.system_sha256({**run, "provider": "z", "wrapper_commit": "y", "config": {**cfg, "parallel_runs": 2}}, released_sha="p")
    assert a == fp.system_sha256({**run, "reasoning_effort": "default", "config": {**cfg, "temperature": 1}}, released_sha="p")
    assert a != fp.system_sha256({**run, "model": "z"}, released_sha="p")


def report(extra=()):
    runs = [{"task": t, "counted": .9, "infra": False, "tuned": False, "harness_verified": "registered", "system_sha256": "a" * 64, "quarantined": False} for t in TASKS for _ in range(3)]
    return {"runs": runs + list(extra), "summary": {"mean": .5, "lo": .1, "hi": .2, "n_runs": 54, "n_tasks": 18, "repeats_min": 3, "flagged": 0, "infra": 0},
            "author": "u", "submission_id": "s", "pr": 1, "kind": "fixed", "level": "L3", "fake": False, "system": {}}


def test_entry_ignores_runs_that_never_started_and_scores_the_main_tasks():
    dead = {"task": TASKS[0], "counted": 0, "infra": True, "tuned": True, "harness_verified": "declared", "system_sha256": None, "quarantined": False}
    other = {"task": "TR02-ESC-001", "counted": 0, "infra": False, "tuned": False, "harness_verified": "registered", "system_sha256": "a" * 64, "quarantined": False}
    e = prepublish.pending_entry(report([dead, other]), "now")
    assert e["harness_verified"] == "registered" and e["tuned"] is False
    assert e["mean"] == pytest.approx(.9) and e["lo"] == pytest.approx(.9) and e["se_runs"] == 0


def test_a_run_counts_once():
    row = {"author": "u", "system_sha256": "s", "run_id": "T__m__s0__r1", "transcript_sha256": "t", "path": "submissions/u/old/runs/x"}
    def why(sub="new", **k):
        run = {"infra": False, "system_sha256": "s", "run_id": "T__m__s0__r1", "log_sha256": "other", **k}
        return approve.already_in({"author": "u", "submission_id": sub, "runs": [run]}, [json.dumps(row).encode()])
    assert "already in the dataset" in why() and why(run_id="T__m__s0__r2", log_sha256="t")
    assert why("old") is None                                                              # a second try replaces its own rows
    assert why(run_id="T__m__s0__r2") is None and why(run_id="T__m__s1__r1") is None and why(run_id="T__m__s0__r2", log_sha256=None) is None


@pytest.mark.skipif(not shutil.which("node"), reason="no node")
def test_board_ranks():
    js = (ROOT / "board/app.js").read_text()
    code = js[js.index("  const isNum"):js.index("  const clamp")] + js[js.index("  // One row per entry."):js.index("  function passes(r)")]
    out = subprocess.run(["node", "-e", "const MIN_REPEATS = 3; const txt = String;" + code + """
      const E = (id, v, o) => Object.assign({id, author: id, status: "approved", kind: "fixed", level: "L3", repeats: 3, n_runs: 54, harness_verified: "registered", tuned: false,
        se_runs: 0, system: {model: "m"}, system_sha256: id, mean: .5, per_task: Object.fromEntries(MAIN_TASKS.map((t, i) => [t, typeof v === "function" ? v(i) : v]))}, o);
      const show = l => buildGroups({entries: l}).map(g => g.rows.map(r => [r.id, r.rank, r.tied, r.state, +r.mean.toFixed(2)]));
      console.log(JSON.stringify([
        show([E("evil", 0, {system_sha256: "v"}), E("v", .8), E("w", .71)]),
        show([E("a", .8), E("a2", .6, {author: "a", system_sha256: "a"})]),
        show([E("a", .8, {se_runs: .02}), E("b", .78, {se_runs: .02}), E("c", i => i % 2 ? 1 : .5), E("d", .1)]),
        show([1, 2, 3].map(i => E("p" + i, .5, {author: "p", system_sha256: "p", repeats: 1, se_runs: null}))),
        show([E("one", 1, {repeats: 1}), E("t", 1, {tuned: true}), E("x", 1, {harness_verified: "declared"}), E("p", 1, {per_task: {T: 1}})])]))"""], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    stolen, same, luck, singles, none = json.loads(out.stdout)
    assert stolen[0][0] == ["v", 1, False, "ranked", .8] and len(stolen[0]) == 3           # nobody joins another author's row
    assert len(same[0]) == 1 and same[0][0][4] == .7                                       # two tries are one row
    assert [r[1] for r in luck[0]] == [1, 1, 1, 4]
    assert len(singles[0]) == 1 and singles[0][0][3] == "few"
    assert all(r[1] is None for g in none for r in g)
