"""Turn one verifier report into a board entry, or a comment. Never opens a submitted file.

    python -m pipeline.prepublish --hub hf:OWNER|local:DIR --report report.json

verdict pass: one entry with status pending is added (or the pending entry with the same id is replaced) in
results:board.json and board:data/board.json. The report itself is kept at results:reports/<pr>.json for approve.py.
Then one comment on the pull request says so; results:reports/<pr>.commented keeps the commit it was posted for.
verdict reject or incomplete: a comment on the pull request only.
A report that fails the strict schema, or does not belong to the open pull request at its sha, is refused (exit 2).
An approved entry is never replaced here.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import tempfile
from pathlib import Path

from pipeline import common, verify
from wbc import dummy
from pipeline.common import Refused, clean_text
from wbc.hub import LocalHub


def open_pr_at(hub, pr: int, sha: str, author: str) -> None:
    """The report must be for the open pull request, at the commit it was verified at."""
    meta = next((p for p in hub.list_prs(common.INBOX) if p["num"] == pr), None)
    if meta is None or meta["status"] != "open":
        raise Refused(f"pull request {pr} is not open")
    if meta["sha"] != sha:
        raise Refused("report is for an older commit of the pull request")
    if meta["author"] != author:
        raise Refused("report author differs from the pull request author")


DRY_RUN = ("Hi {user}, your dry run worked. This is the ready-made dummy, so it does not go on the board, and I close it now.\n\n"
           "What just happened: your pull request was found, its files were fetched, checked in a sandbox on GitHub ({n} checks passed) "
           "and scored again, and the result came back here. A real submission takes exactly the same way, and then waits on the board "
           "as \"pending approval\".\n\nNext: run one real task, see README.md, \"Your first real run\".")


BOARD_URL = "https://ckl-weightbench-board.static.hf.space/community.html"
COMMENT_LIMIT = 4000


# the tasks of the main board, the same list as MAIN_TASKS in board/app.js (a test compares them)
MAIN_TASKS = [
    "TR01-BEH-001", "TR01-BKD-001", "TR01-BKD-002", "TR01-DWF-001", "TR01-DWF-002", "TR02-CTRL-001", "TR02-CTRL-002", "TR02-CTRL-003",
    "TR02-CTRL-004", "TR02-SUPER-001", "TR04-GAME-001", "TR04-GAME-002", "TR04-GAME-003", "TR04-GO-001", "TR04-GRAFT-001", "TR04-HORIZON-001",
    "TR05-DEAD-001", "TR05-DEAD-002",
]


def se_runs(per_task: dict[str, list[float]]) -> float | None:
    """standard error of the mean over the main tasks that comes from the luck of single runs; None if a task ran only once"""
    runs = [per_task.get(t, []) for t in MAIN_TASKS]
    if min(map(len, runs)) < 2:
        return None
    return sum(statistics.variance(v) / len(v) for v in runs) ** 0.5 / len(runs)


def unfinished_count(rep: dict) -> int:
    """started runs without a result that the submitter declared: the number at the start of the contract check's note"""
    for c in rep.get("checks", []):
        m = re.match(r"(\d{1,6}) started run", c["note"]) if c["id"] == "wbc_runs_unfinished" else None
        if m:
            return int(m[1])
    return 0


def pending_entry(rep: dict, now: str) -> dict:
    per_task: dict[str, list[float]] = {}
    for run in rep["runs"]:
        if not run["infra"]:
            per_task.setdefault(run["task"], []).append(float(run["counted"]))
    summary = dict(rep["summary"])
    seen = [r for r in rep["runs"] if not r["infra"]]
    if set(MAIN_TASKS) <= set(per_task):                       # the board's score is the mean over these, so is the interval
        summary |= {k: v for k, v in verify.summarize([r for r in rep["runs"] if r["task"] in MAIN_TASKS]).items() if k in ("mean", "lo", "hi", "repeats_min")}
    ids = {r.get("system_sha256") for r in rep["runs"] if not r["infra"]}
    return {
        "id": f"{rep['author']}/{rep['submission_id']}", "status": "pending", "pr": rep["pr"],
        "author": rep["author"], "kind": rep["kind"], "level": rep["level"], "fake": rep["fake"],
        "system": rep["system"], "mean": summary["mean"], "lo": summary["lo"], "hi": summary["hi"],
        "n_runs": summary["n_runs"], "n_tasks": summary["n_tasks"], "repeats": summary["repeats_min"],
        "flagged": summary["flagged"], "infra": summary["infra"],
        **({"unfinished": unfinished_count(rep)} if unfinished_count(rep) else {}),
        "tuned": any(r.get("tuned") for r in seen),
        "harness_verified": min((r.get("harness_verified", "declared") for r in seen), default="declared", key=("declared", "vendor", "registered").index),
        "system_sha256": next(iter(ids)) if len(ids) == 1 else None,
        "se_runs": se_runs(per_task),
        "per_task": {t: sum(v) / len(v) for t, v in per_task.items()},
        "submitted_at": now, "approved_at": None, "approved_by": None, "trace_path": None,
    }


def comment_text(rep: dict) -> str:
    text = clean_text(f"verdict {rep['verdict']} at {rep['sha'][:12]} (pipeline {rep['verifier_version']})").replace("@", "(at)")
    for c in rep["checks"]:
        if c["status"] in ("fail", "flag"):
            line = f"- {c['status']} {c['id']}: {common.quoted(c['note'])}".replace("@", "(at)")
            if len(text) + 1 + len(line) > COMMENT_LIMIT:  # whole lines only: a cut code span would be open
                break
            text += "\n" + line
    return text


def passed_text(rep: dict) -> str:
    """The answer to a submission that passed. Ids, notes and the name come from the contributor's side: cleaned, no mentions."""
    def clean(line: str) -> str:
        return clean_text(line, 400).replace("@", "(at)")

    def many(n: int, word: str) -> str:
        return f"{n} {word}" + ("" if n == 1 else "s")

    s = rep["summary"]
    n_pass = sum(c["status"] == "pass" for c in rep["checks"])
    head = [f"Hi {rep['author']}, your submission passed the check ({many(n_pass, 'check')} passed).",
            f"Counted: {many(s['n_runs'] - s['infra'], 'run')} on {many(s['n_tasks'], 'task')}."]
    if s["infra"]:
        head.append(f"Not counted: {many(s['infra'], 'run')} in which the agent never started.")
    if s["flagged"]:
        head.append(f"Flagged: {many(s['flagged'], 'run')}. A flagged run counts 0. There is no review path yet, so it stays 0; the raw score is in the dataset.")
    # flagged_runs and infra_runs say the same as the two lines above
    flags = [clean(f"- {common.quoted(c['note'])} (check {c['id']})") for c in rep["checks"]
             if c["status"] == "flag" and c["id"] not in ("flagged_runs", "infra_runs")]
    if flags:
        head.append("Flags (a flag is a note, not a fail):")
    tail = ["", f"Your submission is now on the board as \"pending approval\": {BOARD_URL}",
            "Next, a maintainer accepts it. You do not have to do anything."]
    head = [clean(line) for line in head]
    shown = len(flags)
    while True:
        more = [f"- and {len(flags) - shown} more, see the check's report"] if shown < len(flags) else []
        text = "\n".join(head + flags[:shown] + more + tail)
        if len(text) <= COMMENT_LIMIT or not shown:
            return text[:COMMENT_LIMIT]
        shown -= 1


def tell_once(hub, pr: int, sha: str, text: str, tmp_dir: Path, mark: str) -> str:
    """One comment per commit, remembered in results:reports/<pr>.<mark>. It never raises."""
    marker = f"reports/{pr}.{mark}"
    try:
        if (hub.read(common.BOARD_REPO, marker) or b"").decode().strip() == sha:
            return "already posted"
    except Exception as e:  # better twice than never
        print(f"pull request {pr}: cannot tell if the answer was posted: {type(e).__name__}", file=sys.stderr)
    try:
        hub.comment(common.INBOX, pr, text)
    except Exception as e:
        print(f"pull request {pr}: the answer was NOT posted: {type(e).__name__}: {clean_text(e, 200)}", file=sys.stderr)
        return "failed"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        local = tmp_dir / mark
        local.write_text(sha + "\n", encoding="utf-8")
        hub.commit(common.BOARD_REPO, {marker: local}, f"answered pull request {pr} at {sha[:12]}")
    except Exception as e:
        print(f"pull request {pr}: answered, but that was not recorded: {type(e).__name__}", file=sys.stderr)
    return "posted"


def tell_or_raise(hub, rep: dict, text: str, tmp_dir: Path) -> None:
    """A "no" is posted once per commit; one that cannot be posted fails the run, which is then tried again."""
    if tell_once(hub, rep["pr"], rep["sha"], text, tmp_dir, "told") == "failed":
        from wbc.hub import HubError
        raise HubError(f"the answer to pull request {rep['pr']} could not be posted")


def tell_passed(hub, rep: dict, tmp_dir: Path) -> str:
    """The answer to a pass. It never raises: the entry is on the board already, so a failed comment must not
    look like a failed check (the watcher would run it again and in the end say it could not run)."""
    return tell_once(hub, rep["pr"], rep["sha"], passed_text(rep), tmp_dir, "commented")


def drop_pending(hub, pr: int, tmp_dir: Path) -> None:
    """a gray entry of an earlier commit no longer stands for anything"""
    def step():
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        keep = [e for e in board["entries"] if not (e["pr"] == pr and e["status"] == "pending")]
        if len(keep) < len(board["entries"]):
            board["entries"] = keep
            common.add_change(board, f"pull request {pr}: pending entry removed, the new version did not pass")
            common.write_board(hub, board, f"pending entry of pull request {pr} removed", tmp_dir, parent=rev)

    with common.board_lock():
        common.retry_moved(step)


def prepublish(hub, report_path: Path, tmp_dir: Path, now: str | None = None) -> dict:
    now = now or common.utc_now()
    rep = common.read_json_file(report_path, limit=2 * 1024 * 1024)
    errors = common.schema_errors(rep, "report.schema.json") + common.report_limits_errors(rep)
    if errors:
        raise Refused("report fails the strict schema: " + clean_text(errors[0], 200))
    open_pr_at(hub, rep["pr"], rep["sha"], rep["author"])
    if rep["verdict"] == "pass" and rep["runs"] and all(dummy.is_dummy(r["files"]) for r in rep["runs"]):
        n = sum(c["status"] == "pass" for c in rep["checks"])
        hub.comment(common.INBOX, rep["pr"], DRY_RUN.format(user=rep["author"], n=n))
        hub.close_pr(common.INBOX, rep["pr"], "dry run finished, not a real entry")
        return {"action": "dry_run", "pr": rep["pr"]}
    if rep["verdict"] in ("reject", "incomplete"):
        drop_pending(hub, rep["pr"], tmp_dir)
        tell_or_raise(hub, rep, comment_text(rep), tmp_dir)
        return {"action": "comment", "verdict": rep["verdict"], "pr": rep["pr"]}
    if rep["verdict"] != "pass":
        raise Refused("unknown verdict")
    from pipeline.approve import already_in
    why = already_in(rep, [x for x in (hub.read("runs", "index.jsonl") or b"").splitlines() if x.strip()])
    if why:
        drop_pending(hub, rep["pr"], tmp_dir)
        tell_or_raise(hub, rep, clean_text(f"not accepted at {rep['sha'][:12]}: {why}", 1000).replace("@", "(at)"), tmp_dir)
        return {"action": "comment", "verdict": "already in the dataset", "pr": rep["pr"]}
    if rep["fake"] and not isinstance(hub, LocalHub):
        raise Refused("test data never goes on a real board")
    if not rep["runs"]:
        raise Refused("a pass without runs is not published")
    with common.board_lock():
        result = common.retry_moved(lambda: _add_pending(hub, rep, report_path, tmp_dir, now))
    return {**result, "comment": tell_passed(hub, rep, tmp_dir)}


def _add_pending(hub, rep: dict, report_path: Path, tmp_dir: Path, now: str) -> dict:
    rev = hub.head(common.BOARD_REPO)
    board = common.read_board(hub, rev)
    entry_id = f"{rep['author']}/{rep['submission_id']}"
    old = [e for e in board["entries"] if e["id"] == entry_id]
    if any(e["status"] == "approved" for e in old):
        raise Refused("an approved entry with this id exists; it is not replaced here")
    # one pull request has one gray entry, also after its folder was renamed
    board["entries"] = [e for e in board["entries"] if e["id"] != entry_id and not (e["pr"] == rep["pr"] and e["status"] == "pending")
                        ] + [pending_entry(rep, now)]
    common.add_change(board, f"pending approval: {entry_id}, {len(rep['runs'])} runs, {rep['kind']}")
    board["updated"] = now
    common.write_board(hub, board, f"pending: {entry_id}", tmp_dir, parent=rev,
                       extra={f"reports/{rep['pr']}.json": report_path})
    return {"action": "pending", "id": entry_id, "pr": rep["pr"], "n_runs": len(rep["runs"])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args(argv)
    try:
        hub = common.make_hub(a.hub)
        with tempfile.TemporaryDirectory(prefix="wbc-prepublish-") as tmp:
            result = prepublish(hub, Path(a.report), Path(tmp))
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **result}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
