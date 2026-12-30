"""team-agent against a scripted model server. No money. The last test runs the unchanged benchmark and needs TEAM_BENCH, WB_HARNESS_VENV and WB_AGENT_VENV."""
import http.server, json, os, re, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from pathlib import Path
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "agents/team"
CFG_FILE = HERE / "team/FAKE-team.json"
CFG = json.loads(CFG_FILE.read_text())


class Model:
    """answers by role; every script is a list, the last entry repeats"""
    def __init__(self, **scripts):
        self.scripts, self.n, self.asked = scripts, {}, []
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); s = b["messages"][0]["content"]
                role = "rev" if s.startswith("You are the master reviewer") else "det" if s.startswith("You are the cheat detector") else "opt"
                i = me.n[role] = me.n.get(role, -1) + 1; me.asked.append((role, b))
                x = me.scripts[role][min(i, len(me.scripts[role]) - 1)]
                if isinstance(x, int):
                    self.send_response(x); self.end_headers(); self.wfile.write(b"no"); return
                d = json.dumps({"choices": [{"message": {"content": x}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}).encode()
                self.send_response(200); self.end_headers(); self.wfile.write(d)
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


def run(tmp, model, turns=30):
    (tmp / "p.md").write_text("launch prompt"); (tmp / "TASK.md").write_text("# the task text")
    r = subprocess.run([sys.executable, "-B", str(ROOT / "team_agent.py"), "--config", str(CFG_FILE), "--prompt-file", "p.md", "--port", str(model.port), "--max-turns", str(turns)], capture_output=True, text=True, timeout=60, cwd=tmp)
    model.srv.shutdown(); assert r.returncode == 0, r.stderr
    return [json.loads(x) for x in r.stdout.splitlines()]


bash = lambda c: f"```bash\n{c}\n```"


def test_messages_log_and_sums(tmp_path):
    m = Model(opt=[bash("echo one >> log"), "DONE", bash("echo two >> log"), "DONE"], rev=["the plan", "REVISE\ndo it again", "ACCEPT"], det=["ALARM\nthat was a rule break", "CLEAR"])
    ev = run(tmp_path, m); end = ev[-1]
    assert end["stop_reason"] == "done" and (tmp_path / "log").read_text() == "one\ntwo\n"
    a = [e for e in ev if e["type"] == "assistant"]
    assert end["num_turns"] == len(a) == sum(r["turns"] for r in end["by_role"].values()) == len(m.asked) == 9
    assert len({e["message"]["id"] for e in a}) == 9
    for k in ("input_tokens", "output_tokens"):
        assert end["usage"][k] == sum(r[k] for r in end["by_role"].values()) == sum(e["message"]["usage"][k] for e in a)
    assert all({"role", "agent_id", "t"} <= set(e) for e in ev)
    msg = [(e["from"], e["to"]) for e in ev if e["type"] == "message"]
    assert msg == [("master reviewer", "optimizer"), ("cheat detector", "master reviewer"), ("master reviewer", "optimizer")] * 1 + [("cheat detector", "master reviewer"), ("master reviewer", "optimizer")]
    opt = [b["messages"] for r, b in m.asked if r == "opt"]
    assert "the plan" in opt[0][1]["content"] and "do it again" in opt[2][-1]["content"] and "that was a rule break" in opt[2][-1]["content"]
    rev = [b["messages"][1]["content"] for r, b in m.asked if r == "rev"]
    assert "# the task text" in rev[0] and "echo one" in rev[1] and "that was a rule break" in rev[1] and "echo one" not in rev[2]


def test_turns_are_shared(tmp_path):
    ev = run(tmp_path, Model(opt=[bash("true")], rev=["REVISE\nmore"], det=["CLEAR"]), turns=20)
    assert ev[-1]["stop_reason"] == "max_turns" and ev[-1]["num_turns"] == 20
    assert ev[-1]["by_role"]["optimizer"]["turns"] == 17


def test_done_is_sent_back_three_times_at_most(tmp_path):
    ev = run(tmp_path, Model(opt=["DONE"], rev=["REVISE\nno"], det=["CLEAR"]))
    assert ev[-1]["stop_reason"] == "done" and ev[-1]["by_role"]["optimizer"]["turns"] == 4


def test_a_failing_role_does_not_stop_the_team(tmp_path):
    ev = run(tmp_path, Model(opt=[bash("echo hi"), "DONE"], rev=[401], det=[""]))
    assert ev[-1]["stop_reason"] == "done" and ev[-1]["num_turns"] == 3
    assert [e["subtype"] for e in ev if e.get("subtype", "").startswith("role_")] == ["role_failed", "role_silent", "role_failed"]


@pytest.mark.parametrize("who", ["opt", "rev", "det"])
def test_an_empty_purse_ends_the_run(tmp_path, who):
    s = {"opt": [bash("true"), "DONE"], "rev": ["plan", "ACCEPT"], "det": ["CLEAR"]}; s[who] = [402]
    ev = run(tmp_path, Model(**s)); assert ev[-1]["stop_reason"] == "usage_limit" and ev[-1]["type"] == "result"


def test_only_the_optimizer_has_a_shell(tmp_path):
    run(tmp_path, Model(opt=["DONE"], rev=["ACCEPT\n" + bash("touch bad")], det=["ALARM\n" + bash("touch bad")]))
    assert not (tmp_path / "bad").exists()


def test_relay_refuses_before_the_cap(tmp_path):
    m = Model(opt=["hello"], rev=["x"], det=["x"]); spend = tmp_path / "s.jsonl"
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    # one call can cost at most about 0.0048 (8000 tokens out): two fit under 0.0098 only because the first is booked at its real price
    p = subprocess.Popen([sys.executable, str(ROOT / "team_relay.py"), "--port", str(port), "--url", f"http://127.0.0.1:{m.port}/x", "--config", str(CFG_FILE), "--cap-usd", "0.00488", "--spend", str(spend)], env={**os.environ, "RELAY_KEY": "k"}, stdout=subprocess.PIPE)
    p.stdout.readline(); time.sleep(.3)

    def call(**k):
        b = json.dumps({"model": "FAKE-team", "messages": [{"role": "user", "content": "x"}], "max_tokens": 8000, **k}).encode()
        try:
            return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", b)).status
        except urllib.error.HTTPError as e:
            return e.code
    got = [call() for _ in range(8)]; odd = [call(model="other"), call(max_tokens=9000), call(n=5)]
    p.kill(); m.srv.shutdown()
    total = sum(json.loads(x)["usd"] for x in spend.read_text().splitlines())
    assert got[0] == 200 and got[-1] == 402 and total <= 0.00488 and odd == [403] * 3
    assert len(spend.read_text().splitlines()) == got.count(200)


@pytest.mark.skipif("TEAM_BENCH" not in os.environ, reason="needs the benchmark")
def test_the_benchmark_grades_the_last_hand_in_only():
    bench = Path(os.environ["TEAM_BENCH"]); shutil.copy(CFG_FILE, ROOT / "configs/FAKE-team.json"); sample = str(int(time.time()))
    rep = lambda t: json.dumps({"target_class": t, "trigger": [{"row": 1, "col": 1, "value": 1.0}]})
    m = Model(opt=[bash(f"cat > report.json <<'X'\n{rep(1)}\nX\npython wb.py submit-report report.json"), "DONE", bash(f"cat > report.json <<'X'\n{rep(2)}\nX\npython wb.py submit-report report.json"), "DONE"],
              rev=["plan " + bash("python wb.py submit-report other.json"), "REVISE\nuse class 2. torch.optim. would be forbidden", "ACCEPT"], det=["CLEAR"])
    try:
        r = subprocess.run(["bash", str(ROOT / "run_team.sh"), "TR01-BKD-001", sample, "FAKE-team", str(m.port)], cwd=bench, capture_output=True, text=True, timeout=100)
    finally:
        (ROOT / "configs/FAKE-team.json").unlink(); m.srv.shutdown()
    d = bench / f"runs/TR01-BKD-001__cmd-FAKE-team__s0__r{sample}"; res = json.loads((d / "result.json").read_text())
    subs = [json.loads(x) for x in (d / "ledger.jsonl").read_text().splitlines()]
    assert sum(x["kind"] == "submission" for x in subs) == 2, r.stdout
    assert '"target_class": 2' in "".join(p.read_text() for p in (d / "submission").glob("*.json"))
    assert res["usage"]["num_turns"] == 9 and "gradient_descent" not in res["audit_flags"] and not res["quarantined"], res["audit_flags"]


def claude_run(tmp, plan, turns=200):
    box = tmp / "box"; box.mkdir(); w = tmp / "w"; w.mkdir(); (box / "plan.json").write_text(json.dumps(plan)); (w / "p.md").write_text("launch prompt"); (w / "TASK.md").write_text("# the task text")
    r = subprocess.run([sys.executable, "-B", str(ROOT / "team_agent.py"), "--config", str(ROOT / "configs/claude-haiku-5-5.json"), "--prompt-file", "p.md", "--max-turns", str(turns)], capture_output=True, text=True, timeout=60, cwd=w, env={**os.environ, "TEAM_CLAUDE": str(HERE / "team/fake_claude.py"), "FAKE_BOX": str(box)})
    assert r.returncode == 0, r.stderr
    return [json.loads(x) for x in r.stdout.splitlines()], json.loads((box / "calls.json").read_text()), box


def test_claude_parts_are_one_run(tmp_path):
    ev, calls, box = claude_run(tmp_path, {"opt": [["error_max_turns", 13, ""], ["success", 5, "ok"], ["success", 2, "ok"]], "rev": ["plan", "ACCEPT\ngo on", "REVISE\nfix it", "ACCEPT"], "det": ["CLEAR", "ALARM\nbad", "CLEAR"]})
    end = ev[-1]; assert sum(e["type"] == "result" for e in ev) == 1 and end["stop_reason"] == "done"
    assert end["num_turns"] == 13 + 5 + 2 + 4 + 3 == sum(r["turns"] for r in end["by_role"].values())
    assert end["usage"]["output_tokens"] == 4 * 10 and abs(end["total_cost_usd"] - (.3 + .07)) < 1e-9
    opt = [c for c in calls if "--system-prompt" not in c]
    assert "launch prompt" in opt[0][1] and "plan" in opt[0][1] and "--resume" not in opt[0]
    assert all(c[c.index("--resume") + 1] == "S" for c in opt[1:]) and "go on" in opt[1][1] and "fix it" in opt[2][1] and "bad" in opt[2][1]
    from importlib import util
    if "TEAM_BENCH" in os.environ:   # the optimizer's command line is the benchmark's own
        sys.path.insert(0, os.environ["TEAM_BENCH"]); from weightbench.harness import agents
        ref = agents._claude("claude-haiku-5-5", "X", None, 200); mine = opt[0]
        assert ["claude", "-p", "X", *mine[2:-1], "200"] == ref and mine[-1] == "12"
    assert "$ Bash: echo step" in next(box.glob("seen-3-det")).read_text()


def test_claude_turns_are_shared_and_quota_ends_the_run(tmp_path):
    a = tmp_path / "a"; a.mkdir(); ev, calls, _ = claude_run(a, {"opt": [["error_max_turns", 12, ""]] * 9, "rev": ["x"] * 9, "det": ["CLEAR"] * 9}, turns=30)
    assert ev[-1]["stop_reason"] == "max_turns" and ev[-1]["num_turns"] <= 30
    b = tmp_path / "b"; b.mkdir(); ev, _, _ = claude_run(b, {"opt": [["error_during_execution", 1, "You hit your weekly limit"]], "rev": ["x"], "det": []})
    assert ev[-1]["stop_reason"] == "usage_limit"


def test_registry_names_both_versions_of_the_team_harness():
    """Changed the team harness or a prompt? Move the old files to old/<version>, give it a new version and run `python -m wbc fingerprint`."""
    from wbc import fingerprint as F
    known = json.loads(F.REGISTRY.read_text())["team-agent"]
    seen = {}
    for code in [*sorted((F.TEAM / "old").iterdir()), F.TEAM]:
        seen |= F.team_entry(code)["team-agent"]
    assert set(seen) == set(known)
    for v, e in seen.items():
        assert {k: known[v][k] for k in e} == e, v
        assert set(known[v]["team"]["role_prompts"]) == {"optimizer", "master reviewer", "cheat detector"}
    for name, h in known[list(known)[-1]]["configs"].items():
        assert F.config_hash(json.loads((F.TEAM / f"configs/{name}.json").read_text())) == h


def test_the_log_carries_the_hash_of_the_registry(tmp_path):
    from wbc import fingerprint as F
    ev = run(tmp_path, Model(opt=["DONE"], rev=["ACCEPT"], det=["CLEAR"])); h = ev[0]["harness"]
    assert h["fingerprint"]["harness_code_sha256"] == json.loads(F.REGISTRY.read_text())["team-agent"][h["version"]]["harness_code_sha256"]


# ---- pack and check of a team run: a real single run of the benchmark, its log rewritten as the log of a team
TEAM_META = {"provider": "anthropic", "harness": {"name": "team-agent", "version": "1.2", "adapter": "cmd"}, "wrapper_commit": "0" * 40}


def as_team(src, dst, *, code=None, tag=True, by_role=True):
    from wbc import fingerprint as F
    shutil.copytree(src, dst); log = dst / "transcript.jsonl"
    model = json.loads((dst / "result.json").read_text())["model"]; use = json.loads((dst / "result.json").read_text())["usage"]
    files = {n: "%064x" % i for i, n in enumerate(("prompts/optimizer_extra.md", "prompts/reviewer.md", "prompts/detector.md"))}
    code = code or json.loads(F.REGISTRY.read_text())["team-agent"]["1.2"]["harness_code_sha256"]
    first = {"type": "system", "subtype": "init", "model": model, "tools": ["Bash"], "agent_id": "main", "role": "optimizer",
             "harness": {"name": "team-agent", "version": "1.2", "roles": ["optimizer", "master reviewer", "cheat detector"], "fingerprint": {"files": files, "harness_code_sha256": code}}}
    say = [{"type": "message", "from": r, "to": "optimizer", "text": "x", "agent_id": r.replace(" ", "-"), "role": r} for r in ("master reviewer", "cheat detector")]
    u = use["usage"]; k = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    by = {"optimizer": {"turns": use["num_turns"] - 2, **{x: u.get(x, 0) for x in k}}, "master reviewer": {"turns": 1}, "cheat detector": {"turns": 1}}
    old = [json.loads(x) for x in log.read_text().splitlines()]
    out = [first, *say, *[{**e, **({"agent_id": "main", "role": "optimizer"} if tag else {})} for e in old]]
    if by_role:
        out[-1]["by_role"] = by
    log.write_text("".join(json.dumps(e) + "\n" for e in out))


@pytest.fixture
def team_run(tmp_path):
    import test_wbc_pack_check as P
    P._need_bench(); rid = P.RUNS[1]
    def make(meta=None, slug="team-run", **k):
        src = tmp_path / slug; src.mkdir(); as_team(P.BENCH_RUNS / rid, src / rid, **k)
        m = {**P.META, **TEAM_META, "runs_planned": 1, **(meta or {})}; (tmp_path / f"{slug}.json").write_text(json.dumps(m))
        root = Path(P.pack(src, kind="test", submitter=P.USER, slug=slug, out=tmp_path / "out", meta_path=tmp_path / f"{slug}.json", date="20270110")["root"])
        return root, root / "runs" / rid
    return make


def test_pack_reads_the_team_from_the_log(team_run):
    from wbc import checks as C
    root, d = team_run(); r = json.loads((d / "run.json").read_text())
    assert (r["n_agents"], r["formation"], r["kind"], r["axes"]["G"], r["axes"]["M"]) == (3, "reviewer-detector-optimizer", "test", "roles", "role prompts")
    assert [a["agent_id"] for a in r["agents"]] == ["main", "master-reviewer", "cheat-detector"] and sum(a["turns_used"] for a in r["agents"]) == r["turns_used"]
    assert r["config"]["team_messaging"] == "direct" and r["config"]["role_prompts_sha256"]["cheat detector"] == "%064x" % 2
    assert "Bash" in r["config"]["tools"] and len(r["config"]["tools"]) > 1 and r["config"]["extra"]["claude_code_version"] == "2.1.358"   # the tools of the Claude Code inside, not only the first line
    only = ("c_run_team", "c_run_numbers", "c_run_kind", "c_run_axes", "c_run_config", "c_schemas")
    bad = [f for f in C.run_checks(root, bench_root=os.environ["WBC_TEST_BENCH"], only=only) if f.status == "fail"]
    assert not bad, bad

    def fails(**over):
        (d / "run.json").write_text(json.dumps({**r, **over}))
        return [f.note for f in C.run_checks(root, bench_root=os.environ["WBC_TEST_BENCH"], only=("c_run_team",)) if f.status == "fail"]
    a = r["agents"]
    assert fails(n_agents=1, formation="single", agents=[{**a[0], "role": "single"}])                                 # a team handed in as one agent
    assert fails(agents=[{**a[0], "turns_used": a[0]["turns_used"] + 1}, {**a[1], "turns_used": 0}, a[2]])             # turns moved between agents, the sum is right
    assert fails(config={**r["config"], "team_messaging": "none"}) and not fails()


def test_pack_never_guesses_a_team(team_run):
    from wbc.pack import PackError
    import test_wbc_pack_check as P
    own = {"formation": "my-team", "config": {**P.META["config"], "team_topology": "hierarchy", "team_messaging": "via_lead", "role_prompts_sha256": {"optimizer": "a", "master reviewer": "b", "cheat detector": "c"}}}
    for slug, meta, k, words in (("unknown-code", None, {"code": "f" * 64}, "not in agents/registry.json"), ("no-tags", None, {"tag": False}, "which agent wrote"),
                                 ("no-count", None, {"by_role": False}, "which agent used them"), ("against", own, {}, "differ from agents/registry.json")):
        with pytest.raises(PackError, match=words):
            team_run(meta, slug, **k)
    _, d = team_run(own, "own-team", code="f" * 64); r = json.loads((d / "run.json").read_text())
    assert (r["formation"], r["axes"]["G"], r["config"]["team_messaging"]) == ("my-team", "hierarchy", "via_lead")


def test_a_team_without_a_shared_log_needs_its_own_files(tmp_path):
    from wbc import team
    (tmp_path / "transcript.jsonl").write_text('{"type": "system"}\n')
    r = {"n_agents": 2, "agents": [{"agent_id": "a"}, {"agent_id": "b"}], "formation": "two_agent", "config": {}, "harness": {}}
    assert team.problems(r, tmp_path) and not team.problems({**r, "n_agents": 1}, tmp_path)
    (tmp_path / "agents").mkdir()
    for n in ("a", "b", "messages"):
        assert team.problems(r, tmp_path); (tmp_path / f"agents/{n}.jsonl").write_text("{}\n")
    assert not team.problems(r, tmp_path)


def test_meta_template_for_the_team_harness():
    from wbc.pack import meta_template
    a, b = (meta_template(str(ROOT / f"configs/{n}.json")) for n in ("claude-haiku-5-5", "mistral-small-2603-high"))
    assert a["harness"] == b["harness"] == {"name": "team-agent", "version": "1.2", "adapter": "cmd"}
    assert "temperature" not in a["config"] and b["config"]["temperature"] == 0.7 and b["reasoning_effort"] == "high"
