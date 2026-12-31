"""One submission through GitHub, started by watch.py on the maintainer's machine.

    HF_TOKEN=... python -m pipeline.gh_run --hub hf:OWNER --pr N --sha S --author U --repo OWNER/NAME --work DIR
fetch here (the token stays here) -> hand the files to GitHub as a release file -> the verify job checks them, without any
login -> take back only its report -> gray entry. The release file is removed at the end.
Exit 0: the contributor has an answer (ok, refused, incomplete). Exit 1: something of ours failed; the watcher tries again.
It stops itself after --deadline seconds, before the watcher would kill it, so that it can still clean up.
"""
import argparse
import json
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


DEADLINE = 2100  # seconds; the watcher kills after 2400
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
    return out


def gh(*args) -> str:
    r = subprocess.run(["gh", *args], text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def plain(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def run(hub, pr: int, sha: str, author: str, repo: str, work: Path, wait: int = 1800, step: int = 10) -> dict:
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
        if not job or job["status"] != "completed" or job["conclusion"] != "success":
            return {"status": "failed", "job": job}
        gh("run", "download", str(job["databaseId"]), *wf, "--name", "report", "--dir", str(work / "out"))
    finally:
        gh("release", "delete", tag, *wf, "--yes", "--cleanup-tag")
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
    ap.add_argument("--deadline", type=int, default=DEADLINE)
    a = ap.parse_args()
    signal.signal(signal.SIGALRM, _out_of_time)
    signal.alarm(a.deadline)
    try:
        out = run(common.make_hub(a.hub), a.pr, a.sha, a.author, a.repo, a.work)
    except Deadline:
        out = {"status": "failed", "note": f"not done after {a.deadline} seconds"}
    finally:
        signal.alarm(0)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["status"] in ("ok", "refused", "incomplete") else 1


if __name__ == "__main__":
    sys.exit(main())
