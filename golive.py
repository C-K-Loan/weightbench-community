"""Puts the whole flow online, all private. Does NOTHING without --yes; without it, checks what is ready and prints the plan.

    HF_TOKEN=... python golive.py --owner HF_USER --networks DIR [--gh-repo NAME] [--yes]
The Hugging Face token is only used here, at run time. It is never stored on GitHub.
Every step can be repeated: what exists is kept. A repo that exists and is public stops the script.
"""
import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASETS = {"inbox": "Submissions arrive here as pull requests. They are never merged: after the check and a maintainer's OK the runs are copied to `weightbench-runs`.",
            "results": "Reports of the automatic check and the data behind the board.",
            "runs": "Accepted runs. `index.jsonl` is the table, one row per run; `submissions/` has the full run folders."}
BENCH = "Aayush-Marasini/WeightBench"
NOT_ONLINE = ["fakes", "tests/board_browser_check.js"]  # local helpers with paths of one machine


def sh(*cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw).stdout.strip()


def snapshot(dst: Path) -> list[str]:
    """the committed files without the local helpers; returns private words found"""
    tar = subprocess.run(["git", "-C", str(HERE), "archive", "HEAD"], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dst)], input=tar, check=True)
    for n in NOT_ONLINE:
        p = dst / n
        subprocess.run(["rm", "-r", str(p)], check=True) if p.exists() else None
    found = subprocess.run(["grep", "-rnIE", r"/mnt/bulk|/home/ckl|hf_[A-Za-z0-9]{30}|gh[pos]_[A-Za-z0-9]{30}|sk-ant-[a-z0-9]{8}", str(dst)], text=True, capture_output=True).stdout
    return [line.replace(str(dst) + "/", "")[:140] for line in found.splitlines() if "golive.py" not in line]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--owner", required=True)
    ap.add_argument("--networks", type=Path, required=True)
    ap.add_argument("--gh-repo", default="weightbench-community")
    ap.add_argument("--yes", action="store_true", help="really create the private repos and upload")
    a = ap.parse_args()
    from pipeline import gh_run, networks
    todo = []

    def need(name, ok, note=""):
        print(("ok       " if ok else "MISSING  ") + name + (f": {note}" if note else ""))
        if not ok:
            todo.append(name)

    tmp = Path(tempfile.mkdtemp())
    code = tmp / "code"
    code.mkdir()
    words = snapshot(code)
    need("everything committed", not sh("git", "-C", str(HERE), "status", "--porcelain"))
    need("no private paths or keys in the code", not words, "; ".join(words[:3]))
    bad = networks.check(a.networks)
    need("start networks match the list", not bad, "; ".join(bad[:3]))
    gh = subprocess.run(["gh", "api", "user", "-q", '.login + " " + (.id|tostring)'], text=True, capture_output=True).stdout.split()
    need("GitHub login", len(gh) == 2, gh[0] if gh else "")
    token, who = os.environ.get("HF_TOKEN"), ""
    api = None
    if token:
        from huggingface_hub import HfApi
        api = HfApi(token=token)
        try:
            who = api.whoami()["name"]
        except Exception as e:
            who = type(e).__name__
    need("Hugging Face token of the owner", who == a.owner, who or "set HF_TOKEN (write access)")
    names = [f"{a.owner}/weightbench-{d}" for d in DATASETS]
    print("\nplan, all private:\n  datasets  " + ", ".join(names) + f"\n  space     {a.owner}/weightbench-board\n  GitHub    {gh[0] if gh else '?'}/{a.gh_repo}, with the start networks as a release file")
    if todo or not a.yes:
        print("\nnothing was created." + (" Missing: " + ", ".join(todo) if todo else " Ready: add --yes."))
        return 1 if todo else 0

    for repo, kind in [(n, "dataset") for n in names] + [(f"{a.owner}/weightbench-board", "space")]:
        api.create_repo(repo, repo_type=kind, private=True, exist_ok=True, **({"space_sdk": "static"} if kind == "space" else {}))
        if not api.repo_info(repo, repo_type=kind).private:
            sys.exit(f"STOP: {repo} is public")
        print("private:", repo)
    for d, text in DATASETS.items():
        if not api.file_exists(f"{a.owner}/weightbench-{d}", "README.md", repo_type="dataset"):
            table = "configs:\n- config_name: runs\n  data_files: index.jsonl\n" if d == "runs" else ""
            api.upload_file(repo_id=f"{a.owner}/weightbench-{d}", repo_type="dataset", path_in_repo="README.md", commit_message="Card",
                            path_or_fileobj=f"---\npretty_name: WeightBench community {d}\n{table}---\nUnofficial. {text}\n".encode())
    # never overwrite results that are already on the board
    api.upload_folder(repo_id=f"{a.owner}/weightbench-board", repo_type="space", folder_path=str(code / "board"), ignore_patterns=["data/*"], commit_message="Board page")
    full = f"{gh[0]}/{a.gh_repo}"
    if subprocess.run(["gh", "repo", "view", full], capture_output=True).returncode:
        sh("gh", "repo", "create", full, "--private")
    if sh("gh", "repo", "view", full, "--json", "visibility", "-q", ".visibility") != "PRIVATE":
        sys.exit(f"STOP: {full} is not private")
    sh("gh", "variable", "set", "BENCH_REPO", "--repo", full, "--body", BENCH)
    if not sh("gh", "api", f"repos/{full}/branches", "-q", ".[].name"):
        mail = f"{gh[1]}+{gh[0]}@users.noreply.github.com"  # one fresh commit: no private mail address, no old history
        git = ["git", "-C", str(code), "-c", f"user.name={gh[0]}", "-c", f"user.email={mail}", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
        for c in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "WeightBench community runs: tools, checks, pipeline, board\n\nCo-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"], ["push", "-q", f"https://github.com/{full}.git", "main"]):
            sh(*git, *c)
    if subprocess.run(["gh", "release", "view", "networks", "--repo", full], capture_output=True).returncode:
        pack = tmp / "networks.tar.gz"
        with tarfile.open(pack, "w:gz") as t:
            for name in networks.files(a.networks):
                t.add(a.networks / name, arcname=name, filter=gh_run.plain)
        sh("gh", "release", "create", "networks", str(pack), "--repo", full, "--prerelease", "--title", "networks", "--notes", "Start networks of the 18 tasks, see pipeline/networks.sha256")
    print(f"\nonline, all private. The watcher, on this machine, with HF_TOKEN set:\n"
          f"  python -m pipeline.watch --hub hf:{a.owner} --state watch.json --run 'python -m pipeline.gh_run --hub hf:{a.owner} --pr {{num}} --sha {{sha}} --author {{author}} --repo {full} --work intake'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
