"""One submission through GitHub, started by watch.py on the maintainer's machine.

    HF_TOKEN=... python -m pipeline.gh_run --hub hf:OWNER --pr N --sha S --author U --repo OWNER/NAME --work DIR
fetch here (the token stays here) -> hand the files to GitHub as a release file -> the verify job checks them, without any
login -> take back only its report -> gray entry. The release file is removed at the end.
Exit 0: the contributor has an answer (ok, refused, incomplete). Exit 1: something of ours failed; the watcher tries again.
It stops itself after --deadline seconds, before the watcher would kill it, so that it can still clean up.
A job that the job's own time limit cut off during the check is answered and counts as one check; a job that did not
start, or failed otherwise, is ours and is tried again.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

from pipeline import common, fetch, prepublish


DEADLINE = 2100  # seconds, for a watcher that does not say how long it waits (it kills after 2400)
WAIT = 1800
JOB_MINUTES = 30  # timeout-minutes of .github/workflows/verify.yml
QUEUE_ALLOWANCE = 900
LONG_WAIT = JOB_MINUTES * 60 + QUEUE_ALLOWANCE
LONG_DEADLINE = LONG_WAIT + 600  # fetch, upload and the board
START_LIMIT = LONG_DEADLINE + 300  # what the watcher has to wait for the long times to apply
CHECK_STEP = "verify inside the sandbox"
LEFTOVER_AGE = 7200


class Deadline(BaseException):  # no "except Exception" on the way may swallow it
    pass


def _out_of_time(*_):
    raise Deadline()


def cleanup(repo: str, work: Path) -> list[str]:
    """Remove what cut off runs left: the files in our work folder and our intake releases, both only if older than 2 hours."""
    gone, old = [], time.time() - LEFTOVER_AGE
    for d in sorted(work.iterdir()) if work.is_dir() else []:
        m = re.fullmatch(r"pr-\d+-[0-9a-f]{12}-(\d+)", d.name)
        if m and int(m[1]) < old and not d.is_symlink() and d.is_dir() and ((d / "in").exists() or (d / "submission.tar.gz").exists()):
            shutil.rmtree(d / "in", ignore_errors=True)
            (d / "submission.tar.gz").unlink(missing_ok=True)
            gone.append(d.name)
    for r in json.loads(gh("release", "list", "--repo", repo, "--limit", "100", "--json", "tagName,publishedAt")):
        tag, at = r["tagName"], r.get("publishedAt")  # createdAt is the date of the commit, not of the release
        if re.fullmatch(r"intake-\d+-[0-9a-f]{12}", tag) and at and datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() < old:
            gh("release", "delete", tag, "--repo", repo, "--yes", "--cleanup-tag")
            gone.append(tag)
    return gone


def answer(hub, pr: int, sha: str, author: str, status: str, note: str, work: Path, **more) -> dict:
    """Refused or incomplete: tell the contributor why, once per commit. If that is not possible the run has failed."""
    out = {"status": status, "note": note, **more}
    try:
        prepublish.open_pr_at(hub, pr, sha, author)
    except common.Refused:
        return out  # closed or a newer commit: nobody waits for an answer about this one
    text = f"{status} at {sha[:12]}: {common.quoted(note)}"
    if status == "incomplete":
        text += "\n\nPush what is missing; the new commit is checked by itself."
    if prepublish.tell_once(hub, pr, sha, text, work / "told", "told") == "failed":
        out["status"] = "failed"
    try:
        prepublish.drop_pending(hub, pr, work / "board")  # the scores of an earlier commit no longer stand
    except Exception as e:
        print(f"pull request {pr}: the pending entry was not removed: {type(e).__name__}", file=sys.stderr)
        out["status"] = "failed"
    return out


def over_time(repo: str, job_id) -> bool:
    """Did the job's own time limit cut off the check itself?"""
    for j in json.loads(gh("run", "view", str(job_id), "--repo", repo, "--json", "jobs")).get("jobs", []):
        if not (j.get("startedAt") and j.get("completedAt")):
            continue
        took = datetime.fromisoformat(j["completedAt"].replace("Z", "+00:00")) - datetime.fromisoformat(j["startedAt"].replace("Z", "+00:00"))
        if took.total_seconds() >= JOB_MINUTES * 60 - 30 and any(
                s.get("name", "").startswith(CHECK_STEP) and s.get("conclusion") in ("cancelled", "timed_out") for s in j.get("steps", [])):
            return True
    return False


def clean(e: Exception) -> str:
    return common.clean_text(f"{type(e).__name__}: {e}", 300)


def gh(*args) -> str:
    r = subprocess.run(["gh", *args], text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def plain(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def run(hub, pr: int, sha: str, author: str, repo: str, work: Path, wait: int = WAIT, step: int = 10) -> dict:
    work = work / f"pr-{pr}-{sha[:12]}-{int(time.time())}"
    work.mkdir(parents=True, exist_ok=False)
    try:
        return _run(hub, pr, sha, author, repo, work, wait, step)
    finally:  # only the report stays; half a gigabyte per try would fill the disk
        shutil.rmtree(work / "in", ignore_errors=True)
        (work / "submission.tar.gz").unlink(missing_ok=True)


def _run(hub, pr: int, sha: str, author: str, repo: str, work: Path, wait: int, step: int) -> dict:
    try:
        fetch.fetch(hub, pr, sha, work / "in")
    except fetch.Incomplete as e:
        return answer(hub, pr, sha, author, "incomplete", str(e), work)
    except common.Refused as e:
        return answer(hub, pr, sha, author, "refused", str(e), work)
    pack = work / "submission.tar.gz"
    with tarfile.open(pack, "w:gz") as t:
        t.add(work / "in", arcname=".", filter=plain)
    tag, title, wf = f"intake-{pr}-{sha[:12]}", f"verify pr {pr} {sha}", ("--repo", repo)
    before = {r["databaseId"] for r in json.loads(gh("run", "list", *wf, "--workflow", "verify.yml", "--limit", "50", "--json", "databaseId"))}
    subprocess.run(["gh", "release", "delete", tag, *wf, "--yes", "--cleanup-tag"], capture_output=True)  # left over from a try that was cut off
    gh("release", "create", tag, str(pack), *wf, "--prerelease", "--title", tag, "--notes", "one submission on its way to the check; removed afterwards")
    try:
        gh("workflow", "run", "verify.yml", *wf, "-f", f"pr={pr}", "-f", f"sha={sha}", "-f", f"author={author}")
        end, job = time.time() + wait, None
        while time.time() < end:
            rows = json.loads(gh("run", "list", *wf, "--workflow", "verify.yml", "--limit", "20", "--json", "databaseId,displayTitle,status,conclusion,url"))
            job = next((r for r in rows if r["displayTitle"] == title and r["databaseId"] not in before), None)
            if job and job["status"] == "completed":
                break
            time.sleep(step)
        if not job or job["status"] != "completed":
            return {"status": "failed", "job": job}
        if job["conclusion"] != "success":
            if job["conclusion"] in ("cancelled", "timed_out", "failure") and over_time(repo, job["databaseId"]):
                return answer(hub, pr, sha, author, "refused", f"the check ran into its time limit of {JOB_MINUTES} minutes. "
                              "Make the submission smaller or faster to check, and push a new commit", work, job=job["url"])
            return {"status": "failed", "job": job}
        gh("run", "download", str(job["databaseId"]), *wf, "--name", "report", "--dir", str(work / "out"))
    finally:
        try:
            gh("release", "delete", tag, *wf, "--yes", "--cleanup-tag")
        except Exception as e:  # a result we have is not thrown away; the watcher removes the leftover later
            print(f"release {tag} not removed: {clean(e)}", file=sys.stderr)
    rep = common.read_json_file(work / "out" / "report.json", limit=2 * 1024 * 1024)
    if (rep.get("pr"), rep.get("sha"), rep.get("author")) != (pr, sha, author):
        return {"status": "failed", "note": "the report is for another submission", "job": job["url"]}
    try:
        return {"status": "ok", "job": job["url"], **prepublish.prepublish(hub, work / "out" / "report.json", work / "board")}
    except common.StoredBroken:  # ours: exit 1, tried again
        raise
    except common.Refused as e:  # for example a newer commit came in during the check: the watcher starts that one next
        return answer(hub, pr, sha, author, "refused", str(e), work, job=job["url"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True); ap.add_argument("--pr", type=int, required=True); ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True); ap.add_argument("--repo", required=True); ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--deadline", type=int)
    a = ap.parse_args()
    long = int(os.environ.get("WBC_START_LIMIT") or 0) >= START_LIMIT
    signal.signal(signal.SIGALRM, _out_of_time)
    deadline = a.deadline or (LONG_DEADLINE if long else DEADLINE)
    signal.alarm(deadline)
    try:
        out = run(common.make_hub(a.hub), a.pr, a.sha, a.author, a.repo, a.work, wait=LONG_WAIT if long else WAIT)
    except Deadline:
        out = {"status": "failed", "note": f"not done after {deadline} seconds"}
    finally:
        signal.alarm(0)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["status"] in ("ok", "refused", "incomplete") else 1


if __name__ == "__main__":
    sys.exit(main())
