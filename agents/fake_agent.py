#!/usr/bin/env python3
"""FAKE agent, for testing the submission pipeline only. No model is called.
It hands in a saved submission (PAYLOAD/<task>/submission.json + delta.npz) or, with --mode empty, nothing. Its model id must start with FAKE-."""
import argparse, os, shutil, subprocess, sys
from pathlib import Path
from events import Log

ap = argparse.ArgumentParser()
ap.add_argument("--model", required=True); ap.add_argument("--payload", type=Path); ap.add_argument("--mode", default="replay", choices=["replay", "empty"])
a = ap.parse_args()
if not a.model.startswith("FAKE-"):
    sys.exit("the model id of a fake agent must start with FAKE-")
log = Log(a.model, "fake-agent")


def run(cmd, why):
    log.say(why, cmd, {"input_tokens": 10, "output_tokens": 5})
    p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=120)
    log.result((p.stdout + p.stderr)[-4000:])


run("head -5 TASK.md", "FAKE TRACE. This is a scripted test run, no model is thinking here.")
src = (a.payload / Path("TASK.md").read_text().split(":")[0].strip("# ").strip()) if a.payload else None
if a.mode == "replay" and src and src.is_dir():
    for f in src.iterdir():
        shutil.copy(f, f.name)
    kind = "delta" if Path("delta.npz").exists() else "report"
    run("python wb.py submit-delta delta.npz" if kind == "delta" else "python wb.py submit-report report.json", "FAKE TRACE. Handing in a saved file.")
log.say("FAKE TRACE. Done.", None, {"input_tokens": 10, "output_tokens": 5}); log.end()
