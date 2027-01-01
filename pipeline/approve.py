"""A maintainer approves or rejects a pending submission. Runs by hand (workflow_dispatch) with a human's approval.

    python -m pipeline.approve --hub hf:OWNER|local:DIR --pr N --by NAME [--own-runs]
    python -m pipeline.approve --hub hf:OWNER|local:DIR --pr N --by NAME --reject "REASON"

approve: the report stored for the pull request must be a pass at the pull request's current commit. The commit
is downloaded again, and every file of every run folder is hashed and compared with the report. Only then the
submission folder is copied to runs:submissions/<user>/<id>/, and the board entry becomes approved with its
trace_path. The author cannot approve their own submission unless --own-runs is given; that is recorded in
the board's changes.
approve on an entry that is approved already only closes its pull request, if that failed before.
reject: the pending entry is removed, a line goes into changes, the pull request is commented and closed.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from pipeline import common, fetch
from pipeline.common import Refused, clean_text


def _meta(hub, pr: int) -> dict:
    meta = next((p for p in hub.list_prs(common.INBOX) if p["num"] == pr), None)
    if meta is None:
        raise Refused(f"no pull request {pr}")
    return meta


def _tree_hashes(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise Refused("link in the downloaded submission")
        if path.is_file():
            out[path.relative_to(root).as_posix()] = common.sha256_file(path)
    return out


def axis_columns(meta: dict) -> dict:
    """The place of a run in the taxonomy, as columns of the dataset table."""
    from wbc.axes import AXIS_NAMES, axis_values
    axes = axis_values(meta)
    return {"agents": meta.get("n_agents"), **{f"axis_{a}_{name}": ", ".join(axes[a]) if a in axes else None for a, name in AXIS_NAMES.items()}}


def index_row(run: dict, rep: dict, sub: Path, rel_root: str, now: str) -> dict:
    meta = json.loads((sub / "runs" / run["run_id"] / "run.json").read_text())
    plan, path = {}, sub / "experiment.json"
    if rep["kind"] == "experiment" and path.is_file():   # which experiment, which field, which side: the value as JSON text, so the column has one type
        from wbc.axes import flatten
        e = json.loads(path.read_text())
        plan = {"experiment": e["experiment"], "field_changed": e["field_changed"], "field_value": json.dumps(flatten(meta).get(e["field_changed"]), sort_keys=True)}
    return {"run_id": run["run_id"], "task": run["task"], "score": run["counted"], "score_raw": run["score_ours"], "valid": run["valid"], "quarantined": run["quarantined"], "flags": run["flags"], "infra": run["infra"], **rep["system"],
            "system_sha256": run.get("system_sha256"), "harness_verified": run.get("harness_verified", "declared"),
            **{k: v for k, v in (meta.get("fingerprints") or {}).items() if k.endswith("sha256")},
            "kind": rep["kind"], "sample": int(run["run_id"].rsplit("__r", 1)[1]), "config_sha256": meta.get("config_sha256"), "prompt_sha256": meta.get("prompt_sha256"),
            "author": rep["author"], "submission": rep["submission_id"], "transcript_sha256": run["files"].get("transcript.jsonl"), "accepted_at": now, "path": f"{rel_root}/runs/{run['run_id']}", **axis_columns(meta), **plan}


def entry_taxonomy(metas: list[dict]) -> dict:
    """What the board shows of the runs of one entry: how many agents, and every value its runs have on each of the 13 axes."""
    from wbc.axes import axis_values
    axes: dict[str, set] = {}
    for m in metas:
        for a, values in axis_values(m).items():
            axes.setdefault(a, set()).update(values)
    return {"agents": sorted({m["n_agents"] for m in metas if m.get("n_agents")}), "axes": {a: sorted(v) for a, v in sorted(axes.items())}}


def experiment_sides(rows: list[dict]) -> dict | None:
    """One score per setting of an experiment, for the board: the mean over its tasks of the mean over the repeats. None if it is no experiment."""
    rows = [r for r in rows if r.get("experiment") and not r["infra"]]
    if not rows:
        return None
    sides = []
    for value in dict.fromkeys(r["field_value"] for r in rows):
        mine = [r for r in rows if r["field_value"] == value]
        tasks = [[r["score"] for r in mine if r["task"] == t] for t in sorted({r["task"] for r in mine})]
        text = common.clean_text(value.strip('"'), 60)
        sides.append({"value": text, "mean": sum(sum(t) / len(t) for t in tasks) / len(tasks), "runs": len(mine)})
    return {"name": rows[0]["experiment"], "field": rows[0]["field_changed"], "sides": sides[:20]}


def run_keys(author: str, system: str | None, run_id: str, log: str | None) -> list[tuple]:
    """what makes a run the same run: its transcript, or the same author, system, task, network seed and sample number"""
    task, _, rest = run_id.partition("__")
    return ([("log", log)] if log else []) + ([("run", author, system, task, rest.rpartition("__s")[2])] if system else [])


def already_in(rep: dict, rows: list[bytes]) -> str | None:
    """Why this submission cannot be accepted next to what is in the dataset (its own older rows do not count), or None."""
    own = f"submissions/{rep['author']}/{rep['submission_id']}/"
    old = [r for r in map(json.loads, rows) if not r["path"].startswith(own)]
    seen = {k: r["path"] for r in old for k in run_keys(r["author"], r.get("system_sha256"), r["run_id"], r.get("transcript_sha256"))}
    for run in rep["runs"]:
        for key in [] if run["infra"] else run_keys(rep["author"], run.get("system_sha256"), run["run_id"], run.get("log_sha256")):
            if key in seen:
                return (f"run {common.quoted(run['run_id'], 160)} is already in the dataset: {common.quoted(seen[key])}. New runs need new sample numbers. "
                        "To correct an accepted submission, open an issue on GitHub first; a maintainer then takes the old one out")
    return None


def approve(hub, pr: int, by: str, *, own_runs: bool, tmp_dir: Path, now: str | None = None, allow_fewer: bool = False) -> dict:
    now = now or common.utc_now()
    meta = _meta(hub, pr)
    if meta["status"] != "open":
        raise Refused(f"pull request {pr} is {meta['status']}")
    raw = hub.read(common.BOARD_REPO, f"reports/{pr}.json")
    if raw is None:
        raise Refused("no verifier report stored for this pull request")
    try:
        rep = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Refused("stored report is not valid JSON") from e
    errors = common.schema_errors(rep, "report.schema.json") + common.report_limits_errors(rep)
    if errors:
        raise Refused("stored report fails the strict schema")
    if rep["pr"] != pr or rep["sha"] != meta["sha"]:
        raise Refused("stored report is for another commit; wait for the new verification")
    if rep["verdict"] != "pass":
        raise Refused(f"stored report verdict is {rep['verdict']}, not pass")
    author = rep["author"]
    if by.lower() == author.lower() and not own_runs:
        raise Refused("the author cannot approve their own submission (--own-runs records that it was done)")
    board = common.read_board(hub)
    entry_id = f"{author}/{rep['submission_id']}"
    entry = next((e for e in board["entries"] if e["id"] == entry_id), None)
    if entry is not None and entry["status"] == "approved" and entry["pr"] == pr:   # only the closing failed last time
        hub.close_pr(common.INBOX, pr, clean_text(f"accepted by {entry['approved_by']} at {meta['sha'][:12]}", 200))
        return {"action": "closed", "id": entry_id, "pr": pr}
    if entry is None or entry["status"] != "pending" or entry["pr"] != pr:
        raise Refused("no pending board entry for this pull request")
    dl = tmp_dir / "download"
    try:
        hub.download_pr(common.INBOX, pr, meta["sha"], dl)
    except Exception as e:
        raise Refused(f"download refused: {clean_text(e, 160)}") from e
    sub = fetch._submission_dir(dl)
    if sub.parent.name != author or sub.name != rep["submission_id"]:
        raise Refused("downloaded submission folder differs from the report")
    for run in rep["runs"]:
        run_dir = sub / "runs" / run["run_id"]
        if not run_dir.is_dir():
            raise Refused(f"run {run['run_id']} is missing")
        if _tree_hashes(run_dir) != run["files"]:
            raise Refused(f"run {run['run_id']}: files differ from the verified report")
    rel_root = f"submissions/{author}/{rep['submission_id']}"
    files = {f"{rel_root}/{rel}": sub / rel for rel in _tree_hashes(sub)}
    tmp_dir.mkdir(parents=True, exist_ok=True)
    index = tmp_dir / "index.jsonl"  # the table of the dataset: one row per run

    def add_rows() -> list[dict]:
        rev = hub.head("runs")
        old = [line for line in (hub.read("runs", "index.jsonl", rev) or b"").splitlines() if line.strip()]
        rows = [line for line in old if not json.loads(line)["path"].startswith(rel_root + "/")]  # a second try replaces its own rows
        why = already_in(rep, rows)
        if why:
            raise Refused(why)
        new = [index_row(run, rep, sub, rel_root, now) for run in rep["runs"]]
        if len(rows) + len(new) < len(old) and not allow_fewer:
            raise Refused(f"the index would shrink from {len(old)} to {len(rows) + len(new)} rows; not written (--allow-fewer)")
        index.write_bytes(b"".join(line + b"\n" for line in rows) + b"".join(json.dumps(r, sort_keys=True).encode() + b"\n" for r in new))
        hub.commit("runs", {**files, "index.jsonl": index}, f"approve {entry_id} (pull request {pr})", parent=rev)
        return new

    new = common.retry_moved(add_rows)

    def mark() -> None:
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        entry = next((e for e in board["entries"] if e["id"] == entry_id), None)
        if entry is None or entry["status"] != "pending" or entry["pr"] != pr:
            raise Refused("the pending board entry changed during the approval; approve again")
        entry["status"] = "approved"
        entry["approved_at"] = now
        entry["approved_by"] = by
        entry["trace_path"] = rel_root
        entry |= entry_taxonomy([json.loads((sub / "runs" / r["run_id"] / "run.json").read_text()) for r in rep["runs"]])
        sides = experiment_sides(new)
        if sides:
            entry["experiment"] = sides
        note = f"approved {entry_id} by {by}" + (" (own runs)" if own_runs else "")
        common.add_change(board, note)
        common.write_board(hub, board, f"approved: {entry_id}", tmp_dir / "board", parent=rev, allow_fewer=allow_fewer)

    common.retry_moved(mark)
    hub.close_pr(common.INBOX, pr, clean_text(f"accepted by {by} at {meta['sha'][:12]}: runs are in the dataset, the entry is on the board", 200))
    return {"action": "approved", "id": entry_id, "pr": pr, "trace_path": rel_root, "own_runs": own_runs}


def reject(hub, pr: int, by: str, reason: str, *, tmp_dir: Path, now: str | None = None) -> dict:
    now = now or common.utc_now()
    reason = clean_text(reason, 200).strip()
    if not reason:
        raise Refused("a rejection needs a reason")
    is_open = any(p["num"] == pr and p["status"] == "open" for p in hub.list_prs(common.INBOX))
    def remove() -> list[str]:
        rev = hub.head(common.BOARD_REPO)
        board = common.read_board(hub, rev)
        gone = [e["id"] for e in board["entries"] if e["pr"] == pr and e["status"] == "pending"]
        if not gone and any(e["pr"] == pr and e["status"] == "approved" for e in board["entries"]):
            raise Refused(f"pull request {pr} is approved; run approve again to close it")
        if not is_open and not gone:
            raise Refused(f"pull request {pr} is not open and has no pending entry")
        board["entries"] = [e for e in board["entries"] if not (e["pr"] == pr and e["status"] == "pending")]
        common.add_change(board, f"rejected pull request {pr} by {by}: {reason}")
        common.write_board(hub, board, f"rejected: pull request {pr}", tmp_dir / "board", parent=rev)
        return gone

    gone = common.retry_moved(remove)
    if is_open:
        hub.comment(common.INBOX, pr, f"rejected by {by}: {reason}")
        hub.close_pr(common.INBOX, pr, reason)
    return {"action": "rejected", "pr": pr, "removed": gone}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--by", required=True)
    ap.add_argument("--own-runs", action="store_true")
    ap.add_argument("--reject", default=None, metavar="REASON")
    ap.add_argument("--allow-fewer", action="store_true", help="allow the index or the approved entries to get fewer")
    a = ap.parse_args(argv)
    if not common.user_ok(a.by):
        print(json.dumps({"status": "refused", "note": "--by is not a valid user name"}))
        return common.EXIT_REFUSED
    try:
        hub = common.make_hub(a.hub)
        with common.board_lock(), tempfile.TemporaryDirectory(prefix="wbc-approve-") as tmp:
            if a.reject is not None:
                result = reject(hub, a.pr, a.by, a.reject, tmp_dir=Path(tmp))
            else:
                result = approve(hub, a.pr, a.by, own_runs=a.own_runs, tmp_dir=Path(tmp), allow_fewer=a.allow_fewer)
    except Refused as e:
        print(json.dumps({"status": "refused", "note": str(e)}))
        return common.EXIT_REFUSED
    print(json.dumps({"status": "ok", **result}, sort_keys=True))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
