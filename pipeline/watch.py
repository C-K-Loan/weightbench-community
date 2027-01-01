"""Find new or changed open pull requests and call a local start command once per (number, sha).

    python -m pipeline.watch --hub hf:OWNER|local:DIR --state FILE --run "CMD {num} {sha}" [--once]
        [--interval 300] [--cycles N]

--run is split into argv without a shell; {num}, {sha} and {author} are replaced inside each argument. For GitHub the
command would be `gh workflow run verify.yml -f pr={num} -f sha={sha} -f author={author}`; this module never calls gh itself.
Limit: at most 3 open pull requests per author. The 4th and later (by number) are not started; the author is
commented once per pull request.
Turns: the author served longest ago goes next, with their oldest pull request. The list is read again after every check.
A start that fails is our fault (GitHub, pip, the benchmark repo, the hub): it does not count as one of the author's checks,
and it is tried again after growing pauses for 24 hours.
State: a JSON file {"started": {"<num>": "<sha>"}, "over_limit": ["<num>"], ...}, written atomically. A file that cannot be
read is kept as <name>.broken-<time>. When it is broken or missing, it is built again from what the hub shows.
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

from pipeline import common, gh_run

MAX_OPEN_PER_AUTHOR = 3
MAX_CHECKS_PER_DAY = 12  # per author
MAINTAINER, MAINTAINER_CHECKS_PER_DAY = "CKL", 40  # our own tests do not wait
RETRY_FIRST, RETRY_MAX, RETRY_FOR = 60, 3600, 86400  # seconds: first pause (doubles), longest pause, then we give up
TELL_AFTER = 3  # failures of ours before the contributor is told
LEFTOVER_EVERY = 10  # cycles between two clean-ups of intake releases


def rebuild_state(hub) -> dict:
    """Which open pull requests are done at their commit: a stored report or answer for it, or a comment of ours that
    names it. When in doubt it is checked again. Fails when the hub cannot be reached: then nothing is started."""
    state = {"started": {}, "over_limit": [], "told_to_wait": []}
    for p in hub.list_prs(common.INBOX):
        if p["status"] != "open":
            continue
        num, sha = int(p["num"]), str(p["sha"])
        said = hub.comments(common.INBOX, num)
        report = hub.read(common.BOARD_REPO, f"reports/{num}.json")
        marks = [hub.read(common.BOARD_REPO, f"reports/{num}.{m}") or b"" for m in ("commented", "told")]
        try:
            reported = json.loads(report)["sha"] == sha if report else False
        except (ValueError, KeyError, TypeError):
            reported = False
        if reported or sha.encode() in [m.strip() for m in marks] or any(sha[:12] in t for t in said):
            state["started"][str(num)] = sha
        if any(t.startswith("not checked: more than") for t in said):
            state["over_limit"].append(str(num))
        if any(t.startswith("in the queue:") for t in said):
            state["told_to_wait"].append(str(num))
    return state


def load_state(path: Path, hub=None) -> dict:
    state = None
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("not an object")
        except ValueError:
            state = None
            os.replace(path, path.with_name(f"{path.name}.broken-{int(time.time())}"))
    if state is None:  # missing or broken: what is done already is read from the hub
        state = rebuild_state(hub) if hub is not None else {}
    state.setdefault("started", {})
    state.setdefault("over_limit", [])
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(state, indent=1, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def argv_for(template: list[str], num: int, sha: str, author: str = "") -> list[str]:
    put = {"num": str(num), "sha": sha, "author": author}
    return [re.sub(r"\{(num|sha|author)\}", lambda m: put[m[1]], tok) for tok in template]


def cycle(hub, state: dict, template: list[str], timeout: int = 120, save=lambda: None) -> list[dict]:
    """Start every check that is due, authors in turn. Mutates state. Returns what was done (for logs and tests)."""
    actions: list[dict] = []
    tried: set[tuple] = set()
    over: set[int] = set()
    failed = state.setdefault("failed", {})
    served = state.setdefault("served", {})

    def say(num: int, text: str) -> None:  # a comment that fails never stops the cycle
        try:
            hub.comment(common.INBOX, num, text)
        except Exception as e:
            actions.append({"action": "error", "why": f"comment on {num}: {type(e).__name__}"})

    while True:
        try:
            opened = sorted((p for p in hub.list_prs(common.INBOX) if p["status"] == "open"), key=lambda p: p["num"])
        except Exception as e:
            if not tried:
                raise
            return actions + [{"action": "error", "why": f"{type(e).__name__}: {str(e)[:200]}"}]
        seen_per_author: dict[str, int] = {}
        queue = []
        for p in opened:
            num, sha, author = int(p["num"]), str(p["sha"]), str(p["author"])
            if not common.user_ok(author):  # it goes into the start command
                if not any(a.get("num") == num for a in actions):
                    actions.append({"action": "skipped", "num": num, "why": "author name not allowed"})
                continue
            seen_per_author[author] = seen_per_author.get(author, 0) + 1
            if seen_per_author[author] > MAX_OPEN_PER_AUTHOR:
                if num not in over:
                    over.add(num)
                    if str(num) not in state["over_limit"]:
                        state["over_limit"].append(str(num))
                        save()
                        say(num, f"not checked: more than {MAX_OPEN_PER_AUTHOR} open pull requests from this author; close one first")
                    actions.append({"action": "over_limit", "num": num})
                continue
            if state["started"].get(str(num)) == sha or (num, sha) in tried:
                continue
            wait = failed.get(f"{num}:{sha}")
            if isinstance(wait, dict) and wait["next"] > time.time():
                continue
            queue.append((served.get(author, 0), num, sha, author))
        if not queue:
            return actions
        _, num, sha, author = min(queue)
        tried.add((num, sha))
        limit = MAINTAINER_CHECKS_PER_DAY if author == MAINTAINER else MAX_CHECKS_PER_DAY
        day = [t for t in state.setdefault("checks", {}).get(author, []) if t > time.time() - 86400]
        if len(day) >= limit:
            if str(num) not in state.setdefault("told_to_wait", []):
                state["told_to_wait"].append(str(num))
                save()
                say(num, f"in the queue: we run at most {limit} checks per author in 24 hours. "
                         "This one starts by itself later, you do not have to do anything")
                actions.append({"action": "waits", "num": num, "why": "checks per day used up"})
            continue
        start = time.time()
        last = served.get(author)
        state["checks"][author] = day + [start]
        served[author] = start
        try:
            save()  # before the start: when the state cannot be written, nothing is started
        except BaseException:  # and then the author has not used a check or a turn
            state["checks"][author] = day
            served.pop(author) if last is None else served.update({author: last})
            raise
        argv = argv_for(template, num, sha, author)
        try:
            rc = subprocess.run(argv, shell=False, timeout=timeout, check=False,
                                env={**os.environ, "WBC_START_LIMIT": str(timeout)}).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            rc = f"{type(e).__name__}"
        key = f"{num}:{sha}"
        if rc == 0:
            state["started"][str(num)] = sha
            failed.pop(key, None)
        else:
            state["checks"][author] = day  # our failure is not one of the author's checks
            was = failed.get(key)
            was = was if isinstance(was, dict) else {"tries": was or 0, "first": start}
            tries = was["tries"] + 1
            failed[key] = {"tries": tries, "first": was["first"],
                           "next": time.time() + min(RETRY_FIRST * 2 ** min(tries - 1, 20), RETRY_MAX)}
            if tries == TELL_AFTER:  # once; the next tries say nothing
                save()
                say(num, "The check could not run yet. This is a problem on our side, not yours. "
                         "We try again by ourselves for 24 hours, you do not have to do anything.")
            if time.time() - was["first"] >= RETRY_FOR:
                state["started"][str(num)] = sha  # the state first: a comment that fails never starts it again
                failed.pop(key)
                save()
                say(num, f"The check could not run at {sha[:12]}, and this is not your fault. The maintainers "
                         "have to look at it; pushing a new commit starts it again.")
        save()
        actions.append({"action": "started", "num": num, "sha": sha, "rc": rc})


def remove_leftovers(template: list[str]) -> None:
    """What a gh_run that was killed left behind, taken from the --repo and --work of the start command."""
    if "pipeline.gh_run" not in template:
        return
    opt = dict(zip(template, template[1:]))
    if "--repo" in opt and "--work" in opt:
        for name in gh_run.cleanup(opt["--repo"], Path(opt["--work"])):
            print(json.dumps({"action": "removed", "leftover": name}), flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--run", required=True, help="start command, e.g. 'gh workflow run verify.yml -f pr={num}'")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds for one start command; for gh_run at least what it needs")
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
    if "pipeline.gh_run" in template:
        a.timeout = max(a.timeout, gh_run.START_LIMIT)
    state = None
    while True:
        if n % LEFTOVER_EVERY == 0:
            try:
                remove_leftovers(template)
            except Exception as e:  # tidying up never stops the watcher
                print(json.dumps({"action": "error", "why": f"leftovers: {type(e).__name__}: {str(e)[:200]}"}), flush=True)
        actions = []
        try:
            if state is None:  # read again every time, so a change by hand counts
                state = load_state(state_path, hub)
            actions = cycle(hub, state, template, a.timeout, lambda: save_state(state_path, state))
            save_state(state_path, state)
            state = None
        except Exception as e:  # the hub is away, the disk is full: the watcher stays up and tries again
            if a.once:
                raise
            actions.append({"action": "error", "why": f"{type(e).__name__}: {str(e)[:200]}"})
            try:
                if state is not None:
                    save_state(state_path, state)
                    state = None
            except OSError:
                pass  # kept in memory until it can be written, so no check is repeated
        try:
            for act in actions:
                print(json.dumps(act, sort_keys=True), flush=True)
        except OSError:
            pass
        n += 1
        if cycles and n >= cycles:
            return common.EXIT_OK
        time.sleep(a.interval)


if __name__ == "__main__":
    raise SystemExit(main())
