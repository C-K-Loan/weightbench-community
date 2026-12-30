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
                self.send_response(400); self.end_headers(); return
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
    h = ev[0]["harness"]
    assert h["task_prompt_sha256"] == hashlib.sha256(b"task").hexdigest() and h["config"] == cfg and len(h["code_sha256"]) == 64
    assert ev[-1]["total_cost_usd"] > 0
