"""A labelled experiment from start to end: pack and check accept a clean one-factor plan with its own baseline and nothing else.

The runs are copies of real benchmark runs with another sample number and a rebuilt hash chain. They never leave the temp folder."""
import copy
import json
import os
import re
from pathlib import Path

import pytest

from wbc import checks as C
from wbc.pack import PackError, pack
from wbc.schema import check_file

import test_wbc_pack_check as P
from test_team_agent import TEAM_META, as_team
from test_wbc_pack_check import tmp_path  # noqa: F401  the temp folder of the other tests

TASKS = ("TR05-DEAD-001", "TR02-CTRL-002")
PLAN = {"experiment": "fewer-turns", "question": "Does the score drop with fewer turns?", "axis_changed": "F", "field_changed": "budget_turns", "values": [200, 100, 50],
        "held_fixed": list("ABCDEGHIJKLM"), "follows_from": [], "tasks": list(TASKS), "runs_per_task_and_value": 3, "main_number": "mean s_wb over the tasks",
        "wrong_if": "the 95% range of the difference includes 0", "planned_at": "2026-12-01T09:00:00Z", "notes": []}
TEAM_PLAN = {**PLAN, "experiment": "team-vs-single", "axis_changed": "G", "field_changed": "config.team_topology", "values": ["single", "roles"], "held_fixed": list("ABCDEFHIJKL"),
             "follows_from": [{"field": "n_agents", "axis": "G"}, {"field": "formation", "axis": "G"}, {"field": "config.team_messaging", "axis": "G"}, {"field": "config.role_prompts_sha256", "axis": "M"}]}


def clone(src, dst, sample):
    """the same run under another sample number"""
    import shutil
    from weightbench.ledger import GENESIS, _digest
    shutil.copytree(src, dst)
    r = json.loads((dst / "result.json").read_text()); r.update(run_id=dst.name.partition("--")[2], sample=sample); (dst / "result.json").write_text(json.dumps(r, indent=1))
    prev, out = GENESIS, []
    for line in (dst / "ledger.jsonl").read_text().splitlines():
        e = json.loads(line); body = {k: e[k] for k in ("seq", "ts", "kind", "payload")}
        if "sample" in body["payload"]:
            body["payload"]["sample"] = sample
        h = _digest(prev, body); out.append(json.dumps({**body, "prev": prev, "hash": h})); prev = h
    (dst / "ledger.jsonl").write_text("\n".join(out) + "\n")
    lines = (dst / "transcript.jsonl").read_text().splitlines()
    (dst / "transcript.jsonl").write_text("\n".join([lines[0], json.dumps({"type": "note", "sample": sample}), *lines[1:]]) + "\n")


@pytest.fixture
def lab(tmp_path):  # noqa: F811
    P._need_bench()
    from wbc import bench
    bench.load(os.environ["WBC_TEST_BENCH"])

    def make(slug, plan, setups, *, samples=9, team=(), tasks=TASKS, kind="experiment", **meta):
        src = tmp_path / slug; src.mkdir()
        for t in tasks:
            for s in range(700, 700 + samples):
                name = f"{t}__claude-haiku-5-5__s0__r{s}"
                clone(P.BENCH_RUNS / f"{t}__claude-haiku-5-5__s0__r62", tmp_path / f"{slug}--{name}", s)
                if s in team:
                    as_team(tmp_path / f"{slug}--{name}", src / name)
                else:
                    (tmp_path / f"{slug}--{name}").rename(src / name)
        m = {**copy.deepcopy(P.META), "runs_planned": samples * len(tasks), "experiment": plan, **meta}
        if setups:
            m["setups"] = setups
        (tmp_path / f"{slug}.json").write_text(json.dumps(m))
        return Path(pack(src, kind=kind, submitter=P.USER, slug=slug, out=tmp_path / "out", meta_path=tmp_path / f"{slug}.json", date="20270110")["root"])
    return make


def fails(root, only=None):
    return [f"{f.id}: {f.note}" for f in C.run_checks(root, bench_root=os.environ["WBC_TEST_BENCH"], only=only) if f.status == "fail"]


TURNS = [{"runs": "r70[0-2]$"}, {"runs": "r70[3-5]$", "budget_turns": 100}, {"runs": "r70[6-8]$", "budget_turns": 50}]


def test_a_clean_budget_experiment_is_accepted(lab):
    root = lab("fewer-turns", PLAN, TURNS)
    assert not fails(root)
    runs = [json.loads(p.read_text()) for p in root.glob("runs/*/run.json")]
    assert {r["kind"] for r in runs} == {"experiment"} and {r["experiment"] for r in runs} == {"fewer-turns"} and {r["axes"]["J"] for r in runs} == {"CI"}
    assert sorted((r["seed"], r["budget_turns"]) for r in runs if r["task_id"] == TASKS[0])[2:4] == [(702, 200), (703, 100)]


def test_a_second_undeclared_field_is_refused(lab):
    two = copy.deepcopy(TURNS); two[1]["config"] = {"parallel_runs": 3}
    root = lab("second-field", PLAN, two)
    assert any("other fields differ too: ['config.parallel_runs']" in x for x in fails(root, ("c_experiment",)))
    two[1]["config"] = {"prompt_additions": "hints"}                                   # a second axis: not even packed as an experiment
    with pytest.raises(PackError, match="test"):
        lab("second-axis", PLAN, two)
    hidden = {**PLAN, "follows_from": [{"field": "config.prompt_additions", "axis": "M"}], "held_fixed": list("ABCDEGHIJKL")}   # hidden behind follows_from
    with pytest.raises(PackError, match="test"):
        lab("hidden-axis", hidden, two)
    named = {**PLAN, "follows_from": [{"field": "config.parallel_runs", "axis": "F"}]}
    two[1]["config"] = {"parallel_runs": 3}
    assert any("second factor" in x for x in fails(lab("named-field", named, two), ("c_experiment",)))


def test_the_other_rules_of_an_experiment_still_hold(lab):
    root = lab("rules", PLAN, TURNS); f = root / "experiment.json"

    def with_plan(**over):
        f.write_text(json.dumps({**PLAN, **over})); return " ".join(fails(root, ("c_experiment",)))
    assert not with_plan()
    assert "before the first run" in with_plan(planned_at="2027-01-05T09:00:00Z")
    assert "3 or more" in with_plan(runs_per_task_and_value=2)
    assert "3 or more steps" in with_plan(values=[200, 100])
    assert "tasks" in with_plan(tasks=[TASKS[0]])
    assert "belongs to" in with_plan(axis_changed="C", held_fixed=list("ABDEFGHIJKLM"))
    assert "does not differ" in with_plan(field_changed="budget_tokens")


def test_no_own_baseline_and_too_few_runs(lab):
    none = [{"runs": "r70[0-2]$", "budget_turns": 150}, *TURNS[1:]]
    assert any("no own baseline" in x for x in fails(lab("no-baseline", {**PLAN, "values": [150, 100, 50]}, none), ("c_experiment",)))
    few = [{"runs": "r70[0-3]$"}, {"runs": "r70[45]$", "budget_turns": 100}, {"runs": "r70[6-8]$", "budget_turns": 50}]
    said = " ".join(fails(lab("too-few", PLAN, few), ("c_experiment",)))
    assert "fewer than 3 runs" in said and "same repeats" in said


def test_more_turns_used_than_declared(lab):
    tiny = [TURNS[0], TURNS[1], {"runs": "r70[6-8]$", "budget_turns": 3}]
    assert any("more turns used" in x for x in fails(lab("overrun", {**PLAN, "values": [200, 100, 3]}, tiny), ("c_experiment",)))


def test_one_agent_against_a_team(lab):
    root = lab("team-vs-single", TEAM_PLAN, None, samples=6, team=(703, 704, 705), **TEAM_META)
    bad = [x for x in fails(root) if "weightbench_verify" not in x]
    assert not bad, bad
    runs = [json.loads(p.read_text()) for p in root.glob("runs/*/run.json")]
    assert {(r["n_agents"], r["kind"], r["axes"]["M"]) for r in runs} == {(1, "experiment", "paper prompt"), (3, "experiment", "role prompts")}
    f = root / "experiment.json"; f.write_text(json.dumps({**TEAM_PLAN, "follows_from": TEAM_PLAN["follows_from"][:3], "held_fixed": list("ABCDEFHIJKLM")}))
    assert fails(root, ("c_run_kind", "c_experiment"))                                 # role prompts not declared
    with pytest.raises(PackError, match="test"):
        lab("per-agent", TEAM_PLAN, None, samples=6, team=(703, 704, 705), budget_scope="per_agent", **TEAM_META)


def test_a_seed_that_is_the_sample_number_is_no_second_field(lab):
    seeds = [{"runs": f"r70{i}$", "budget_turns": (200, 100, 50)[i // 3], "config": {"sampling_seed": 700 + i}} for i in range(9)]
    root = lab("seeds", PLAN, seeds, harness={"name": "own", "version": "1", "adapter": "cmd"}, wrapper_commit="0" * 40)
    assert not fails(root, ("c_experiment", "c_run_kind"))
    seeds[4]["config"]["sampling_seed"] = 9
    assert any("sampling_seed" in x for x in fails(lab("other-seed", PLAN, seeds, harness={"name": "own", "version": "1", "adapter": "cmd"}, wrapper_commit="0" * 40), ("c_experiment",)))


def test_setups_must_fit_every_run_once(lab):
    for slug, setups, words in (("none-fits", TURNS[:2], "0 entries"), ("two-fit", [*TURNS, {"runs": "r700$"}], "2 entries"), ("fits-nothing", [*TURNS, {"runs": "r999$"}], "no run fits"),
                                ("bad-key", [{"runs": ".", "harness": {}}], "cannot differ"), ("no-pattern", [{"budget_turns": 3}], "is a list like"), ("bad-pattern", [{"runs": "("}], "not a pattern")):
        with pytest.raises(PackError, match=words):
            lab(slug, PLAN, setups)


def test_the_example_in_the_skill_is_a_valid_plan():
    text = (P.Path(__file__).resolve().parents[1] / "skill/SKILL.md").read_text()
    plans = [json.loads(x) for x in re.findall(r"```json\n(.*?)```", text, re.S) if '"axis_changed"' in x]
    assert len(plans) == 1 and check_file(plans[0], "submission_experiment") == []
    from wbc.axes import AXES, experiment_axes
    x = plans[0]; moved = experiment_axes(x)
    assert moved == {"G", "M"} and x["held_fixed"] == [a for a in AXES if a not in moved]
    assert {f["field"] for f in x["follows_from"]} == {f["field"] for f in TEAM_PLAN["follows_from"]}


def test_the_index_names_the_changed_field(lab):
    from pipeline.approve import index_row
    root = lab("fewer-turns", PLAN, TURNS); name = f"{TASKS[0]}__claude-haiku-5-5__s0__r704"
    run = {"run_id": name, "task": TASKS[0], "counted": 1, "score_ours": 1, "valid": True, "quarantined": False, "flags": [], "infra": False, "files": {}}
    rep = {"system": {}, "kind": "experiment", "author": P.USER, "submission_id": root.name}
    row = index_row(run, rep, root, "x", "now")
    assert (row["experiment"], row["field_changed"], row["field_value"]) == ("fewer-turns", "budget_turns", "100")
    assert "experiment" not in index_row(run, {**rep, "kind": "fixed"}, root, "x", "now")
    assert row["agents"] == 1 and row["axis_G_team"] == "single" and row["axis_F_budget"] == "turns, time"
    assert sum(k.startswith("axis_") for k in row) == 13


def test_the_board_entry_carries_the_axes_of_its_runs(lab):
    from pipeline import common
    from pipeline.approve import entry_taxonomy
    root = lab("fewer-turns", PLAN, TURNS)
    metas = [json.loads(p.read_text()) for p in sorted(root.glob("runs/*/run.json"))]
    team = json.loads(json.dumps(metas[0])); team["n_agents"] = 3; team["axes"]["G"] = "roles"
    got = entry_taxonomy([*metas, team])
    assert got["agents"] == [1, 3] and got["axes"]["G"] == ["roles", "single"] and len(got["axes"]) == 13
    assert entry_taxonomy([{"n_agents": 1}]) == {"agents": [1], "axes": {}}     # a run from before the axes existed
    schema = json.loads((common.ROOT / "schemas/board.schema.json").read_text()) if hasattr(common, "ROOT") else json.load(open("schemas/board.schema.json"))
    allowed = schema["properties"]["entries"]["items"]["properties"]["axes"]["properties"]["A"]["items"]["pattern"]
    assert all(re.search(allowed, v) for values in got["axes"].values() for v in values)
