"""The dry run: a ready-made submission with one scripted run, no model and no compute. It walks the whole way (pull request, check,
answer from the bot) and never reaches the board. Known by the fingerprints of its evidence files."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

TEMPLATE = Path(__file__).with_name("dummy_submission")


def _evidence(run_dir: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(run_dir.iterdir()) if p.is_file() and p.name != "run.json"}


def is_dummy(files: dict[str, str]) -> bool:
    """files of one run folder, {name: sha256}: exactly the ready-made ones? (run.json holds the user's name, so it is left out)"""
    return {k: v for k, v in files.items() if k != "run.json"} == _evidence(next((TEMPLATE / "runs").iterdir()))


def make(user: str, out) -> Path:
    sid = time.strftime("%Y%m%d-dummy-%H%M%S", time.gmtime())
    root = Path(out) / "submissions" / user / sid
    shutil.copytree(TEMPLATE, root)
    for f in (root / "submission.json", *root.glob("runs/*/run.json")):
        f.write_text(f.read_text().replace("SUBMITTER", user).replace("20261230-dummy", sid))
    return root


def send(hub_spec: str, user: str | None = None) -> dict:
    from .hub import make_hub
    hub = make_hub(hub_spec)
    user = user or hub.whoami()
    with tempfile.TemporaryDirectory(prefix="wbc-dummy-") as tmp:
        sid = json.loads((make(user, tmp) / "submission.json").read_text())["submission_id"]
        num = hub.open_pr("inbox", Path(tmp), f"[wb-arxiv] {user}/{sid}: dry run, no model", user)
    return {"pr": num, "id": f"{user}/{sid}", "url": hub.pr_url("inbox", num)}
