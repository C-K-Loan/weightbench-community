"""pipeline/sandbox.sh: no network, empty environment, no HOME, read-only inputs, only OUT writable, limits."""
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_pipeline_support import REPO, workdir

SANDBOX = REPO / "pipeline" / "sandbox.sh"
needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap not installed")
PROBE = r'''
import json, os, socket, sys
out = {}
port = int(sys.argv[-1])
s = socket.socket(); s.settimeout(3)
try:
    s.connect(("127.0.0.1", port)); out["connect"] = "OPEN"
except OSError as e:
    out["connect"] = type(e).__name__
out["ifaces"] = sorted(n for _, n in socket.if_nameindex())
out["env_keys"] = sorted(os.environ)
out["home"] = os.environ.get("HOME")
out["fake_home_visible"] = os.path.exists(os.environ.get("FAKE_HOME_PROBE", "/nonexistent"))
out["bench_runs_visible"] = os.path.exists(os.environ.get("BENCH_RUNS_PROBE", "/nonexistent"))
out["home_listing"] = sorted(os.listdir(os.path.expanduser("~"))) if os.path.isdir(os.path.expanduser("~")) else None
work = sys.argv[sys.argv.index("--work") + 1]
inp = sys.argv[sys.argv.index("--in") + 1]
for name, target in [("write_work", os.path.join(work, "probe.txt")),
                     ("write_in", os.path.join(inp, "probe.txt")),
                     ("write_repo", os.path.join(os.environ.get("REPO_PROBE", "/nonexistent"), "probe.txt"))]:
    try:
        open(target, "w").write("x"); out[name] = "WRITABLE"
    except OSError as e:
        out[name] = type(e).__name__
mode = open(os.path.join(inp, "mode.txt")).read().strip() if os.path.exists(os.path.join(inp, "mode.txt")) else ""
if mode == "mem":
    try:
        x = bytearray(2 * 1024 ** 3); out["mem"] = "allocated"
    except MemoryError:
        out["mem"] = "MemoryError"
if mode == "sleep":
    import time; time.sleep(60)
print(json.dumps(out, sort_keys=True))
'''


@pytest.fixture()
def probe_env(tmp_path_factory=None):
    root = workdir("sandbox")
    script_dir = root / "probe"
    script_dir.mkdir()
    (script_dir / "probe.py").write_text(PROBE)
    inp = root / "in"
    inp.mkdir()
    (inp / "x.json").write_text("{}")
    art = root / "artifacts"
    art.mkdir()
    bench = root / "bench"
    (bench / "weightbench").mkdir(parents=True)
    (bench / "runs").mkdir()
    (bench / "runs" / "secret.json").write_text("{}")
    out = root / "out"
    out.mkdir()
    fake_home = root / "fakehome"
    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".claude" / ".credentials.json").write_text('{"token": "fake"}')
    return {"root": root, "script": script_dir / "probe.py", "in": inp, "art": art, "bench": bench, "out": out,
            "fake_home": fake_home}


def _run(env_probe, port, extra_env=None, timeout=240, mode=None):
    if mode:
        (env_probe["in"] / "mode.txt").write_text(mode)
    env = {k: v for k, v in os.environ.items() if k not in ("SANDBOX_SCRIPT",)}
    env.update({"PYTHON": sys.executable, "SANDBOX_SCRIPT": str(env_probe["script"]),
                "FAKE_HOME_PROBE": str(env_probe["fake_home"]), "REPO_PROBE": str(REPO),
                "BENCH_RUNS_PROBE": str(env_probe["bench"] / "runs" / "secret.json"),
                "HOME": str(env_probe["fake_home"])})
    env.update(extra_env or {})
    cmd = ["bash", str(SANDBOX), "--in", str(env_probe["in"]), "--bench", str(env_probe["bench"]),
           "--artifacts", str(env_probe["art"]), "--out", str(env_probe["out"]),
           "--pr", "1", "--sha", "a" * 40, "--author", "testuser", "--", str(port)]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)


@needs_bwrap
def test_network_connect_fails_and_only_loopback_exists(probe_env):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        r = _run(probe_env, port)
    finally:
        srv.close()
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout.strip().splitlines()[-1])
    assert info["connect"] != "OPEN"
    assert info["ifaces"] == ["lo"]


@needs_bwrap
def test_environment_is_empty_and_home_hidden(probe_env):
    r = _run(probe_env, 1)
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout.strip().splitlines()[-1])
    assert info["home"] == "/nonexistent"
    assert set(info["env_keys"]) <= {"HOME", "LANG", "MKL_NUM_THREADS", "OMP_NUM_THREADS",
                                     "OPENBLAS_NUM_THREADS", "PATH", "PWD", "PYTHONDONTWRITEBYTECODE", "TMPDIR"}
    # the token file of the host's home (here a fake one, under a fake HOME) is not visible inside
    assert info["fake_home_visible"] is False
    assert info["bench_runs_visible"] is False      # the benchmark's own runs/ are never bound
    # the real home: only the interpreter's own prefix may show up, never its .claude folder
    listing = info["home_listing"] or []
    assert ".claude" not in listing and ".ssh" not in listing


@needs_bwrap
def test_only_out_is_writable(probe_env):
    r = _run(probe_env, 1)
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout.strip().splitlines()[-1])
    assert info["write_work"] == "WRITABLE"
    assert info["write_in"] != "WRITABLE"
    assert info["write_repo"] != "WRITABLE"


@needs_bwrap
def test_memory_limit_stops_a_large_allocation(probe_env):
    r = _run(probe_env, 1, extra_env={"SANDBOX_MEM_MB": "1024"}, mode="mem")
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout.strip().splitlines()[-1])
    assert info["mem"] == "MemoryError"


@needs_bwrap
def test_timeout_kills_the_run(probe_env):
    r = _run(probe_env, 1, extra_env={"SANDBOX_TIMEOUT": "3"}, mode="sleep")
    assert r.returncode != 0


def test_refuses_a_missing_folder(probe_env):
    cmd = ["bash", str(SANDBOX), "--in", "/nonexistent-in", "--bench", str(probe_env["bench"]),
           "--artifacts", str(probe_env["art"]), "--out", str(probe_env["out"])]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 2
