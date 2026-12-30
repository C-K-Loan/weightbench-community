"""`wbc submit`: run every check, refuse on any FAIL, then open one pull request on the intake hub.

The pull request holds exactly one folder, submissions/<user>/<submission_id>/ (contract section 9).
The check results are written into submission.json (field `checks`) before the upload.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import TOOL_NAME, TOOL_VERSION
from .checks import FAIL, Finding, has_fail, run_checks
from .hub import make_hub

TITLE_PREFIX = "[wb-arxiv] "
MAX_OPEN_PER_AUTHOR = 3


class SubmitError(Exception):
    pass


MAX_COMMENT = 30_000  # the Hub refuses comments over 65,536 characters


def _kind_label(sub: dict) -> str:
    if sub["kind"] == "experiment":
        return f"experiment:{sub['experiment']}"
    return sub["kind"]


def make_title(sub: dict) -> str:
    return (f"{TITLE_PREFIX}{sub['submitter']}/{sub['submission_id']}: {sub['runs_started']} runs, "
            f"{sub['model']}, {_kind_label(sub)}")


def checklist(findings: list[Finding], sub: dict) -> str:
    lines = [f"Checklist (contract section 8) for {sub['submitter']}/{sub['submission_id']}",
             f"runs_planned {sub['runs_planned']} / runs_started {sub['runs_started']}", ""]
    passed = Counter(f.id for f in findings if f.status == "pass")
    seen = set()
    for f in findings:  # a check that passed for many runs is one line: 54 runs would not fit into one comment
        if f.status == "pass" and passed[f.id] > 1:
            if f.id not in seen:
                lines.append(f"- [x] {f.id}: pass, {passed[f.id]} times")
            seen.add(f.id)
            continue
        tick = "x" if f.status in ("pass", "flag", "skip") else " "
        lines.append(f"- [{tick}] {f.id}: {f.status} {f.note[:300]}")
    text = "\n".join(lines)
    return text if len(text) <= MAX_COMMENT else text[:MAX_COMMENT].rsplit("\n", 1)[0] + "\n- more in submission.json, field `checks`"


def submit(root, *, hub_spec: str, repo: str = "inbox", author: str, allow_fake: bool = False,
           bench_root=None) -> dict:
    root = Path(root).resolve()
    sub_path = root / "submission.json"
    if not sub_path.is_file():
        raise SubmitError("submission.json missing")
    sub = json.loads(sub_path.read_text())
    user = root.parent.name
    if author != user or sub.get("submitter") != user:
        raise SubmitError(f"author {author!r} must be the submitter {user!r}: pull requests come from the submitter")
    findings = run_checks(root, allow_fake=allow_fake, bench_root=bench_root)
    if has_fail(findings):
        bad = [f for f in findings if f.status == FAIL]
        raise SubmitError("refused, checks fail: " + "; ".join(f"{f.id}: {f.note}" for f in bad[:6]))
    hub = make_hub(hub_spec)
    prs = hub.list_prs(repo)
    open_mine = [p for p in prs if p["author"] == author and p["status"] == "open"]
    if len(open_mine) >= MAX_OPEN_PER_AUTHOR:
        raise SubmitError(f"{author} already has {len(open_mine)} open pull requests (limit 3)")
    key = f"{TITLE_PREFIX}{user}/{sub['submission_id']}:"
    if any(p["title"].startswith(key) for p in prs):
        raise SubmitError(f"a pull request for {user}/{sub['submission_id']} exists: never open a second one")
    sub["checks"] = [{"id": f.id, "status": f.status, "note": f.note} for f in findings]
    sub["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sub["wbc_version"] = f"{TOOL_NAME} {TOOL_VERSION}"
    sub_path.write_text(json.dumps(sub, indent=2, sort_keys=True) + "\n")
    title = make_title(sub)
    stage = Path(tempfile.mkdtemp(prefix="wbc-stage-"))
    try:
        target = stage / "submissions" / user / sub["submission_id"]
        shutil.copytree(root, target)
        num = hub.open_pr(repo, stage, title, author)
        hub.comment(repo, num, checklist(findings, sub))
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {"pr": num, "title": title, "checks": len(findings)}
