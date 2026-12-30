"""Fetch one pull request's tree from the hub: bytes only.

    python -m pipeline.fetch --hub local:DIR|hf:OWNER --pr N --sha S --out DIR

The pull request must hold exactly one ``submissions/<hf_user>/<submission_id>/`` folder and nothing else. The only
content read is the ``runs`` list of its submission.json, to see whether every listed run folder is there.
Exit 0: fetched. Exit 2: refused (limits, links, layout, bad hub answer). Exit 3: incomplete, waiting for runs.
Limits: 2,000 files, 500 MB in all, 25 MB per file (decimal). Files over the limits are removed again.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from pipeline import common
from pipeline.common import Incomplete, Refused
from wbc.hub import HubError


def _walk(root: Path) -> tuple[int, int]:
    """Count files and bytes under root; refuse links, non-regular files and over-limit trees."""
    n_files, total = 0, 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise Refused(f"link refused: {path.relative_to(root).as_posix()}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise Refused(f"not a regular file: {path.relative_to(root).as_posix()}")
        size = path.stat().st_size
        if size > common.MAX_FILE_BYTES:
            raise Refused(f"file over 25 MB: {path.relative_to(root).as_posix()}")
        n_files += 1
        total += size
        if n_files > common.MAX_FILES:
            raise Refused("more than 2,000 files")
        if total > common.MAX_TREE_BYTES:
            raise Refused("more than 500 MB")
    return n_files, total


def _submission_dir(root: Path) -> Path:
    tops = sorted(p.name for p in root.iterdir())
    if tops != ["submissions"]:
        raise Refused(f"top level must hold only submissions/, found {tops[:5]}")
    users = [p for p in (root / "submissions").iterdir()]
    if len(users) != 1 or not users[0].is_dir() or not common.user_ok(users[0].name):
        raise Refused("expected exactly one submitter folder under submissions/")
    subs = [p for p in users[0].iterdir()]
    if len(subs) != 1 or not subs[0].is_dir() or not common.submission_id_ok(subs[0].name):
        raise Refused("expected exactly one submission folder under the submitter")
    return subs[0]


def fetch(hub, pr: int, sha: str, out: Path) -> dict:
    """Download the pull request into ``out`` (must be empty or missing). Returns a summary.

    Raises Refused (the folder is removed again) or Incomplete (the files stay, nothing is judged yet)."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise Refused("output folder is not empty")
    out.mkdir(parents=True, exist_ok=True)
    try:
        return _fetch_into(hub, pr, sha, out)
    except Refused:
        shutil.rmtree(out, ignore_errors=True)
        raise


def _fetch_into(hub, pr: int, sha: str, out: Path) -> dict:
    try:
        hub.download_pr("inbox", pr, sha, out)          # HubError, sha mismatch, missing pull request
    except HubError as e:  # the submission is at fault; a network error is not, it stops the job and is tried again
        raise Refused(f"download refused: {common.clean_text(e, 200)}") from e
    n_files, total = _walk(out)
    sub = _submission_dir(out)
    if not (sub / "submission.json").exists():
        raise Incomplete("submission.json not in the pull request yet")
    meta = common.read_json_file(sub / "submission.json")
    if not isinstance(meta, dict) or not isinstance(meta.get("runs"), list):
        raise Refused("submission.json has no runs list")
    listed = meta["runs"]
    if not all(common.run_id_ok(r) for r in listed):
        raise Refused("submission.json lists a run id with a bad name")
    missing = [r for r in listed if not (sub / "runs" / r).is_dir()]
    summary = {"submission": sub.relative_to(out).as_posix(), "files": n_files, "bytes": total,
               "runs_listed": len(listed), "runs_missing": missing[:50], "n_missing": len(missing)}
    if missing:
        raise Incomplete(f"{len(missing)} of {len(listed)} listed runs not in the pull request yet")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        hub = common.make_hub(a.hub)
        summary = fetch(hub, a.pr, a.sha, Path(a.out))
    except Incomplete as e:
        print(json.dumps({"status": "incomplete", "note": str(e)}))
        return common.EXIT_INCOMPLETE
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **summary}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
