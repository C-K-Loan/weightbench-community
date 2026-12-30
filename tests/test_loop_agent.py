"""The local agent against a fake model server that asks for nasty commands: its log must stay valid JSON and end properly."""
import hashlib, http.server, json, shutil, subprocess, sys, threading
from pathlib import Path

CMDS = ["head -c 5000 /dev/urandom", "printf 'a\\0b'", "seq 1 100000", "false", "exit 3", "sleep 300 & echo started; disown", "echo $((1/0))", "printf '\\xaa\\xfc'"]


def test_log_stays_valid(tmp_path):
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); n = len(seen); seen.append(len(body["messages"]))
            if n == 4:  # too long: the agent must drop old steps and try again
                self.send_response(400); self.end_headers(); self.wfile.write(b"maximum context length is 1000 tokens"); return
            k = n - (n > 4)
            text = f"x\n```bash\n{CMDS[k]}\n```" if k < len(CMDS) else "DONE"
            out = json.dumps({"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(out)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "p.md").write_text("task")
    agents = tmp_path / "agents"; shutil.copytree(Path(__file__).parent.parent / "agents", agents)
    cfg = {"model": "m", "body": {"max_tokens": 10}, "seed_field": "seed", "context_tokens": 1000, "output_chars": 5000, "command_seconds": 2, "usd_per_million": {"input": 1, "output": 1}}
    (tmp_path / "c.json").write_text(json.dumps(cfg))
    r = subprocess.run([sys.executable, "-B", str(agents / "loop_agent.py"), "--config", str(tmp_path / "c.json"), "--prompt-file", str(tmp_path / "p.md"), "--port", str(srv.server_port), "--max-turns", "30"], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    srv.shutdown(); assert r.returncode == 0, r.stderr
    ev = [json.loads(line) for line in r.stdout.splitlines()]
    assert ev[-1]["type"] == "result" and ev[-1]["subtype"] == "success"
    assert sum(e["type"] == "user" for e in ev) == len(CMDS) and seen[5] < seen[4]
    assert any(e.get("subtype") == "context_drop" for e in ev) and ev[-1]["stop_reason"] == "done"
    assert all("t" in e and e["agent_id"] == "main" for e in ev) and all("call" in e for e in ev if e["type"] == "assistant")
    h = ev[0]["harness"]
    assert h["fingerprint"]["launch_prompt_sha256"] == hashlib.sha256(b"task").hexdigest() and h["config"] == cfg
    lines = subprocess.run(["sha256sum", "events.py", "loop_agent.py", "run_task.sh"], cwd=agents, capture_output=True).stdout
    assert h["fingerprint"]["harness_code_sha256"] == hashlib.sha256(lines).hexdigest()   # anybody can check it by hand
    assert ev[-1]["total_cost_usd"] > 0


def test_registry_names_the_code_in_this_repo():
    """Changed the harness, its prompt or a config? Give it a new version (or the config a new name) and run `python -m wbc fingerprint`."""
    from wbc import fingerprint
    (name, versions), = fingerprint.entry().items()
    known = json.loads(fingerprint.REGISTRY.read_text())[name]
    for v, want in versions.items():
        assert known[v] == want


def test_the_task_is_never_forgotten():
    sys.path.insert(0, str(Path(__file__).parent.parent / "agents"))
    import loop_agent as la

    class L:
        def note(self, *a, **k): pass
    msgs = [{"role": "x", "content": str(i)} for i in range(20)]
    assert la.drop(msgs, 3, L(), "") and [m["content"].split("\n")[0] for m in msgs[:5]] == ["0", "1", "2", "3", "10"]
    while la.drop(msgs, 3, L(), ""):
        pass
    assert len(msgs) >= 6 and msgs[2]["content"] == "2" and msgs[-1]["content"] == "19" and msgs[3]["content"].count("removed") == 1


def agent():
    sys.path.insert(0, str(Path(__file__).parent.parent / "agents"))
    import loop_agent
    return loop_agent


def test_shell_holds_its_limits():
    import resource, time
    la = agent()
    t = time.time(); out = la.shell("yes", 1)
    assert "stopped after 1 s" in out and len(out) < 3 * la.CAP and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 400_000
    la.shell("setsid sleep 7", 1)   # leaves the group; the turn must still end
    out = la.shell("sleep 7.31 & echo hi", 5); assert out == "hi\n"
    assert time.time() - t < 4 and subprocess.run(["pgrep", "-fx", "sleep 7.31"]).returncode == 1
    assert la.shell("seq 1 60000", 5).endswith("60000\n") and la.shell("exec >&- 2>&-; exit 3", 5) == "(no output, exit 3)"


def test_first_block():
    f = agent().first_block
    assert f("a\n```bash\nls\n```\nOutput:\n```\nx\n```") == ("a", "ls\n", False)
    cmd = "cat > n.md <<'EOF'\nuse\n```python\n1\n```\nEOF\n"
    assert f(f"```bash\n{cmd}```") == ("", cmd, False)
    assert f("```bash\nls\n```\n```bash\npwd\n```")[1:] == ("ls\n", True) and f("```bash\nls") is None and f("DONE") is None
    assert f("```bash\ngrep -c '```' a.md\n```")[1] == "grep -c '```' a.md\n" and f("```bash\nls```")[1] == "ls"
    assert f("```bash\nls\n```bash\npwd\n```")[1:] == ("ls\n", True)


def test_only_real_length_errors_drop_history():
    r = agent().TOO_LONG
    assert not r.search("max_tokens must not exceed 4096") and not r.search("random_seed is not allowed in this context")
    for text in ("This model's maximum context length is 32768 tokens", "the request exceeds the available context size", "Prompt is too long"):
        assert r.search(text)


def test_all_configs_keep_the_limits_the_prompt_names():
    for p in (Path(__file__).parent.parent / "agents/configs").glob("*.json"):
        c = json.loads(p.read_text()); assert (c["command_seconds"], c["output_chars"]) == (120, 5000)


def test_odd_answers_of_the_server_are_not_our_crash(tmp_path):
    n = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"])); n.append(1)
            if len(n) == 1:      # an error message that breaks off
                self.send_response(503); self.send_header("Content-Length", "500"); self.end_headers(); self.wfile.write(b"x"); return
            bad = {2: {"message": {"content": 7}}, 3: {"message": {"content": [{"type": "thinking", "thinking": "hm"}, None, {"type": "text", "text": "DONE"}]}}}[len(n)]
            out = json.dumps({"choices": [bad], "usage": {2: "n/a", 3: {"prompt_tokens": "12", "completion_tokens": 1}}[len(n)]}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(out)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "p.md").write_text("task")
    (tmp_path / "c.json").write_text(json.dumps({"model": "m", "body": {"max_tokens": 10}, "seed_field": "seed", "context_tokens": 1000, "output_chars": 5000, "command_seconds": 2, "usd_per_million": {"input": 1, "output": 1}}))
    r = subprocess.run([sys.executable, "-B", str(Path(__file__).parent.parent / "agents/loop_agent.py"), "--config", str(tmp_path / "c.json"), "--prompt-file", str(tmp_path / "p.md"), "--port", str(srv.server_port), "--max-turns", "9"], capture_output=True, text=True, timeout=30)
    srv.shutdown(); assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.splitlines()[-1])["stop_reason"] == "done" and len(n) == 3
