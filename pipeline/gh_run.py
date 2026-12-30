"""One submission through GitHub, started by watch.py on the maintainer's machine.

    HF_TOKEN=... python -m pipeline.gh_run --hub hf:OWNER --pr N --sha S --author U --repo OWNER/NAME --work DIR
fetch here (the token stays here) -> hand the files to GitHub as a private release file -> the verify job checks them, with no
secret -> take back only its report -> gray entry. The release file is removed at the end.
"""
import argparse
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from pipeline import common, fetch, prepublish


def gh(*args) -> str:
    r = subprocess.run(["gh", *args], text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def plain(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def crypt(src: Path, dst: Path, key: Path, *flag) -> Path:
    subprocess.run(["openssl", "enc", *flag, "-aes-256-cbc", "-pbkdf2", "-pass", f"file:{key}", "-in", str(src), "-out", str(dst)], check=True)
    return dst


def run(hub, pr: int, sha: str, author: str, repo: str, work: Path, wait: int = 1800, step: int = 10, seal: Path | None = None) -> dict:
    work = work / f"pr-{pr}-{sha[:12]}-{int(time.time())}"
    work.mkdir(parents=True, exist_ok=False)
    try:
        fetch.fetch(hub, pr, sha, work / "in")
    except fetch.Incomplete as e:
        return {"status": "incomplete", "note": str(e)}
    except common.Refused as e:
        hub.comment(common.INBOX, pr, common.clean_text(f"refused before the check: {e}", 300))
        return {"status": "refused", "note": str(e)}
    pack = work / "submission.tar.gz"
    with tarfile.open(pack, "w:gz") as t:
        t.add(work / "in", arcname="in" if seal else ".", filter=plain)
        if seal:
            (work / "author").write_text(author)
            t.add(work / "author", arcname="author", filter=plain)
    if seal:  # a public repo: nothing readable goes there (ci-public/)
        pack = crypt(pack, work / "submission.enc", seal)
    tag, title, wf = f"intake-{pr}-{sha[:12]}", f"verify pr {pr} {sha}", ("--repo", repo)
    before = {r["databaseId"] for r in json.loads(gh("run", "list", *wf, "--workflow", "verify.yml", "--limit", "50", "--json", "databaseId"))}
    gh("release", "create", tag, str(pack), *wf, "--prerelease", "--title", tag, "--notes", "one submission on its way to the check; removed afterwards")
    try:
        gh("workflow", "run", "verify.yml", *wf, "-f", f"pr={pr}", "-f", f"sha={sha}", *([] if seal else ["-f", f"author={author}"]))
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
    if seal:
        crypt(work / "out" / "report.enc", work / "out" / "report.json", seal, "-d")
    rep = common.read_json_file(work / "out" / "report.json", limit=2 * 1024 * 1024)
    if (rep.get("pr"), rep.get("sha"), rep.get("author")) != (pr, sha, author):
        return {"status": "refused", "note": "the report is for another submission", "job": job["url"]}
    return {"status": "ok", "job": job["url"], **prepublish.prepublish(hub, work / "out" / "report.json", work / "board")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--hub", required=True); ap.add_argument("--pr", type=int, required=True); ap.add_argument("--sha", required=True)
    ap.add_argument("--author", required=True); ap.add_argument("--repo", required=True); ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--seal", type=Path, help="key file: the GitHub repo is public, send everything encrypted")
    a = ap.parse_args()
    out = run(common.make_hub(a.hub), a.pr, a.sha, a.author, a.repo, a.work, seal=a.seal)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["status"] in ("ok", "refused", "incomplete") else 1


if __name__ == "__main__":
    sys.exit(main())
