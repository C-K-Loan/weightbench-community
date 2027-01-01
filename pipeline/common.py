"""Shared helpers for package B: paths, limits, hashing, text limits, schema access.

Nothing here executes contributor data. Contributor strings that reach a report or a comment go through
`clean_text`, which keeps printable ASCII only and cuts the length.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = REPO_ROOT / "schemas"
VERIFIER_VERSION = "pipeline-0.1"

MAX_FILES = 2000
MAX_TREE_BYTES = 500_000_000          # contract 1: 500 MB in all (decimal, as in wbc)
MAX_FILE_BYTES = 25_000_000          # contract 1: 25 MB a file
MAX_JSON_BYTES = 8 * 1024 * 1024
ALLOWED_SUFFIXES = (".json", ".jsonl", ".md", ".npz")

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_INCOMPLETE = 3

_SAFE_TEXT = re.compile(r"[^ -~]")
_RUN_ID = re.compile(r"^[A-Za-z0-9._:+-]{1,160}$")
_HF_USER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SUB_ID = re.compile(r"^[0-9]{8}-[a-z0-9-]{3,40}$")


class Refused(Exception):
    """The submission (or a request) is refused: exit code 2."""


class Incomplete(Exception):
    """Not every run listed in submission.json is in the pull request yet: exit code 3."""


def clean_text(value: object, limit: int = 300) -> str:
    """Printable ASCII only, cut to ``limit`` characters. Used for every contributor-controlled string we show."""
    text = _SAFE_TEXT.sub("?", str(value))
    return text[:limit]


def run_id_ok(value: object) -> bool:
    return isinstance(value, str) and bool(_RUN_ID.match(value)) and value not in (".", "..")


def user_ok(value: object) -> bool:
    return isinstance(value, str) and bool(_HF_USER.match(value))


def submission_id_ok(value: object) -> bool:
    return isinstance(value, str) and bool(_SUB_ID.match(value))


def quoted(value: object, limit: int = 300) -> str:
    """Contributor text in a comment of ours: in a code span nothing is a link, an image or a mention."""
    return "`" + (clean_text(value, limit).replace("`", "") or "?") + "`"


class StoredBroken(Refused):
    """What we stored ourselves cannot be used. Our fault, not the contributor's."""


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json_file(path: Path, limit: int = MAX_JSON_BYTES) -> object:
    """Read a small JSON file, refusing big or non-regular files. Raises Refused."""
    if path.is_symlink() or not path.is_file():
        raise Refused(f"not a regular file: {path.name}")
    if path.stat().st_size > limit:
        raise Refused(f"file too large: {path.name}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        raise Refused(f"not valid JSON: {path.name}: {type(e).__name__}") from e


def load_schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def schema_errors(obj: object, schema_name: str) -> list[str]:
    """Errors of ``obj`` against schemas/<schema_name>, using the validator of package A (wbc.schema)."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from wbc.schema import validate
    return list(validate(obj, load_schema(schema_name)))


def make_hub(spec: str):
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from wbc.hub import make_hub as _make
    return _make(spec)


def report_limits_errors(rep: dict) -> list[str]:
    """The bounds the strict report schema cannot express with wbc.schema: numbers, list sizes, file names."""
    try:
        return _report_limits(rep)
    except (AttributeError, TypeError, KeyError, ValueError, OverflowError):
        return ["the report has the wrong shape"]


def _report_limits(rep: dict) -> list[str]:
    errs: list[str] = []
    if not (isinstance(rep.get("pr"), int) and 1 <= rep["pr"] <= 1_000_000):
        errs.append("pr out of range")
    for key in ("n_runs", "n_tasks", "repeats_min", "flagged", "infra"):
        value = rep.get("summary", {}).get(key)
        if not (isinstance(value, int) and 0 <= value <= 100_000):
            errs.append(f"summary.{key} out of range")
    for key in ("mean", "lo", "hi"):
        value = rep.get("summary", {}).get(key)
        if value is not None and not (isinstance(value, (int, float)) and 0 <= value <= 1):
            errs.append(f"summary.{key} not in [0, 1]")
    if len(rep.get("checks", [])) > 1000 or len(rep.get("runs", [])) > 2000:
        errs.append("too many checks or runs")
    for run in rep.get("runs", []):
        for key in ("score_claimed", "wall_s"):
            value = run.get(key)
            if isinstance(value, float) and not math.isfinite(value):
                errs.append(f"run {clean_text(run.get('run_id'), 40)}: {key} is not a finite number")
        for key in ("score_ours",):
            value = run.get(key)
            if value is not None and not (isinstance(value, (int, float)) and 0 <= value <= 1):
                errs.append(f"run {clean_text(run.get('run_id'), 40)}: score_ours not in [0, 1]")
        if not (isinstance(run.get("counted"), (int, float)) and 0 <= run["counted"] <= 1):
            errs.append(f"run {clean_text(run.get('run_id'), 40)}: counted not in [0, 1]")
        if len(run.get("flags", [])) > 20 or len(run.get("files", {})) > 300:
            errs.append(f"run {clean_text(run.get('run_id'), 40)}: too many flags or files")
        for path in run.get("files", {}):
            if not _FILE_PATH.match(path) or ".." in path.split("/"):
                errs.append(f"run {clean_text(run.get('run_id'), 40)}: file name not allowed")
                break
    return errs


def board_limits_errors(board: dict) -> list[str]:
    errs: list[str] = []
    if len(board.get("entries", [])) > 5000 or len(board.get("changes", [])) > 5000:
        errs.append("too many entries or changes")
    for e in board.get("entries", []):
        for key in ("n_runs", "n_tasks", "repeats", "flagged", "infra", "pr") + (("unfinished",) if "unfinished" in e else ()):
            if not (isinstance(e.get(key), int) and 0 <= e[key] <= 1_000_000):
                errs.append(f"entry {clean_text(e.get('id'), 60)}: {key} out of range")
        for key in ("mean", "lo", "hi"):
            value = e.get(key)
            if value is not None and not (isinstance(value, (int, float)) and 0 <= value <= 1):
                errs.append(f"entry {clean_text(e.get('id'), 60)}: {key} not in [0, 1]")
        for task, value in e.get("per_task", {}).items():
            if not (_TASK_ID.match(task) and isinstance(value, (int, float)) and 0 <= value <= 1):
                errs.append(f"entry {clean_text(e.get('id'), 60)}: per_task entry not allowed")
                break
        sides = (e.get("experiment") or {}).get("sides", [])
        if len(sides) > 20 or any(not 0 <= s["mean"] <= 1 or not 0 < s["runs"] <= 1_000_000 for s in sides):
            errs.append(f"entry {clean_text(e.get('id'), 60)}: experiment out of range")
    return errs


_FILE_PATH = re.compile(r"^[A-Za-z0-9._-]{1,80}(/[A-Za-z0-9._-]{1,80}){0,3}$")
_TASK_ID = re.compile(r"^TR0[1-5]-[A-Z0-9]{2,12}-[0-9]{3}$")


BOARD_REPO = "results"          # results:board.json and results:reports/<pr>.json
PUBLIC_BOARD_REPO = "board"     # board:data/board.json, what the page reads
INBOX = "inbox"


@contextlib.contextmanager
def board_lock():
    """One writer of the board at a time on this machine: reading, changing and writing it belong together."""
    path = Path(os.environ.get("WBC_BOARD_LOCK") or Path.home() / ".cache" / "wbc-board.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def retry_moved(step, tries: int = 5):
    """step() reads, changes and writes with parent=<the revision it read>. A write that came in between refuses it: again."""
    from wbc.hub import Moved
    for n in range(tries):
        try:
            return step()
        except Moved:
            if n == tries - 1:
                raise
            time.sleep(n)


def read_board(hub, revision: str | None = None) -> dict:
    """The board as stored in results:board.json, validated. A missing file is an empty board."""
    raw = hub.read(BOARD_REPO, "board.json", revision)
    if raw is None:
        return {"schema": "wbc-board/0.1", "updated": utc_now(), "test_data": False, "entries": [], "changes": []}
    try:
        board = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise StoredBroken("stored board.json is not valid JSON") from e
    errors = schema_errors(board, "board.schema.json") + board_limits_errors(board)
    if errors:
        raise StoredBroken("stored board.json fails its schema: " + clean_text(errors[0], 200))
    return board


def write_board(hub, board: dict, message: str, tmp_dir: Path, *, parent: str, extra: dict | None = None,
                allow_fewer: bool = False) -> None:
    """Write the board to results:board.json (with the files in extra, one commit) and then board:data/board.json. Validated
    first. parent is the revision of results the board was read at. Approved entries never get fewer unless allow_fewer."""
    errors = schema_errors(board, "board.schema.json") + board_limits_errors(board)
    if errors:
        raise Refused("board would fail its schema: " + clean_text(errors[0], 200))
    def approved(b: dict) -> int:
        return sum(e["status"] == "approved" for e in b["entries"])

    if not allow_fewer and approved(board) < approved(read_board(hub, parent)):
        raise Refused("the new board has fewer approved entries than the stored one; not written")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    local = tmp_dir / "board.json"
    local.write_text(json.dumps(board, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    hub.commit(BOARD_REPO, {"board.json": local, **(extra or {})}, message, parent=parent)
    publish_board(hub, message, tmp_dir)


def publish_board(hub, message: str, tmp_dir: Path) -> None:
    """Copy the newest results:board.json to the page. An older board never lands on top of a newer one."""
    from wbc.hub import HubError, Moved

    def step():
        page = hub.head(PUBLIC_BOARD_REPO)  # before reading: whoever writes the page after this makes our write fail
        raw = hub.read(BOARD_REPO, "board.json")
        if raw is None:
            raise HubError("the stored board could not be read; the page was not updated")
        local = tmp_dir / "public.json"
        local.write_bytes(raw)
        hub.commit(PUBLIC_BOARD_REPO, {"data/board.json": local}, message, parent=page)

    try:
        retry_moved(step)
    except Moved as e:  # not Moved for the caller: the change itself is stored, doing it again would be wrong
        raise HubError("the board is stored but the page was not updated; the next write does it") from e


def add_change(board: dict, text: str) -> None:
    board["changes"].append({"date": utc_now()[:10], "text": clean_text(text, 200)})
    board["updated"] = utc_now()
    board["changes"] = board["changes"][-500:]
    board["test_data"] = any(e["fake"] for e in board["entries"])  # only a local rehearsal has any
