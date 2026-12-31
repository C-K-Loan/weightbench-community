"""One-time repair of what pull requests 3 and 5 wrote before today's rules. Dry run unless --write.

    python -m pipeline.backfill_old_rows --hub hf:OWNER|local:DIR [--write]

Their index rows lack quarantined, flags, valid and score_raw: taken from the stored report (results:reports/<pr>.json),
if it is about the same result.json that the dataset holds; else from
that result.json, which only knows quarantined and flags. A value found nowhere stays missing.
Their board entries show a 95% interval although every task ran once: lo and hi become null, as for new entries.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from pipeline import common

PRS = (3, 5)
FIELDS = ("quarantined", "flags", "valid", "score_raw")


def found_values(hub, row: dict, reports: dict) -> tuple[dict, str]:
    """The missing fields of one index row and where they come from."""
    raw = hub.read("runs", f"{row['path']}/result.json")
    for pr, rep in reports.items():
        if row["path"].startswith(f"submissions/{rep['author']}/{rep['submission_id']}/"):
            run = next((r for r in rep["runs"] if r["run_id"] == row["run_id"]), None)
            same = raw is not None and run is not None and run["files"].get("result.json") == hashlib.sha256(raw).hexdigest()
            if not same or run["counted"] != row["score"]:
                break  # the report is about something else than this row: not used
            all_ = {"quarantined": run["quarantined"], "flags": run["flags"], "valid": run["valid"], "score_raw": run["score_ours"]}
            return all_, f"reports/{pr}.json"
    if raw is None:
        return {}, "nowhere"
    result = json.loads(raw)
    out = {}
    if isinstance(result.get("quarantined"), bool):
        out["quarantined"] = result["quarantined"]
    if isinstance(result.get("audit_flags"), list):
        out["flags"] = [common.clean_text(f, 40) for f in result["audit_flags"] if isinstance(f, str)][:20]
    return out, "result.json"


def backfill(hub, write: bool, tmp_dir: Path) -> list[str]:
    """Returns the lines to show. Writes only with write=True."""
    lines: list[str] = []
    reports = {}
    for pr in PRS:
        raw = hub.read(common.BOARD_REPO, f"reports/{pr}.json")
        if raw is None:
            lines.append(f"pull request {pr}: no stored report")
        else:
            reports[pr] = json.loads(raw)

    def index() -> list[str]:
        out = []
        rev = hub.head("runs")
        rows = [x for x in (hub.read("runs", "index.jsonl", rev) or b"").splitlines() if x.strip()]
        ours = tuple(f"submissions/{r['author']}/{r['submission_id']}/" for r in reports.values())
        changed = 0
        for n, line in enumerate(rows):
            row = json.loads(line)
            missing = [k for k in FIELDS if k not in row]
            if not missing or not row["path"].startswith(ours):
                continue
            values, source = found_values(hub, row, reports)
            add = {k: values[k] for k in missing if k in values}
            left = [k for k in missing if k not in values]
            out.append(f"index {row['path']}: add {json.dumps(add, sort_keys=True)} from {source}"
                       + (f"; stays missing: {', '.join(left)}" if left else ""))
            if add:
                rows[n] = json.dumps({**row, **add}, sort_keys=True).encode()
                changed += 1
        out.append(f"index: {changed} of {len(rows)} rows change")
        if write and changed:
            local = tmp_dir / "index.jsonl"
            local.write_bytes(b"".join(x + b"\n" for x in rows))
            hub.commit("runs", {"index.jsonl": local}, "backfill: fields of the rows of pull requests 3 and 5", parent=rev)
        return out

    def board() -> list[str]:
        out = []
        rev = hub.head(common.BOARD_REPO)
        data = common.read_board(hub, rev)
        hit = [e for e in data["entries"] if e["pr"] in PRS and e["repeats"] < 2 and (e["lo"] is not None or e["hi"] is not None)]
        for e in hit:
            out.append(f"board {e['id']} (pull request {e['pr']}, repeats {e['repeats']}): lo {e['lo']} -> null, hi {e['hi']} -> null")
            e["lo"] = e["hi"] = None
        out.append(f"board: {len(hit)} entries change")
        if write and hit:
            common.add_change(data, "no interval for entries with one run per task (pull requests " + ", ".join(str(e["pr"]) for e in hit) + ")")
            common.write_board(hub, data, "backfill: no interval at one repeat", tmp_dir / "board", parent=rev)
        return out

    tmp_dir.mkdir(parents=True, exist_ok=True)
    lines += common.retry_moved(index)
    with common.board_lock():
        lines += common.retry_moved(board)
    lines.append("written" if write else "dry run: nothing written (--write to write)")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="wbc-backfill-") as tmp:
        print("\n".join(backfill(common.make_hub(a.hub), a.write, Path(tmp))))
    return common.EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
