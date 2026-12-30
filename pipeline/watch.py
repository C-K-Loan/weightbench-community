"""Find new or changed open pull requests and call a local start command once per (number, sha).

    python -m pipeline.watch --hub hf:OWNER|local:DIR --state FILE --run "CMD {num} {sha}" [--once]
        [--interval 300] [--cycles N]

--run is split into argv without a shell; {num}, {sha} and {author} are replaced inside each argument. For GitHub the
command would be `gh workflow run verify.yml -f pr={num} -f sha={sha} -f author={author}`; this module never calls gh itself.
Limit: at most 3 open pull requests per author. The 4th and later (by number) are not started; the author is
commented once per pull request.
State: a JSON file {"started": {"<num>": "<sha>"}, "over_limit": ["<num>"]}, written atomically.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

from pipeline import common

MAX_OPEN_PER_AUTHOR = 3
MAX_CHECKS_PER_DAY = 12  # per author


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"started": {}, "over_limit": []}
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("started", {})
    state.setdefault("over_limit", [])
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def argv_for(template: list[str], num: int, sha: str, author: str = "") -> list[str]:
    put = {"num": str(num), "sha": sha, "author": author}
    return [re.sub(r"\{(num|sha|author)\}", lambda m: put[m[1]], tok) for tok in template]


def cycle(hub, state: dict, template: list[str], timeout: int = 120, save=lambda: None) -> list[dict]:
    """One pass over the open pull requests. Mutates state. Returns what was done (for logs and tests)."""
    actions: list[dict] = []
    opened = sorted((p for p in hub.list_prs(common.INBOX) if p["status"] == "open"), key=lambda p: p["num"])
    seen_per_author: dict[str, int] = {}
    for p in opened:
        num, sha, author = int(p["num"]), str(p["sha"]), str(p["author"])
        seen_per_author[author] = seen_per_author.get(author, 0) + 1
        if seen_per_author[author] > MAX_OPEN_PER_AUTHOR:
            if str(num) not in state["over_limit"]:
                state["over_limit"].append(str(num))
                save()
                hub.comment(common.INBOX, num, f"not checked: more than {MAX_OPEN_PER_AUTHOR} open pull requests "
                                               "from this author; close one first")
            actions.append({"action": "over_limit", "num": num})
            continue
        if state["started"].get(str(num)) == sha:
            continue
        day = [t for t in state.setdefault("checks", {}).get(author, []) if t > time.time() - 86400]
        if len(day) >= MAX_CHECKS_PER_DAY:
            if str(num) not in state.setdefault("told_to_wait", []):
                state["told_to_wait"].append(str(num))
                save()
                hub.comment(common.INBOX, num, f"in the queue: we run at most {MAX_CHECKS_PER_DAY} checks per author in 24 hours. "
                                               "This one starts by itself later, you do not have to do anything")
                actions.append({"action": "waits", "num": num, "why": "checks per day used up"})
            continue
        state["checks"][author] = day + [time.time()]
        argv = argv_for(template, num, sha, author)
        try:
            rc = subprocess.run(argv, shell=False, timeout=timeout, check=False).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            rc = f"{type(e).__name__}"
        key = f"{num}:{sha}"
        tries = state.setdefault("failed", {}).get(key, 0) + 1
        if rc == 0 or tries >= 3:                             # once per (num, sha); a failed start gets 3 tries
            state["started"][str(num)] = sha
            state["failed"].pop(key, None)
            if rc != 0:
                hub.comment(common.INBOX, num, "The check could not run, and this is not your fault. The maintainers have to look at it; pushing a new commit starts it again.")
        else:
            state["failed"][key] = tries
        save()
        actions.append({"action": "started", "num": num, "sha": sha, "rc": rc})
    return actions


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--run", required=True, help="start command, e.g. 'gh workflow run verify.yml -f pr={num}'")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds for one start command")
    ap.add_argument("--interval", type=int, default=300)
    ap.add_argument("--cycles", type=int, default=0, help="stop after N cycles (0 = forever)")
    a = ap.parse_args(argv)
    template = shlex.split(a.run)
    if not template:
        ap.error("--run is empty")
    hub = common.make_hub(a.hub)
    state_path = Path(a.state)
    cycles = 1 if a.once else a.cycles
    n = 0
    while True:
        state = load_state(state_path)
        try:
            actions = cycle(hub, state, template, a.timeout, lambda: save_state(state_path, state))
        except Exception as e:  # the hub is away for a moment: the watcher stays up and tries again
            if a.once:
                raise
            actions = [{"action": "error", "why": f"{type(e).__name__}: {str(e)[:200]}"}]
        save_state(state_path, state)
        for act in actions:
            print(json.dumps(act, sort_keys=True), flush=True)
        n += 1
        if cycles and n >= cycles:
            return common.EXIT_OK
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
